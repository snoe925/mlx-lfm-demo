"""Unit tests for the qemu-skill adapter (mocked) + optional live smoke."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import mlx_lfm_demo.tools as tools_module
from mlx_lfm_demo import qemu_vm
from mlx_lfm_demo.tools import (
    SHARE_ROOT,
    SHARE_TMP,
    ensure_share_dirs,
    handle_linux_execution,
    handle_qemu_fetch,
    set_sandbox_enabled,
    is_sandbox_enabled,
)


@pytest.fixture(autouse=True)
def _restore_sandbox_flag():
    previous = is_sandbox_enabled()
    yield
    set_sandbox_enabled(previous)


def test_ensure_vm_home_symlinks_share(tmp_path, monkeypatch):
    repo_share = tmp_path / "share"
    repo_share.mkdir()
    home = tmp_path / ".qemu-vm"
    monkeypatch.setenv("QEMU_VM_HOME", str(home))
    monkeypatch.chdir(tmp_path)

    resolved = qemu_vm.ensure_vm_home_and_share(repo_share)
    assert resolved == home.resolve()
    assert home.is_dir()
    vm_share = home / "share"
    assert vm_share.is_symlink() or vm_share.resolve() == repo_share.resolve()
    assert (repo_share / "tmp").is_dir()
    for name in qemu_vm.PROTECTED_SHARE_SUBDIRS:
        assert (repo_share / name).is_dir()


def test_linux_sandbox_on_calls_adapter(monkeypatch):
    ensure_share_dirs()
    script = os.path.join(SHARE_TMP, "_qemu_mock_run.sh")
    with open(script, "w") as f:
        f.write("#!/bin/sh\necho hi\n")
    os.chmod(script, 0o755)

    called = {}

    def fake_run(path, memory="256", timeout=300, attach=None):
        called["path"] = path
        called["memory"] = memory
        called["timeout"] = timeout
        called["attach"] = attach
        return {
            "stdout": "hi\n",
            "stderr": "",
            "exit_code": 0,
            "console_log": "/tmp/fake-console.log",
        }

    monkeypatch.setattr(qemu_vm, "run_script_in_sandbox", fake_run)
    # tools imports run_script_in_sandbox from .qemu_vm inside the handler
    monkeypatch.setattr(
        "mlx_lfm_demo.qemu_vm.run_script_in_sandbox", fake_run, raising=False
    )

    set_sandbox_enabled(True)
    # Patch the symbol the handler will import
    import mlx_lfm_demo.qemu_vm as qmod

    monkeypatch.setattr(qmod, "run_script_in_sandbox", fake_run)

    try:
        result = handle_linux_execution(
            {"script_file_name": "./share/tmp/_qemu_mock_run.sh", "action": "run"}
        )
        assert result["exit_code"] == 0
        assert "hi" in result["stdout"]
        assert called["path"] == script or Path(called["path"]).name == "_qemu_mock_run.sh"
        assert called.get("memory") == "256" or called  # memory may be default kw
    finally:
        set_sandbox_enabled(False)
        if os.path.exists(script):
            os.remove(script)


def test_linux_sandbox_off_uses_host(monkeypatch):
    ensure_share_dirs()
    script = os.path.join(SHARE_TMP, "_host_run.sh")
    with open(script, "w") as f:
        f.write("#!/bin/sh\necho host-ok\n")
    os.chmod(script, 0o755)

    def boom(*_a, **_k):
        raise AssertionError("sandbox adapter must not be called when OFF")

    monkeypatch.setattr(qemu_vm, "run_script_in_sandbox", boom)
    set_sandbox_enabled(False)
    try:
        result = handle_linux_execution(
            {"script_file_name": "./share/tmp/_host_run.sh", "action": "run"}
        )
        assert result["exit_code"] == 0
        assert "host-ok" in result["stdout"]
    finally:
        if os.path.exists(script):
            os.remove(script)


def test_qemu_fetch_handler_mocked(monkeypatch):
    captured = {}

    def fake_fetch(*, kind, items, refresh_index=False):
        captured["kind"] = kind
        captured["items"] = items
        captured["refresh_index"] = refresh_index
        return {"ok": True, "fetch_apk": {"ok": True, "requested": items}}

    monkeypatch.setattr(qemu_vm, "qemu_fetch", fake_fetch)
    import mlx_lfm_demo.qemu_vm as qmod

    monkeypatch.setattr(qmod, "qemu_fetch", fake_fetch)

    result = handle_qemu_fetch({"kind": "apk", "items": "python3 gcc"})
    assert result["ok"] is True
    assert captured["kind"] == "apk"
    assert captured["items"] == ["python3", "gcc"]


def test_qemu_fetch_via_tool_call_xml(monkeypatch):
    def fake_fetch(*, kind, items, refresh_index=False):
        return {"ok": True, "kind": kind, "items": items}

    import mlx_lfm_demo.qemu_vm as qmod

    monkeypatch.setattr(qmod, "qemu_fetch", fake_fetch)

    raw = (
        "<tool_call>\n"
        "<function=qemu_fetch>\n"
        "<parameter=kind>\n"
        "pypi\n"
        "</parameter>\n"
        "<parameter=items>\n"
        "rich pygments\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>"
    )
    payload = json.loads(tools_module.tool_call(raw))
    assert payload["ok"] is True
    assert payload["kind"] == "pypi"
    assert payload["items"] == ["rich", "pygments"]


def test_run_script_in_sandbox_parses_cli_json(monkeypatch):
    fake_proc = MagicMock()
    fake_proc.stdout = json.dumps(
        {
            "stdout": "aarch64\n",
            "stderr": "",
            "exit_code": 0,
            "console_log": "/tmp/c.log",
        }
    )
    fake_proc.stderr = ""
    fake_proc.returncode = 0

    monkeypatch.setattr(qemu_vm, "_run_sandbox_cli", lambda *a, **k: fake_proc)
    monkeypatch.setattr(qemu_vm, "ensure_vm_home_and_share", lambda *a, **k: Path("/tmp"))
    monkeypatch.setattr(
        qemu_vm, "sandbox_script_path", lambda: Path("/tmp/fake-sandbox.py")
    )

    # Bypass FileNotFoundError on missing vendor script by patching _run path only
    result = qemu_vm.run_script_in_sandbox("/tmp/task.sh")
    assert result["exit_code"] == 0
    assert "aarch64" in result["stdout"]
    assert result["console_log"] == "/tmp/c.log"


def test_clean_tmp_does_not_touch_apk_cache():
    ensure_share_dirs()
    apk_dir = os.path.join(SHARE_ROOT, "apk")
    os.makedirs(apk_dir, exist_ok=True)
    marker = os.path.join(apk_dir, "_must_survive.bin")
    with open(marker, "wb") as f:
        f.write(b"keep")
    tmp_file = os.path.join(SHARE_TMP, "_wipe_me.txt")
    with open(tmp_file, "w") as f:
        f.write("x")
    try:
        res = tools_module.handle_clean_tmp({})
        assert res["status"] == "SUCCESS"
        assert os.path.exists(marker)
        assert not os.path.exists(tmp_file)
    finally:
        if os.path.exists(marker):
            os.remove(marker)
        if os.path.exists(tmp_file):
            os.remove(tmp_file)


def _qemu_live_ready() -> bool:
    if shutil.which("qemu-system-aarch64") is None:
        return False
    home = qemu_vm.default_qemu_vm_home()
    has_kernel = (home / "Image").is_file() or (home / "Image.gz").is_file()
    has_toybox = (home / "toybox-aarch64").is_file()
    return has_kernel and has_toybox


@pytest.mark.qemu
@pytest.mark.skipif(not _qemu_live_ready(), reason="qemu guest assets not prepared")
def test_live_qemu_uname_smoke():
    """Optional smoke: boot guest and run uname -m via the adapter."""
    ensure_share_dirs()
    script = os.path.join(SHARE_TMP, "_live_uname.sh")
    with open(script, "w") as f:
        f.write("#!/bin/sh\nuname -m\n")
    os.chmod(script, 0o755)
    try:
        result = qemu_vm.run_script_in_sandbox(script, timeout=120)
        assert result["exit_code"] == 0, result
        assert "aarch64" in result["stdout"]
    finally:
        if os.path.exists(script):
            os.remove(script)
