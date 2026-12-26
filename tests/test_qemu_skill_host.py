"""qemu-skill load + host RUN commands (no model, no QEMU boot)."""

from __future__ import annotations

import json
import os

from mlx_lfm_demo.tools import (
    SHARE_TMP,
    TOOLS,
    ensure_share_dirs,
    handle_host_command,
    handle_linux_execution,
    handle_read_doc,
    handle_read_file,
    set_sandbox_enabled,
    tool_call,
)


def test_tools_schema_includes_host():
    names = {t["name"] for t in TOOLS}
    assert "host" in names
    host = next(t for t in TOOLS if t["name"] == "host")
    assert "command" in host["parameters"]["properties"]
    assert "cwd" in host["description"]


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


def test_host_guide_runs_from_checkout_cwd():
    result = handle_host_command(
        {"command": "python3 vendor/qemu-vm/scripts/sandbox.py --guide"}
    )
    assert result["exit_code"] == 0, result
    assert "step-by-step workflows" in result["stdout"]
    assert result["cwd"].endswith("mlx-lfm-demo") or os.path.isdir(result["cwd"])


def test_host_skill_relative_sandbox_path():
    result = handle_host_command(
        {"command": "python3 scripts/sandbox.py --guide start"}
    )
    assert result["exit_code"] == 0, result
    assert "CHOICE B" in result["stdout"]


def test_host_rejects_non_skill_commands():
    result = handle_host_command({"command": "cat /etc/passwd"})
    assert "error" in result


def test_linux_cwd_share_tmp_misses_relative_sandbox_py():
    """linux cwd is share/tmp, so a relative sandbox.py path cannot run."""
    ensure_share_dirs()
    script = os.path.join(SHARE_TMP, "_guide_via_linux.sh")
    with open(script, "w") as f:
        f.write("#!/bin/sh\npython3 vendor/qemu-vm/scripts/sandbox.py --guide\n")
    os.chmod(script, 0o755)
    set_sandbox_enabled(False)
    try:
        result = handle_linux_execution(
            {"script_file_name": "./share/tmp/_guide_via_linux.sh", "action": "run"}
        )
        assert result["exit_code"] != 0
        combined = (result.get("stderr") or "") + (result.get("stdout") or "")
        assert "sandbox.py" in combined or "No such file" in combined
    finally:
        if os.path.exists(script):
            os.remove(script)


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
