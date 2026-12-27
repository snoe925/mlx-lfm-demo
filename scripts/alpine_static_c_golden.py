#!/usr/bin/env python3
"""Scripted golden path for the Alpine static-C disk demo (L4).

Runs M1–M6 without a model via qemu-skill CLI: qemu-img create → --fetch-apk
→ --run-script mkfs → seed → toolchain+compile+prove.

Usage (from repo root)::

    export QEMU_VM_HOME="$(pwd)/.qemu-vm"
    uv run --python 3.13 --with-editable . \\
      python scripts/alpine_static_c_golden.py --force-disk

Exit 0 and prints ``ALPINE_STATIC_C_GOLDEN_OK`` on success.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from mlx_lfm_demo import alpine_static_c as scenario  # noqa: E402
from mlx_lfm_demo.tools import (  # noqa: E402
    SHARE_TMP,
    default_qemu_vm_home,
    ensure_share_dirs,
    handle_write_file,
)

SANDBOX = REPO_ROOT / "vendor" / "qemu-vm" / "scripts" / "sandbox.py"


def _write_script(rel: str, body: str) -> None:
    result = handle_write_file({"file_path": rel, "content": body})
    if result != "SUCCESS":
        raise SystemExit(f"write_file failed for {rel}: {result}")


def _skill(args: list[str], timeout: int = 600) -> dict:
    home = default_qemu_vm_home()
    cmd = [sys.executable, str(SANDBOX), "--home", str(home), *args]
    proc = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, "QEMU_VM_HOME": str(home)},
    )
    payload = (proc.stdout or "").strip()
    try:
        result = json.loads(payload) if payload else {}
    except json.JSONDecodeError:
        last = payload.splitlines()[-1] if payload else ""
        try:
            result = json.loads(last)
        except json.JSONDecodeError:
            result = {
                "stdout": proc.stdout,
                "stderr": proc.stderr,
                "exit_code": proc.returncode if proc.returncode != 0 else -1,
                "error": "qemu-skill returned non-JSON",
            }
    if not isinstance(result, dict):
        result = {"error": "qemu-skill JSON was not an object", "raw": result}
    if proc.returncode != 0:
        result.setdefault("ok", False)
        result.setdefault("exit_code", proc.returncode)
        if proc.stderr:
            result.setdefault("stderr", proc.stderr)
    return result


def _require_ok(label: str, result: dict) -> dict:
    if not isinstance(result, dict):
        raise SystemExit(f"{label}: expected dict, got {result!r}")
    if result.get("error"):
        raise SystemExit(f"{label}: {json.dumps(result)}")
    if "exit_code" in result and int(result["exit_code"]) != 0:
        raise SystemExit(f"{label}: nonzero exit: {json.dumps(result)[:2000]}")
    if "ok" in result and not result.get("ok"):
        raise SystemExit(f"{label}: not ok: {json.dumps(result)[:2000]}")
    return result


def _static_proof(stdout: str, artifact: Path, stderr: str = "") -> None:
    text = f"{stdout or ''}\n{stderr or ''}"
    if scenario.HELLO_OUTPUT not in text:
        out_snip = (stdout or "")[:800]
        err_snip = (stderr or "")[:400]
        raise SystemExit(
            f"missing {scenario.HELLO_OUTPUT!r} in guest stdout/stderr; "
            f"stdout={out_snip!r} stderr={err_snip!r}"
        )
    low = text.lower()
    proven = (
        "statically linked" in low
        or "static-pie linked" in low
        or ("NEEDED" not in text and "Shared library" not in text)
    )
    if not proven and "Dynamic section" in text:
        proven = "Shared library:" not in text
    if not proven:
        raise SystemExit(
            "static proof missing (need 'statically linked' or no NEEDED); "
            f"stdout snippet: {text[:800]!r}"
        )
    if not artifact.is_file() or artifact.stat().st_size < 1:
        raise SystemExit(f"host artifact missing: {artifact}")


def run_golden(
    *,
    force_disk: bool = False,
    skip_fetch: bool = False,
    progress_path: str | None = None,
) -> dict:
    ensure_share_dirs()
    disk = scenario.DEFAULT_DISK_PATH
    log: dict = {"milestones": {}}

    def _checkpoint() -> None:
        if not progress_path:
            return
        Path(progress_path).write_text(json.dumps(log, indent=2), encoding="utf-8")

    pre = _skill(["--preflight"], timeout=30)
    log["milestones"]["M0"] = pre
    _checkpoint()
    if not pre.get("ok"):
        raise SystemExit(f"preflight failed: {pre}")
    if not pre.get("kernel") or not pre.get("toybox"):
        raise SystemExit(
            "kernel/toybox missing; run --download-kernel and --download-toybox"
        )

    disk_path = Path(REPO_ROOT / "share" / "dl" / "alpine-c.qcow2")
    disk_path.parent.mkdir(parents=True, exist_ok=True)
    if disk_path.exists() and not force_disk:
        info_proc = subprocess.run(
            ["qemu-img", "info", "--output=json", str(disk_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        log["milestones"]["M1"] = {
            "reused": True,
            "ok": info_proc.returncode == 0,
            "stdout": info_proc.stdout,
        }
        _require_ok("M1-info", log["milestones"]["M1"])
    else:
        if disk_path.exists() and force_disk:
            disk_path.unlink()
        create_proc = subprocess.run(
            [
                "qemu-img",
                "create",
                "-f",
                "qcow2",
                str(disk_path),
                scenario.DEFAULT_DISK_SIZE,
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        created = {
            "ok": create_proc.returncode == 0,
            "stdout": create_proc.stdout,
            "stderr": create_proc.stderr,
            "exit_code": create_proc.returncode,
        }
        log["milestones"]["M1"] = created
        _require_ok("M1-create", created)
    _checkpoint()

    if not skip_fetch:
        for label, items in (
            ("fetch-e2fs", ["e2fsprogs"]),
            ("fetch-seed", ["alpine-baselayout", "busybox"]),
            ("fetch-gcc", ["gcc", "musl-dev", "binutils", "file"]),
        ):
            print(f"fetching apk: {' '.join(items)}", flush=True)
            fetched = _skill(["--fetch-apk", *items], timeout=600)
            _require_ok(label, fetched)
            log.setdefault("fetches", []).append({"items": items, "ok": True})
            _checkpoint()

    m2 = "./share/tmp/m2-mkfs.sh"
    _write_script(m2, scenario.SCRIPT_M2_MKFS)
    print("M2 mkfs (memory=256)...", flush=True)
    r2 = _skill(
        [
            "--run-script",
            str((REPO_ROOT / "share" / "tmp" / "m2-mkfs.sh").resolve()),
            "--attach",
            str(disk_path.resolve()),
            "--memory",
            "256",
            "--timeout",
            "120",
        ],
        timeout=180,
    )
    log["milestones"]["M2"] = {
        "exit_code": r2.get("exit_code"),
        "stdout": r2.get("stdout"),
        "stderr": r2.get("stderr"),
    }
    _checkpoint()
    _require_ok("M2-mkfs", r2)
    if "mkfs ok" not in (r2.get("stdout") or ""):
        raise SystemExit(f"M2 missing 'mkfs ok': {r2}")

    m3 = "./share/tmp/m3-seed.sh"
    _write_script(m3, scenario.SCRIPT_M3_SEED)
    print("M3 seed (memory=256)...", flush=True)
    r3 = _skill(
        [
            "--run-script",
            str((REPO_ROOT / "share" / "tmp" / "m3-seed.sh").resolve()),
            "--attach",
            str(disk_path.resolve()),
            "--memory",
            "256",
            "--timeout",
            "300",
        ],
        timeout=360,
    )
    log["milestones"]["M3"] = {
        "exit_code": r3.get("exit_code"),
        "stdout": r3.get("stdout"),
        "stderr": r3.get("stderr"),
    }
    _checkpoint()
    _require_ok("M3-seed", r3)
    if "seed ok" not in (r3.get("stdout") or ""):
        raise SystemExit(f"M3 missing 'seed ok': {r3}")

    m4 = "./share/tmp/m4-compile.sh"
    _write_script(m4, scenario.SCRIPT_M4_COMPILE)
    print("M4 compile (memory=512)...", flush=True)
    r4 = _skill(
        [
            "--run-script",
            str((REPO_ROOT / "share" / "tmp" / "m4-compile.sh").resolve()),
            "--attach",
            str(disk_path.resolve()),
            "--memory",
            "512",
            "--timeout",
            "300",
        ],
        timeout=360,
    )
    log["milestones"]["M4"] = {
        "exit_code": r4.get("exit_code"),
        "stdout": r4.get("stdout"),
        "stderr": r4.get("stderr"),
        "console_log": r4.get("console_log"),
    }
    _checkpoint()
    _require_ok("M4-compile", r4)
    if "compile ok" not in (r4.get("stdout") or ""):
        raise SystemExit(f"M4 missing 'compile ok': {json.dumps(r4)[:4000]}")
    artifact = Path(SHARE_TMP) / "hello"
    _static_proof(r4.get("stdout") or "", artifact, stderr=r4.get("stderr") or "")
    log["milestones"]["M4"]["artifact_bytes"] = artifact.stat().st_size
    _checkpoint()

    orphans = []
    if shutil.which("pgrep"):
        check = subprocess.run(
            ["pgrep", "-lf", "qemu-system"],
            capture_output=True,
            text=True,
        )
        if check.returncode == 0 and (check.stdout or "").strip():
            orphans = [line for line in check.stdout.splitlines() if line.strip()]
    log["orphans"] = orphans
    if orphans:
        raise SystemExit(f"orphan qemu processes: {orphans}")

    log["ok"] = True
    return log


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force-disk",
        action="store_true",
        help="Overwrite ./share/dl/alpine-c.qcow2 if it already exists",
    )
    parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="Skip host --fetch-apk (use existing ./share/apk cache)",
    )
    parser.add_argument(
        "--json-out",
        metavar="PATH",
        help="Write full result JSON to PATH",
    )
    args = parser.parse_args()

    os.chdir(REPO_ROOT)
    if not os.environ.get("QEMU_VM_HOME"):
        os.environ["QEMU_VM_HOME"] = str(REPO_ROOT / ".qemu-vm")

    try:
        result = run_golden(
            force_disk=args.force_disk,
            skip_fetch=args.skip_fetch,
            progress_path=args.json_out,
        )
    except SystemExit as exc:
        if args.json_out and Path(args.json_out).is_file():
            try:
                payload = json.loads(Path(args.json_out).read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                payload = {}
            payload["ok"] = False
            payload["error"] = str(exc)
            Path(args.json_out).write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
        raise

    print(json.dumps({"ok": True, "artifact": scenario.ARTIFACT_HOST_PATH}, indent=2))
    print("ALPINE_STATIC_C_GOLDEN_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
