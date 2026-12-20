#!/usr/bin/env python3
"""Scripted Grok-equivalent golden path for the Alpine static-C disk demo (L4).

Runs M1–M6 without a model: qemu_disk create → fetch → mkfs → seed →
toolchain+compile+prove. Intended for Mac / Whisp verification.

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
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from mlx_lfm_demo import alpine_static_c as scenario  # noqa: E402
from mlx_lfm_demo import qemu_vm  # noqa: E402
from mlx_lfm_demo.tools import (  # noqa: E402
    SHARE_TMP,
    ensure_share_dirs,
    handle_qemu_disk,
    handle_qemu_fetch,
    handle_write_file,
    set_sandbox_enabled,
)


def _write_script(rel: str, body: str) -> None:
    result = handle_write_file({"file_path": rel, "content": body})
    if result != "SUCCESS":
        raise SystemExit(f"write_file failed for {rel}: {result}")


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
        # readelf -d with empty NEEDED is OK; Dynamic section alone is fine
        # if Shared library lines are absent.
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
    set_sandbox_enabled(True)
    disk = scenario.DEFAULT_DISK_PATH
    log: dict = {"milestones": {}}

    def _checkpoint() -> None:
        if not progress_path:
            return
        Path(progress_path).write_text(json.dumps(log, indent=2), encoding="utf-8")

    # M0 — preflight
    pre = qemu_vm.check_sandbox_preflight()
    log["milestones"]["M0"] = pre
    _checkpoint()
    if not pre.get("ok"):
        raise SystemExit(f"preflight failed: {pre}")
    if not pre.get("kernel") or not pre.get("toybox"):
        raise SystemExit(
            "kernel/toybox missing; run --download-kernel and --download-toybox"
        )

    # M1 — create disk
    create_params = {
        "action": "create",
        "path": disk,
        "size": scenario.DEFAULT_DISK_SIZE,
        "format": "qcow2",
    }
    if force_disk:
        create_params["force"] = "true"
    disk_path = Path(REPO_ROOT / "share" / "dl" / "alpine-c.qcow2")
    if disk_path.exists() and not force_disk:
        info = _require_ok("M1-info", handle_qemu_disk({"action": "info", "path": disk}))
        log["milestones"]["M1"] = {"reused": True, **info}
    else:
        created = _require_ok("M1-create", handle_qemu_disk(create_params))
        log["milestones"]["M1"] = created
    _checkpoint()

    # Host fetches (model-loaded-safe)
    if not skip_fetch:
        for label, items in (
            ("fetch-e2fs", "e2fsprogs"),
            ("fetch-seed", "alpine-baselayout busybox"),
            ("fetch-gcc", "gcc musl-dev binutils file"),
        ):
            print(f"fetching apk: {items}", flush=True)
            fetched = handle_qemu_fetch({"kind": "apk", "items": items})
            _require_ok(label, fetched)
            log.setdefault("fetches", []).append({"items": items, "ok": True})
            _checkpoint()

    # M2 — mkfs
    m2 = "./share/tmp/m2-mkfs.sh"
    _write_script(m2, scenario.SCRIPT_M2_MKFS)
    from mlx_lfm_demo.tools import handle_linux_execution

    print("M2 mkfs (memory=256)...", flush=True)
    r2 = handle_linux_execution(
        {
            "script_file_name": m2,
            "action": "run",
            "attach": disk,
            "memory": "256",
            "timeout": "120",
        }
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

    # M3 — seed
    m3 = "./share/tmp/m3-seed.sh"
    _write_script(m3, scenario.SCRIPT_M3_SEED)
    print("M3 seed (memory=256)...", flush=True)
    r3 = handle_linux_execution(
        {
            "script_file_name": m3,
            "action": "run",
            "attach": disk,
            "memory": "256",
            "timeout": "300",
        }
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

    # M4–M6 — toolchain + static hello
    m4 = "./share/tmp/m4-compile.sh"
    _write_script(m4, scenario.SCRIPT_M4_COMPILE)
    print("M4 compile (memory=512)...", flush=True)
    r4 = handle_linux_execution(
        {
            "script_file_name": m4,
            "action": "run",
            "attach": disk,
            "memory": "512",
            "timeout": "300",
        }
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
        # Best-effort: no leftover qemu-system after success.
        import subprocess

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
        # progress_path already has the latest checkpoint; annotate error.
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
