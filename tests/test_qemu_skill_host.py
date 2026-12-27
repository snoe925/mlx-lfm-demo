"""qemu-skill load + host RUN commands (no model, no QEMU boot)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from mlx_lfm_demo.tools import (
    SHARE_ROOT,
    TOOLS,
    default_qemu_vm_home,
    ensure_share_dirs,
    ensure_vm_home_and_share,
    handle_host_command,
    handle_read_doc,
    handle_read_file,
    tool_call,
)


def test_tools_schema_includes_host_not_legacy_qemu_tools():
    names = {t["name"] for t in TOOLS}
    assert "host" in names
    assert "linux" not in names
    assert "qemu_fetch" not in names
    assert "qemu_disk" not in names
    host = next(t for t in TOOLS if t["name"] == "host")
    assert "command" in host["parameters"]["properties"]
    assert "cwd" in host["description"]
    assert "--run-script" in host["description"]
    assert "-c" in host["description"]


def test_read_doc_loads_qemu_skill():
    result = handle_read_doc({"name": "qemu-skill"})
    assert result.get("ok") is True
    assert result["path"] == "vendor/qemu-vm/SKILL.md"
    assert "--guide" in result["content"]
    assert "scripts/sandbox.py" in result["content"]


def test_read_file_loads_qemu_skill():
    text = handle_read_file({"file_path": "vendor/qemu-vm/SKILL.md"})
    assert isinstance(text, str)
    assert "Guided mode for small models" in text


def test_read_doc_still_rejects_lfmagent():
    result = handle_read_doc({"path": "LFMAGENT.md"})
    assert "error" in result


def test_share_symlink_and_default_home(tmp_path, monkeypatch):
    home = tmp_path / ".qemu-vm"
    monkeypatch.setenv("QEMU_VM_HOME", str(home))
    repo_share = Path(SHARE_ROOT)
    resolved = ensure_vm_home_and_share(repo_share)
    assert resolved == home.resolve()
    vm_share = home / "share"
    assert vm_share.is_symlink()
    assert vm_share.resolve() == repo_share.resolve()
    assert default_qemu_vm_home() == home.resolve()


def test_host_guide_runs_from_checkout_cwd():
    result = handle_host_command(
        {"command": "python3 vendor/qemu-vm/scripts/sandbox.py --guide"}
    )
    assert result["exit_code"] == 0, result
    assert "step-by-step workflows" in result["stdout"]
    assert result["cwd"].endswith("mlx-lfm-demo") or os.path.isdir(result["cwd"])
    # Host injects --home so --guide prints this demo home, not ~/.qemu-vm.
    home = str(default_qemu_vm_home())
    assert home in result["stdout"] or ".qemu-vm" in result["stdout"]


def test_host_skill_relative_sandbox_path():
    result = handle_host_command(
        {"command": "python3 scripts/sandbox.py --guide start"}
    )
    assert result["exit_code"] == 0, result
    assert "CHOICE B" in result["stdout"]


def test_host_rejects_non_skill_commands():
    result = handle_host_command({"command": "cat /etc/passwd"})
    assert "error" in result


def test_host_accepts_guest_linux_oneliner_shape(monkeypatch):
    """Allow -c with guest operators; do not boot QEMU in this unit test."""
    seen = {}

    def fake_run(argv, cwd=None, capture_output=True, text=True, timeout=None, env=None):
        seen["argv"] = list(argv)
        seen["cwd"] = cwd
        seen["env_home"] = (env or {}).get("QEMU_VM_HOME")

        class Proc:
            returncode = 0
            stdout = '{"stdout": "ok\\n", "stderr": "", "exit_code": 0}\n'
            stderr = ""

        return Proc()

    monkeypatch.setattr("mlx_lfm_demo.tools.subprocess.run", fake_run)
    result = handle_host_command(
        {
            "command": (
                "python3 vendor/qemu-vm/scripts/sandbox.py "
                "-c 'uname -a && echo done' --json"
            )
        }
    )
    assert result["exit_code"] == 0, result
    argv = seen["argv"]
    assert argv[1].endswith("vendor/qemu-vm/scripts/sandbox.py")
    assert "--home" in argv
    home_idx = argv.index("--home")
    assert Path(argv[home_idx + 1]).resolve() == default_qemu_vm_home()
    assert "-c" in argv
    assert "uname -a && echo done" in argv
    assert "--json" in argv
    assert seen["env_home"] == str(default_qemu_vm_home())


def test_host_via_xml_tool_call():
    raw = (
        "<tool_call>\n"
        "<function=host>\n"
        "<parameter=command>\n"
        "python3 vendor/qemu-vm/scripts/sandbox.py --guide\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>"
    )
    payload = json.loads(tool_call(raw))
    assert payload["exit_code"] == 0
    assert "--guide" in payload["stdout"]


def test_ensure_share_dirs_creates_vm_home_link():
    ensure_share_dirs()
    home = default_qemu_vm_home()
    assert home.is_dir()
    vm_share = home / "share"
    assert vm_share.exists()
    assert vm_share.resolve() == Path(SHARE_ROOT).resolve()
