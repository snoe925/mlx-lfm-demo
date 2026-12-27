# Alpine static-C exercise (complete runbook)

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

## M2 — mkfs (`script-m2-mkfs`)

```script-m2-mkfs
#!/bin/sh
sbx-apk add e2fsprogs > /tmp/apk.log 2>&1 || { cat /tmp/apk.log >&2; exit 1; }
[ -b /dev/vda ] || { echo "no /dev/vda -- pass --attach" >&2; exit 2; }
if mount -t ext4 /dev/vda /mnt/disk 2>/dev/null; then
    umount /mnt/disk
    echo "mkfs ok (already ext4)"
else
    sbx-chroot mkfs.ext4 -q -F -L alpine-c /dev/vda
    echo "mkfs ok"
fi
```

## M3 — seed (`script-m3-seed`)

```script-m3-seed
#!/bin/sh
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
```

## M4–M6 — compile (`script-m4-compile`)

```script-m4-compile
#!/bin/sh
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
```
