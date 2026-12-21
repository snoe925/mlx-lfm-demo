"""Domain docs, read_doc allowlist, exercise sync, anti-spin guest exit."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mlx_lfm_demo import alpine_static_c as scenario
from mlx_lfm_demo import main as main_mod
from mlx_lfm_demo.tools import (
    TOOLS,
    find_domain_docs_root,
    handle_read_doc,
    tool_call,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DOMAIN = REPO_ROOT / "docs" / "domain"
EXPECTED_DOCS = (
    "README.md",
    "qemu-disk-images.md",
    "linux-filesystems.md",
    "tmp-ramfs-vs-disk.md",
    "alpine-static-c-exercise.md",
)


def test_domain_docs_exist():
    for name in EXPECTED_DOCS:
        path = DOMAIN / name
        assert path.is_file(), f"missing {path}"
        assert path.stat().st_size > 0


def test_find_domain_docs_root():
    root = find_domain_docs_root()
    assert root is not None
    assert root.resolve() == DOMAIN.resolve()


def test_read_doc_by_name():
    result = handle_read_doc({"name": "alpine-static-c-exercise"})
    assert result.get("ok") is True
    assert "hello-static" in result["content"]
    assert "sbx-apk add e2fsprogs" in result["content"]
    assert result["path"] == "docs/domain/alpine-static-c-exercise.md"


def test_read_doc_by_path():
    result = handle_read_doc({"path": "docs/domain/tmp-ramfs-vs-disk.md"})
    assert result.get("ok") is True
    assert "ramfs" in result["content"].lower() or "/tmp" in result["content"]


def test_read_doc_rejects_traversal_and_outside():
    for bad in [
        {"path": "docs/domain/../README.md"},
        {"path": "LFMAGENT.md"},
        {"path": "/etc/passwd"},
        {"path": "docs/other/foo.md"},
        {"name": "../etc/passwd"},
        {"name": "no-such-doc"},
    ]:
        result = handle_read_doc(bad)
        assert "error" in result, bad


def test_read_doc_rejects_both_name_and_path():
    result = handle_read_doc(
        {"name": "qemu-disk-images", "path": "docs/domain/qemu-disk-images.md"}
    )
    assert "error" in result


def test_read_doc_via_xml_tool_call():
    raw = (
        "<tool_call>\n"
        "<function=read_doc>\n"
        "<parameter=name>\n"
        "linux-filesystems\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>"
    )
    payload = json.loads(tool_call(raw))
    assert payload["ok"] is True
    assert "mkfs.ext4" in payload["content"]


def test_tools_schema_includes_read_doc():
    names = {t["name"] for t in TOOLS}
    assert "read_doc" in names
    doc = next(t for t in TOOLS if t["name"] == "read_doc")
    props = doc["parameters"]["properties"]
    assert "name" in props
    assert "path" in props


def test_scenario_overlay_mentions_read_doc_and_copy():
    assert "read_doc" in scenario.SCENARIO_OVERLAY
    assert "copy" in scenario.SCENARIO_OVERLAY.lower()
    assert "invent" in scenario.SCENARIO_OVERLAY.lower()
    built = scenario.build_system_overlay("base", inject_exercise=True)
    assert "Injected exercise scripts" in built
    assert scenario.SCRIPT_M2_MKFS.strip() in built


def test_exercise_doc_fences_match_script_constants():
    md = (DOMAIN / "alpine-static-c-exercise.md").read_text(encoding="utf-8")
    assert (
        scenario.extract_fenced_script(md, scenario.EXERCISE_FENCE_M2)
        == scenario.SCRIPT_M2_MKFS
    )
    assert (
        scenario.extract_fenced_script(md, scenario.EXERCISE_FENCE_M3)
        == scenario.SCRIPT_M3_SEED
    )
    assert (
        scenario.extract_fenced_script(md, scenario.EXERCISE_FENCE_M4)
        == scenario.SCRIPT_M4_COMPILE
    )
    for needle in (
        "sbx-apk add e2fsprogs",
        "SBX_ROOT=/mnt/disk",
        "hello-static",
        "bind-mounts the ramdisk /tmp",
    ):
        assert needle in md


def test_render_exercise_matches_checked_in_file():
    generated = scenario.render_exercise_markdown()
    on_disk = (DOMAIN / "alpine-static-c-exercise.md").read_text(encoding="utf-8")
    assert generated == on_disk


def test_tool_result_looks_failed_guest_nonzero():
    assert main_mod._tool_result_looks_failed(
        json.dumps({"stdout": "", "stderr": "sh: mkfs.ext4", "exit_code": 127})
    )
    assert main_mod._tool_result_looks_failed(
        json.dumps({"stdout": "x", "stderr": "", "exit_code": 1})
    )
    assert main_mod._tool_result_looks_failed(
        json.dumps({"stdout": "", "stderr": "harness", "exit_code": -1})
    )
    assert main_mod._tool_result_looks_failed(json.dumps({"error": "disk exists"}))
    assert not main_mod._tool_result_looks_failed(
        json.dumps({"stdout": "mkfs ok\n", "stderr": "", "exit_code": 0})
    )


def test_user_prompt_mentions_read_doc():
    assert "read_doc" in scenario.USER_PROMPT
