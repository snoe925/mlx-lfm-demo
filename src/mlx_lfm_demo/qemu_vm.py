"""Thin adapter over the vendored qemu-skill (`vendor/qemu-vm`).

All QEMU state lives under ``QEMU_VM_HOME`` (default ``./.qemu-vm``). The
guest 9p share is ``<QEMU_VM_HOME>/share``; we keep the demo's ``./share``
tree as the canonical host path and symlink ``.qemu-vm/share`` -> ``./share``
so file tools and the guest see the same files.

Sandbox ON routes through qemu-skill's CLI (``--run-script`` / ``--fetch-*`` /
``--preflight``) so the skill's ``chdir(home)`` path layout stays intact.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

# Repo root: .../src/mlx_lfm_demo/qemu_vm.py -> parents[2]
REPO_ROOT = Path(__file__).resolve().parents[2]
VENDOR_SANDBOX = REPO_ROOT / "vendor" / "qemu-vm" / "scripts" / "sandbox.py"

# Default guest RAM for Mac / 8 GB unified-memory demos. Raise only for
# heavy installs (e.g. gcc) and prefer unloading the model first.
DEFAULT_MEMORY_MB = "256"
# Match qemu-skill CLI default (was 120 in the demo adapter; gcc/apk needs 300).
DEFAULT_TIMEOUT_SEC = 300
# Default qcow2 size for the Alpine static-C compiler disk demo.
DEFAULT_DISK_SIZE = "1G"

# Share subdirs that host fetches / guest installs use. Never wiped by
# clean_tmp (which only walks ./share/tmp).
PROTECTED_SHARE_SUBDIRS = ("apk", "rootfs", "wheels", "modules", "dl")


def default_qemu_vm_home() -> Path:
    """Resolve the VM home directory (absolute).

    Honors ``QEMU_VM_HOME`` when set; otherwise ``<repo>/.qemu-vm``.
    """
    env = os.environ.get("QEMU_VM_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return (REPO_ROOT / ".qemu-vm").resolve()


def sandbox_script_path() -> Path:
    return VENDOR_SANDBOX


def ensure_vm_home_and_share(share_root: str | Path | None = None) -> Path:
    """Create the VM home and unify ``./share`` with ``<home>/share``.

    Strategy (preferred alternative from the integration plan): keep the
    demo ``SHARE_ROOT`` at ``./share`` and make ``<QEMU_VM_HOME>/share`` a
    symlink to that tree so qemu-skill's 9p mount and the file tools agree.

    Returns the absolute VM home path.
    """
    home = default_qemu_vm_home()
    home.mkdir(parents=True, exist_ok=True)

    if share_root is None:
        share_path = Path(os.getcwd()).resolve() / "share"
    else:
        share_path = Path(share_root).resolve()

    share_path.mkdir(parents=True, exist_ok=True)
    (share_path / "tmp").mkdir(parents=True, exist_ok=True)
    for name in PROTECTED_SHARE_SUBDIRS:
        (share_path / name).mkdir(parents=True, exist_ok=True)

    vm_share = home / "share"
    if vm_share.is_symlink():
        # Refresh if it points somewhere else.
        try:
            if vm_share.resolve() != share_path.resolve():
                vm_share.unlink()
                vm_share.symlink_to(share_path, target_is_directory=True)
        except OSError:
            pass
    elif vm_share.exists():
        # Real directory already present (prior qemu-skill use). If empty
        # enough, replace with symlink; otherwise leave it and warn via
        # stderr only when it is not the same inode tree.
        if vm_share.resolve() != share_path.resolve():
            # Best-effort: if vm_share is an empty dir, replace it.
            try:
                if not any(vm_share.iterdir()):
                    vm_share.rmdir()
                    vm_share.symlink_to(share_path, target_is_directory=True)
            except OSError:
                pass
    else:
        try:
            vm_share.symlink_to(share_path, target_is_directory=True)
        except OSError:
            # Fall back to making share_path itself the vm share target by
            # creating a directory (qemu-skill will still use home/share).
            vm_share.mkdir(parents=True, exist_ok=True)

    # Keep QEMU_VM_HOME in the environment so nested skill CLIs inherit it.
    os.environ.setdefault("QEMU_VM_HOME", str(home))
    return home


def _run_sandbox_cli(extra_args: list[str], timeout: int | None = None) -> subprocess.CompletedProcess:
    """Invoke vendored ``sandbox.py`` with ``--home`` set to the VM home."""
    script = sandbox_script_path()
    if not script.is_file():
        raise FileNotFoundError(
            f"qemu-skill sandbox not found at {script} "
            "(init the vendor/qemu-vm git submodule)"
        )

    home = ensure_vm_home_and_share()
    cmd = [
        sys.executable,
        str(script),
        "--home",
        str(home),
        *extra_args,
    ]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(REPO_ROOT),
    )


def check_sandbox_preflight() -> dict:
    """Run qemu-skill ``--preflight`` and return the JSON report dict.

    ``ok`` is false only when QEMU itself is missing (kernel/toybox may be
    absent until ``--download-kernel`` / ``--download-toybox``).
    """
    try:
        proc = _run_sandbox_cli(["--preflight"], timeout=30)
    except FileNotFoundError as exc:
        return {
            "ok": False,
            "errors": [str(exc)],
            "qemu_path": None,
            "qemu_version": None,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "errors": ["qemu-skill --preflight timed out"],
            "qemu_path": None,
            "qemu_version": None,
        }

    try:
        result = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return {
            "ok": False,
            "errors": [
                f"preflight returned non-JSON "
                f"(exit {proc.returncode}): {(proc.stderr or proc.stdout or '').strip()}"
            ],
            "qemu_path": None,
            "qemu_version": None,
        }

    if not isinstance(result, dict):
        return {
            "ok": False,
            "errors": ["preflight JSON was not an object"],
            "qemu_path": None,
            "qemu_version": None,
        }

    # Surface download hints when kernel/toybox are missing but QEMU is OK.
    hints = []
    if result.get("ok") and not result.get("kernel"):
        hints.append(
            "kernel Image not in QEMU_VM_HOME "
            f"({default_qemu_vm_home()}); run: "
            "python3 vendor/qemu-vm/scripts/sandbox.py --home ./.qemu-vm --download-kernel"
        )
    if result.get("ok") and not result.get("toybox"):
        hints.append(
            "toybox-aarch64 not in QEMU_VM_HOME; run: "
            "python3 vendor/qemu-vm/scripts/sandbox.py --home ./.qemu-vm --download-toybox"
        )
    if hints:
        result = dict(result)
        result["hints"] = hints
    return result


def _resolve_attach_path(attach: str | Path | None) -> str | None:
    """Resolve an attach disk path for qemu-skill.

    sandbox.py ``chdir``s into ``QEMU_VM_HOME`` before opening ``--attach``,
    so we always pass an absolute path. Relative ``./share/...`` paths are
    resolved against the process cwd (demo repo root).
    """
    if attach is None or attach == "":
        return None
    path = Path(str(attach)).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    else:
        path = path.resolve()
    return str(path)


def run_script_in_sandbox(
    script_abs_path: str,
    memory: str = DEFAULT_MEMORY_MB,
    timeout: int = DEFAULT_TIMEOUT_SEC,
    attach: str | None = None,
) -> dict:
    """Run ``script_abs_path`` via qemu-skill ``--run-script``.

    Optional ``attach`` is passed as ``--attach`` (qcow2/raw as ``/dev/vda``).
    Returns ``{stdout, stderr, exit_code, console_log?}`` matching the skill
    JSON shape (and the demo's historical linux-tool contract).
    """
    ensure_vm_home_and_share()
    script = str(Path(script_abs_path).resolve())
    extra = [
        "--run-script",
        script,
        "--memory",
        str(memory),
        "--timeout",
        str(int(timeout)),
    ]
    attach_abs = _resolve_attach_path(attach)
    if attach_abs is not None:
        if not Path(attach_abs).is_file():
            return {
                "stdout": "",
                "stderr": f"sandbox: --attach disk not found: {attach_abs}",
                "exit_code": -1,
            }
        extra.extend(["--attach", attach_abs])
    try:
        # Guest boot + task; give subprocess a little headroom over the skill timeout.
        proc = _run_sandbox_cli(extra, timeout=int(timeout) + 60)
    except FileNotFoundError as exc:
        return {"stdout": "", "stderr": str(exc), "exit_code": -2}
    except subprocess.TimeoutExpired:
        return {
            "stdout": "",
            "stderr": f"sandbox: host wrapper timed out after {int(timeout) + 60}s",
            "exit_code": -1,
        }

    payload = (proc.stdout or "").strip()
    if not payload:
        err = (proc.stderr or "").strip() or f"sandbox: empty output (exit {proc.returncode})"
        return {"stdout": "", "stderr": err, "exit_code": -1}

    # --run-script prints one JSON object; tolerate trailing noise.
    try:
        result = json.loads(payload)
    except json.JSONDecodeError:
        # Sometimes JSON is on the last non-empty line.
        last_line = payload.splitlines()[-1]
        try:
            result = json.loads(last_line)
        except json.JSONDecodeError:
            return {
                "stdout": "",
                "stderr": (
                    f"sandbox: could not parse JSON result: {payload[:500]}"
                    + (f"\nstderr: {proc.stderr}" if proc.stderr else "")
                ),
                "exit_code": -1,
            }

    if not isinstance(result, dict):
        return {
            "stdout": "",
            "stderr": "sandbox: result JSON was not an object",
            "exit_code": -1,
        }

    # Normalize keys the demo/tests expect.
    return {
        "stdout": result.get("stdout", ""),
        "stderr": result.get("stderr", ""),
        "exit_code": result.get("exit_code", -1),
        **(
            {"console_log": result["console_log"]}
            if result.get("console_log")
            else {}
        ),
    }


def qemu_fetch(
    kind: str,
    items: list[str],
    refresh_index: bool = False,
) -> dict:
    """Host-side fetch into the unified share tree via qemu-skill.

    ``kind`` is one of ``apk``, ``url``, ``pypi``, ``modules``.
    """
    if not items:
        return {"error": "qemu_fetch requires at least one item"}

    kind = (kind or "").strip().lower()
    flag_map = {
        "apk": "--fetch-apk",
        "url": "--fetch",
        "pypi": "--fetch-pypi",
        "modules": "--fetch-modules",
    }
    if kind not in flag_map:
        return {
            "error": f"unknown kind {kind!r}; expected one of {sorted(flag_map)}"
        }

    extra = [flag_map[kind], *items]
    if kind == "apk" and refresh_index:
        extra.append("--refresh-index")

    ensure_vm_home_and_share()
    try:
        # Fetches can be large (gcc etc.); allow several minutes.
        proc = _run_sandbox_cli(extra, timeout=600)
    except FileNotFoundError as exc:
        return {"error": str(exc)}
    except subprocess.TimeoutExpired:
        return {"error": "qemu_fetch timed out"}

    payload = (proc.stdout or "").strip()
    try:
        result = json.loads(payload) if payload else {}
    except json.JSONDecodeError:
        return {
            "error": "qemu_fetch returned non-JSON",
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "exit_code": proc.returncode,
        }

    if not isinstance(result, dict):
        return {"error": "qemu_fetch JSON was not an object", "raw": result}

    result.setdefault("ok", proc.returncode == 0)
    if proc.returncode != 0 and "error" not in result:
        result["exit_code"] = proc.returncode
        if proc.stderr:
            result.setdefault("stderr", proc.stderr)
    return result


def qemu_disk(
    action: str,
    path: str,
    size: str = DEFAULT_DISK_SIZE,
    format: str = "qcow2",
    force: bool = False,
) -> dict:
    """Host-side disk image helpers (``qemu-img``).

    Supported actions:
      - ``create``: ``qemu-img create -f <format> <path> <size>``
      - ``info``: ``qemu-img info --output=json <path>``
    """
    action = (action or "").strip().lower()
    if action not in ("create", "info"):
        return {"error": f"unknown action {action!r}; expected create|info"}

    # Confine create/info to ./share (typically ./share/dl/*.qcow2).
    # Import lazily to avoid circular imports at module load.
    from .tools import get_safe_path, to_display_path, ensure_share_dirs

    ensure_share_dirs()
    safe = get_safe_path(path)
    if safe is None:
        return {
            "error": (
                "path must start with './share' "
                "(e.g. './share/dl/alpine-c.qcow2')"
            )
        }

    target = Path(safe)
    display = to_display_path(str(target), is_dir=False)

    if action == "info":
        if not target.is_file():
            return {"error": f"disk not found: {display}"}
        try:
            proc = subprocess.run(
                ["qemu-img", "info", "--output=json", str(target)],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except FileNotFoundError:
            return {"error": "qemu-img not found on PATH (install Homebrew qemu)"}
        except subprocess.TimeoutExpired:
            return {"error": "qemu-img info timed out"}
        if proc.returncode != 0:
            return {
                "error": "qemu-img info failed",
                "stderr": (proc.stderr or "").strip(),
                "exit_code": proc.returncode,
            }
        try:
            info = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            return {
                "error": "qemu-img info returned non-JSON",
                "stdout": proc.stdout,
            }
        return {"ok": True, "path": display, "info": info}

    # action == create
    fmt = (format or "qcow2").strip().lower()
    if fmt not in ("qcow2", "raw"):
        return {"error": f"unsupported format {fmt!r}; expected qcow2|raw"}
    size_str = (size or DEFAULT_DISK_SIZE).strip()
    if not size_str:
        return {"error": "missing size (e.g. '1G')"}

    if target.exists() and not force:
        return {
            "error": (
                f"disk already exists: {display} "
                "(pass force=true to overwrite)"
            ),
            "path": display,
        }

    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and force:
        try:
            target.unlink()
        except OSError as exc:
            return {"error": f"could not remove existing disk: {exc}"}

    try:
        proc = subprocess.run(
            ["qemu-img", "create", "-f", fmt, str(target), size_str],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except FileNotFoundError:
        return {"error": "qemu-img not found on PATH (install Homebrew qemu)"}
    except subprocess.TimeoutExpired:
        return {"error": "qemu-img create timed out"}

    if proc.returncode != 0:
        return {
            "error": "qemu-img create failed",
            "stderr": (proc.stderr or "").strip(),
            "stdout": (proc.stdout or "").strip(),
            "exit_code": proc.returncode,
        }

    return {
        "ok": True,
        "path": display,
        "size": size_str,
        "format": fmt,
        "stdout": (proc.stdout or "").strip(),
    }
