"""Unit + optional live tests for the Alpine static-C disk demo (L4)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from mlx_lfm_demo import alpine_static_c as scenario
from mlx_lfm_demo import qemu_vm
from mlx_lfm_demo.tools import (
    SHARE_ROOT,
    SHARE_TMP,
    TOOLS,
    ensure_share_dirs,
    handle_linux_execution,
    handle_qemu_disk,
    is_sandbox_enabled,
    set_sandbox_enabled,
    tool_call,
)


@pytest.fixture(autouse=True)
def _restore_sandbox_flag():
    previous = is_sandbox_enabled()
    yield
    set_sandbox_enabled(previous)


def test_tools_schema_includes_qemu_disk_and_linux_attach():
    names = {t["name"] for t in TOOLS}
    assert "qemu_disk" in names
    assert "read_doc" in names
    linux = next(t for t in TOOLS if t["name"] == "linux")
    props = linux["parameters"]["properties"]
    assert "attach" in props
    assert "memory" in props
    assert "timeout" in props
    disk = next(t for t in TOOLS if t["name"] == "qemu_disk")
    assert set(disk["parameters"]["required"]) >= {"action", "path"}


def test_scenario_overlay_mentions_milestones():
    assert "alpine-c.qcow2" in scenario.SCENARIO_OVERLAY
    assert "hello-static" in scenario.SCENARIO_OVERLAY
    assert "qemu_disk" in scenario.SCENARIO_OVERLAY
    assert "512" in scenario.SCENARIO_OVERLAY
    assert "read_doc" in scenario.SCENARIO_OVERLAY
    built = scenario.build_system_overlay("base")
    assert built.startswith("base")
    assert "L4" in built or "static-C" in built
    injected = scenario.build_system_overlay("base", inject_exercise=True)
    assert "sbx-apk add e2fsprogs" in injected


def test_qemu_disk_create_mocked(monkeypatch, tmp_path):
    ensure_share_dirs()
    calls = []

    def fake_run(cmd, capture_output=True, text=True, timeout=60):
        calls.append(cmd)
        proc = MagicMock()
        proc.returncode = 0
        proc.stdout = "Formatting '" + cmd[-2] + "', fmt=qcow2 size=1073741824\n"
        proc.stderr = ""
        # Actually create an empty file so follow-up exists checks pass.
        Path(cmd[-2]).write_bytes(b"qcow")
        return proc

    monkeypatch.setattr(qemu_vm.subprocess, "run", fake_run)
    rel = "./share/dl/_test_alpine.qcow2"
    abs_path = os.path.join(SHARE_ROOT, "dl", "_test_alpine.qcow2")
    if os.path.exists(abs_path):
        os.remove(abs_path)
    try:
        result = handle_qemu_disk(
            {"action": "create", "path": rel, "size": "1G", "format": "qcow2"}
        )
        assert result["ok"] is True
        assert result["path"] == rel
        assert result["size"] == "1G"
        assert calls and calls[0][0] == "qemu-img"
        assert "create" in calls[0]
        assert os.path.isfile(abs_path)

        # Refuse overwrite without force.
        again = handle_qemu_disk(
            {"action": "create", "path": rel, "size": "1G"}
        )
        assert "error" in again
        assert "already exists" in again["error"]
    finally:
        if os.path.exists(abs_path):
            os.remove(abs_path)


def test_qemu_disk_via_xml_tool_call(monkeypatch):
    ensure_share_dirs()

    def fake_run(cmd, capture_output=True, text=True, timeout=60):
        proc = MagicMock()
        proc.returncode = 0
        proc.stdout = "ok"
        proc.stderr = ""
        Path(cmd[-2]).write_bytes(b"x")
        return proc

    monkeypatch.setattr(qemu_vm.subprocess, "run", fake_run)
    rel = "./share/dl/_xml_disk.qcow2"
    abs_path = os.path.join(SHARE_ROOT, "dl", "_xml_disk.qcow2")
    if os.path.exists(abs_path):
        os.remove(abs_path)
    raw = (
        "<tool_call>\n"
        "<function=qemu_disk>\n"
        "<parameter=action>\n"
        "create\n"
        "</parameter>\n"
        "<parameter=path>\n"
        f"{rel}\n"
        "</parameter>\n"
        "<parameter=size>\n"
        "1G\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>"
    )
    try:
        payload = json.loads(tool_call(raw))
        assert payload["ok"] is True
        assert payload["path"] == rel
    finally:
        if os.path.exists(abs_path):
            os.remove(abs_path)


def test_linux_passes_attach_memory_timeout(monkeypatch):
    ensure_share_dirs()
    script = os.path.join(SHARE_TMP, "_attach_run.sh")
    with open(script, "w") as f:
        f.write("#!/bin/sh\necho hi\n")
    os.chmod(script, 0o755)

    disk = os.path.join(SHARE_ROOT, "dl", "_attach.qcow2")
    os.makedirs(os.path.dirname(disk), exist_ok=True)
    with open(disk, "wb") as f:
        f.write(b"fake")

    called = {}

    def fake_run(path, memory="256", timeout=300, attach=None):
        called["path"] = path
        called["memory"] = memory
        called["timeout"] = timeout
        called["attach"] = attach
        return {"stdout": "hi\n", "stderr": "", "exit_code": 0}

    import mlx_lfm_demo.qemu_vm as qmod

    monkeypatch.setattr(qmod, "run_script_in_sandbox", fake_run)
    set_sandbox_enabled(True)
    try:
        result = handle_linux_execution(
            {
                "script_file_name": "./share/tmp/_attach_run.sh",
                "action": "run",
                "attach": "./share/dl/_attach.qcow2",
                "memory": "512",
                "timeout": "300",
            }
        )
        assert result["exit_code"] == 0
        assert called["memory"] == "512"
        assert called["timeout"] == 300
        assert called["attach"] == "./share/dl/_attach.qcow2"
    finally:
        set_sandbox_enabled(False)
        if os.path.exists(script):
            os.remove(script)
        if os.path.exists(disk):
            os.remove(disk)


def test_run_script_in_sandbox_forwards_attach(monkeypatch):
    captured = {}

    fake_proc = MagicMock()
    fake_proc.stdout = json.dumps(
        {"stdout": "mkfs ok\n", "stderr": "", "exit_code": 0}
    )
    fake_proc.stderr = ""
    fake_proc.returncode = 0

    def fake_cli(extra_args, timeout=None):
        captured["args"] = list(extra_args)
        captured["timeout"] = timeout
        return fake_proc

    monkeypatch.setattr(qemu_vm, "_run_sandbox_cli", fake_cli)
    monkeypatch.setattr(qemu_vm, "ensure_vm_home_and_share", lambda *a, **k: Path("/tmp"))

    disk = Path(SHARE_ROOT) / "dl" / "_fwd.qcow2"
    ensure_share_dirs()
    disk.write_bytes(b"q")
    try:
        result = qemu_vm.run_script_in_sandbox(
            "/tmp/task.sh",
            memory="256",
            timeout=120,
            attach=str(disk),
        )
        assert result["exit_code"] == 0
        assert "--attach" in captured["args"]
        attach_idx = captured["args"].index("--attach")
        assert Path(captured["args"][attach_idx + 1]).resolve() == disk.resolve()
        assert "--memory" in captured["args"]
        assert "--timeout" in captured["args"]
    finally:
        if disk.exists():
            disk.unlink()


def test_default_timeout_is_300():
    assert qemu_vm.DEFAULT_TIMEOUT_SEC == 300


def _qemu_live_ready() -> bool:
    if shutil.which("qemu-system-aarch64") is None:
        return False
    if shutil.which("qemu-img") is None:
        return False
    home = qemu_vm.default_qemu_vm_home()
    has_kernel = (home / "Image").is_file() or (home / "Image.gz").is_file()
    has_toybox = (home / "toybox-aarch64").is_file()
    return has_kernel and has_toybox


@pytest.mark.qemu
@pytest.mark.mac
@pytest.mark.skipif(not _qemu_live_ready(), reason="qemu guest assets not prepared")
def test_live_alpine_static_c_golden():
    """Optional Mac/live L4 path: disk + gcc -static hello (slow; needs network once)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "alpine_static_c_golden",
        Path(__file__).resolve().parents[1] / "scripts" / "alpine_static_c_golden.py",
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)

    result = mod.run_golden(force_disk=True, skip_fetch=False)
    assert result.get("ok") is True
    artifact = Path(SHARE_TMP) / "hello"
    assert artifact.is_file()
    assert artifact.stat().st_size > 0
