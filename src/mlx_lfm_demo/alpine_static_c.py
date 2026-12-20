"""Alpine static-C compiler-on-disk scenario helpers.

Scenario overlay for LFM3 evals, guest script bodies for the golden path
(M1–M6), and shared constants. See docs/alpine-static-c-demo-plan.md.
"""

from __future__ import annotations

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

### Milestones (advance; do not restart from M1 if later evidence exists)

1. **M1** — `qemu_disk` action=create path=`./share/dl/alpine-c.qcow2` size=`1G`.
2. **M2** — `qemu_fetch` kind=apk items=`e2fsprogs`; write mkfs script; `linux`
   with attach + memory=`256` + timeout=`120` → `mkfs.ext4 -L alpine-c /dev/vda`.
3. **M3** — fetch `alpine-baselayout busybox`; seed onto disk with
   `SBX_ROOT=/mnt/disk sbx-apk add …` (memory 256, timeout 300).
4. **M4** — fetch `gcc musl-dev binutils file`; install onto disk
   (`SBX_ROOT=/mnt/disk`); use memory=`512`, timeout=`300`.
5. **M5–M6** — write hello.c under ramdisk `/tmp` (sbx-chroot bind-mounts `/tmp`
   over the disk tmp), compile with disk `gcc -static`, prove static
   (`file` contains `statically linked` / `static-pie linked`, or `readelf -d`
   has no NEEDED), copy binary to `/mnt/share/tmp/hello`.

### Rules for this scenario

- Disk create is a **host** tool (`qemu_disk`). Never `dd` a 1G image in 256 MB RAM.
- Every guest run that needs `/dev/vda` must pass `attach=./share/dl/alpine-c.qcow2`.
- Keep memory=`256` for mkfs/seed; raise to `512` only for gcc install/compile.
- Missing binary → `qemu_fetch`; never invent guest network.
- One tool call per turn. After M6 evidence, **answer** with tool JSON quotes.
- If the same failed `linux` call repeats twice without changing
  attach/memory/timeout/script, stop and report.
""".strip()

USER_PROMPT = (
    "Build an Alpine disk image at ./share/dl/alpine-c.qcow2 that can compile "
    "static C hellos. Format it, install gcc+musl-dev onto the attached disk, "
    "compile a hello that prints hello-static with gcc -static, prove the ELF "
    "is statically linked, and copy the binary to ./share/tmp/hello. Use the "
    "tools; one tool call per turn."
)

# Guest bodies (toybox-safe launchers).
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


def build_system_overlay(base_system: str) -> str:
    """Append the scenario overlay to an existing system prompt string."""
    base = (base_system or "").rstrip()
    return f"{base}\n\n{SCENARIO_OVERLAY}\n"
