"""Unit + optional live tests for the Alpine static-C disk demo (L4)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from mlx_lfm_demo import alpine_static_c as scenario
from mlx_lfm_demo.tools import SHARE_TMP, TOOLS, default_qemu_vm_home


def test_tools_schema_uses_host_for_qemu_skill():
    names = {t["name"] for t in TOOLS}
    assert "host" in names
    assert "read_doc" in names
    assert "linux" not in names
    assert "qemu_disk" not in names
    assert "qemu_fetch" not in names


def test_scenario_overlay_mentions_milestones():
    assert "alpine-c.qcow2" in scenario.SCENARIO_OVERLAY
    assert "hello-static" in scenario.SCENARIO_OVERLAY
    assert "qemu-img" in scenario.SCENARIO_OVERLAY
    assert "--run-script" in scenario.SCENARIO_OVERLAY
    assert "--fetch-apk" in scenario.SCENARIO_OVERLAY
    assert "512" in scenario.SCENARIO_OVERLAY
    assert "read_doc" in scenario.SCENARIO_OVERLAY
    assert "`linux`" not in scenario.SCENARIO_OVERLAY
    assert "qemu_disk" not in scenario.SCENARIO_OVERLAY
    assert "qemu_fetch" not in scenario.SCENARIO_OVERLAY
    built = scenario.build_system_overlay("base")
    assert built.startswith("base")
    assert "L4" in built or "static-C" in built
    injected = scenario.build_system_overlay("base", inject_exercise=True)
    assert "sbx-apk add e2fsprogs" in injected
    assert "--run-script" in injected


def _qemu_live_ready() -> bool:
    if shutil.which("qemu-system-aarch64") is None:
        return False
    if shutil.which("qemu-img") is None:
        return False
    home = default_qemu_vm_home()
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
