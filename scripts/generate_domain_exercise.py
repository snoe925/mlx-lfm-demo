#!/usr/bin/env python3
"""Regenerate docs/domain/alpine-static-c-exercise.md from SCRIPT_M* constants."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mlx_lfm_demo.alpine_static_c import write_exercise_markdown  # noqa: E402


def main() -> int:
    path = write_exercise_markdown(ROOT)
    print(f"Wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
