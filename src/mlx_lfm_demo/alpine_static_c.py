"""Alpine static-C compiler-on-disk scenario helpers.

Scenario overlay for LFM3 evals, guest script bodies for the golden path
(M1–M6), domain exercise markdown generation, and shared constants.
See docs/domain/ and docs/alpine-static-c-demo-plan.md (Project store).
"""

from __future__ import annotations

from pathlib import Path

DEFAULT_DISK_PATH = "./share/dl/alpine-c.qcow2"
DEFAULT_DISK_SIZE = "1G"
HELLO_SOURCE = (
    "#include <stdio.h>\n"
    "int main(void) {\n"
    '    puts("hello-static");\n'
    "    return 0;\n"
    "}\n"
)
HELLO_OUTPUT = "hello-static"
ARTIFACT_HOST_PATH = "./share/tmp/hello"

# Appended to LFMAGENT.md + TOOLS for this exercise only (not every chat).
SCENARIO_OVERLAY = """
## Scenario: Alpine static-C compiler disk (L4)

Goal: using only these tools, produce a reusable QEMU disk at
`./share/dl/alpine-c.qcow2` that contains a working musl/gcc toolchain.
Compile a C hello with `-static`, run it, prove it is statically linked, and
leave `./share/tmp/hello` on the host. Success stdout must contain the exact
line `hello-static`.

### First actions (required)

1. Call `read_doc` with `name=alpine-static-c-exercise` before writing guest
   scripts. Read `qemu-disk-images`, `linux-filesystems`, or
   `tmp-ramfs-vs-disk` if unsure.
2. **Copy** the fenced guest scripts from that doc into `write_file`. Do
   **not** invent mkfs / apk / `SBX_ROOT` recipes.
3. Resume: if `./share/dl/alpine-c.qcow2` already exists, skip create (use
   `list_files` / `qemu-img info`) and advance. Never identical failed create.
4. Compile under ramdisk `/tmp` inside `sbx-chroot`; copy out to
   `/mnt/share/tmp/hello` (see `tmp-ramfs-vs-disk`).
5. Any **nonzero guest `exit_code`** (including 127): rewrite the script
   (usually missing `sbx-apk add`), then retry — never identical retry.

Every qemu-skill command uses `host` and `--home ./.qemu-vm`.

### Milestones (advance; do not restart from M1 if later evidence exists)

1. **M1** — `host` `qemu-img create -f qcow2 ./share/dl/alpine-c.qcow2 1G`
   (skip if present).
2. **M2** — `host` `--fetch-apk e2fsprogs`; copy mkfs script from exercise doc;
   `host` `--run-script ./share/tmp/m2-mkfs.sh --attach ./share/dl/alpine-c.qcow2 --memory 256 --timeout 120`.
3. **M3** — fetch `alpine-baselayout busybox`; copy seed script; `--memory 256 --timeout 300`.
4. **M4–M6** — fetch `gcc musl-dev binutils file`; copy compile script;
   `--memory 512 --timeout 300`.

### Rules for this scenario

- Disk create is host `qemu-img` via `host`. Never `dd` a 1G image in 256 MB RAM.
- Every guest run that needs `/dev/vda` must pass `--attach ./share/dl/alpine-c.qcow2`.
- Keep `--memory 256` for mkfs/seed; raise to `512` only for gcc install/compile.
- Missing binary → host `--fetch-apk`; never invent guest network.
- One tool call per turn. After M6 evidence, **answer** with tool JSON quotes.
- If the same failed tool call repeats twice without changing arguments/script,
  stop and report (anti-spin; guest exit > 0 counts as failure).
""".strip()

USER_PROMPT = (
    "Build an Alpine disk image at ./share/dl/alpine-c.qcow2 that can compile "
    "static C hellos. Format it, install gcc+musl-dev onto the attached disk, "
    "compile a hello that prints hello-static with gcc -static, prove the ELF "
    "is statically linked, and copy the binary to ./share/tmp/hello. Start with "
    "read_doc name=alpine-static-c-exercise and copy the fenced guest scripts — "
    "do not invent mkfs/apk recipes. One tool call per turn."
)

# Guest bodies (toybox-safe launchers). Source of truth for golden + exercise doc.
SCRIPT_M2_MKFS = """#!/bin/sh
sbx-apk add e2fsprogs > /tmp/apk.log 2>&1 || { cat /tmp/apk.log >&2; exit 1; }
[ -b /dev/vda ] || { echo "no /dev/vda -- pass --attach" >&2; exit 2; }
if mount -t ext4 /dev/vda /mnt/disk 2>/dev/null; then
    umount /mnt/disk
    echo "mkfs ok (already ext4)"
else
    sbx-chroot mkfs.ext4 -q -F -L alpine-c /dev/vda
    echo "mkfs ok"
fi
"""

SCRIPT_M3_SEED = """#!/bin/sh
sbx-apk add e2fsprogs > /tmp/apk.log 2>&1 || { cat /tmp/apk.log >&2; exit 1; }
[ -b /dev/vda ] || { echo "no /dev/vda -- pass --attach" >&2; exit 2; }
mount -t ext4 /dev/vda /mnt/disk || { echo "mount failed" >&2; exit 1; }
if [ -x /mnt/disk/bin/busybox ] || [ -x /mnt/disk/bin/sh ]; then
    echo "seed ok (busybox already present)"
else
    SBX_ROOT=/mnt/disk sbx-apk add alpine-baselayout busybox > /tmp/apk2.log 2>&1 || { cat /tmp/apk2.log >&2; exit 1; }
    echo "seed ok"
fi
umount /mnt/disk
"""

SCRIPT_M4_COMPILE = """#!/bin/sh
# Note: sbx-chroot bind-mounts the ramdisk /tmp over $SBX_ROOT/tmp, so write
# sources under /tmp (ramdisk) — not /mnt/disk/tmp — before compiling.
sbx-apk add e2fsprogs > /tmp/a.log 2>&1 || { cat /tmp/a.log >&2; exit 1; }
[ -b /dev/vda ] || { echo "no /dev/vda -- pass --attach" >&2; exit 2; }
mount -t ext4 /dev/vda /mnt/disk || { echo "mount failed" >&2; exit 1; }
SBX_ROOT=/mnt/disk sbx-apk add gcc musl-dev binutils file > /tmp/g.log 2>&1 || { tail -20 /tmp/g.log >&2; exit 1; }
mkdir -p /mnt/share/tmp /mnt/disk/root
cat > /tmp/hello.c <<'C'
#include <stdio.h>
int main(void){ puts("hello-static"); return 0; }
C
SBX_ROOT=/mnt/disk sbx-chroot sh -c 'cd /tmp || exit 1; gcc -O2 -Wall -Werror -static -o hello hello.c || exit 1; ./hello || exit 1; file hello; readelf -d hello | head -20' > /tmp/compile.out 2>&1 || { cat /tmp/compile.out >&2; exit 1; }
cat /tmp/compile.out
grep -q hello-static /tmp/compile.out || { echo "hello-static missing from compile output" >&2; exit 1; }
cp /tmp/hello /mnt/share/tmp/hello || { echo "cp hello to share failed" >&2; exit 1; }
cp /tmp/hello /mnt/disk/root/hello || { echo "cp hello to disk failed" >&2; exit 1; }
# sbx-chroot bind-mounts under the disk root; tear them down before umount.
umount /mnt/disk/tmp /mnt/disk/mnt/share /mnt/disk/dev /mnt/disk/sys /mnt/disk/proc 2>/dev/null
umount /mnt/disk || umount -l /mnt/disk 2>/dev/null || true
echo "compile ok"
"""

# Markers so tests can extract fenced bodies from the generated exercise doc.
EXERCISE_FENCE_M2 = "script-m2-mkfs"
EXERCISE_FENCE_M3 = "script-m3-seed"
EXERCISE_FENCE_M4 = "script-m4-compile"


def render_exercise_markdown() -> str:
    """Build alpine-static-c-exercise.md from SCRIPT_M* (single source of truth)."""
    return f"""# Alpine static-C exercise (complete runbook)

**Goal (L4):** reusable qcow2 at `./share/dl/alpine-c.qcow2` with musl/gcc;
`gcc -static` hello prints `hello-static`; prove static; leave
`./share/tmp/hello` on the host; no qemu orphans.

**Success criteria:** disk path exists and is formatted; compile stdout /
artifact contain `hello-static`; `file` / `readelf` show statically linked;
host `./share/tmp/hello` present.

**Tool rhythm:** one tool call per turn. Prefer `read_doc` → `list_files` /
host `qemu-img` → host `--fetch-apk` → `write_file` → host `--run-script` → … → answer.

**Memory / timeout:** 256 + 120 for mkfs; 256 + 300 for seed; **512** + 300
for gcc install/compile.

## Do not invent

Small models: **copy** the fenced scripts below into `write_file` content.
Do not rewrite mkfs/apk/`SBX_ROOT` logic unless a tool error proves a
specific line wrong. After any nonzero guest exit, fix the script — never
identical retry.

## Ordered steps

1. Optional: `read_doc` `alpine-static-c-exercise` (and domain docs if unsure).
2. **M1** — If `./share/dl/alpine-c.qcow2` missing: host
   `qemu-img create -f qcow2 ./share/dl/alpine-c.qcow2 1G`.
   If present: skip (or `qemu-img info`); never identical failed create.
3. **Fetch** — Prefer few host `--fetch-apk` lines: `e2fsprogs`, then
   `alpine-baselayout busybox`, then `gcc musl-dev binutils file`.
   Always include `--home ./.qemu-vm`.
4. **M2** — Write the mkfs script; host `--run-script` with
   `--attach ./share/dl/alpine-c.qcow2 --memory 256 --timeout 120`.
5. **M3** — Seed script; `--attach`; `--memory 256 --timeout 300`.
6. **M4–M6** — Compile script (includes install + hello + static proof +
   copy-out); `--attach`; `--memory 512 --timeout 300`.
7. **Verify** — `list_files ./share/tmp/`; final answer quotes tool JSON
   (`hello-static`, statically linked).

Keep **three** guest scripts (M2 / M3 / M4) matching the golden path.
Combining M4–M6 into one boot is intentional.

## M2 — mkfs (`{EXERCISE_FENCE_M2}`)

```{EXERCISE_FENCE_M2}
{SCRIPT_M2_MKFS.rstrip()}
```

## M3 — seed (`{EXERCISE_FENCE_M3}`)

```{EXERCISE_FENCE_M3}
{SCRIPT_M3_SEED.rstrip()}
```

## M4–M6 — compile (`{EXERCISE_FENCE_M4}`)

```{EXERCISE_FENCE_M4}
{SCRIPT_M4_COMPILE.rstrip()}
```
"""


def exercise_doc_path(repo_root: Path | None = None) -> Path:
    """Repo-relative path to the generated exercise markdown."""
    root = repo_root or Path.cwd()
    return root / "docs" / "domain" / "alpine-static-c-exercise.md"


def write_exercise_markdown(repo_root: Path | None = None) -> Path:
    """Write docs/domain/alpine-static-c-exercise.md from SCRIPT_M* constants."""
    path = exercise_doc_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_exercise_markdown(), encoding="utf-8")
    return path


def render_exercise_inject() -> str:
    """Compact inject block for --inject-exercise (weaker models)."""
    return f"""
## Injected exercise scripts (copy into write_file)

Do not invent mkfs/apk recipes. Use these exact bodies.

### M2 mkfs (--run-script --attach --memory 256 --timeout 120)

```
{SCRIPT_M2_MKFS.rstrip()}
```

### M3 seed (--run-script --attach --memory 256 --timeout 300)

```
{SCRIPT_M3_SEED.rstrip()}
```

### M4–M6 compile (--run-script --attach --memory 512 --timeout 300)

```
{SCRIPT_M4_COMPILE.rstrip()}
```
""".strip()


def build_system_overlay(base_system: str, *, inject_exercise: bool = False) -> str:
    """Append the scenario overlay (and optional exercise inject) to system prompt."""
    base = (base_system or "").rstrip()
    parts = [base, SCENARIO_OVERLAY]
    if inject_exercise:
        parts.append(render_exercise_inject())
    return "\n\n".join(parts) + "\n"


def extract_fenced_script(markdown: str, fence_tag: str) -> str:
    """Return the body inside a ```<fence_tag> ... ``` block (trailing newline)."""
    open_tag = f"```{fence_tag}\n"
    start = markdown.find(open_tag)
    if start < 0:
        raise ValueError(f"missing fence {fence_tag!r}")
    start += len(open_tag)
    end = markdown.find("\n```", start)
    if end < 0:
        raise ValueError(f"unclosed fence {fence_tag!r}")
    body = markdown[start:end]
    if not body.endswith("\n"):
        body += "\n"
    return body
