# Linux filesystems (guest)

## Format `/dev/vda` (ext4)

Toybox has **no** `mkfs.ext4`. Order matters:

1. Host: `python3 vendor/qemu-vm/scripts/sandbox.py --home ./.qemu-vm --fetch-apk e2fsprogs`
2. Guest: `sbx-apk add e2fsprogs`
3. Guest: `sbx-chroot mkfs.ext4 -q -F -L alpine-c /dev/vda`

Idempotent tip: if `mount -t ext4 /dev/vda /mnt/disk` succeeds, umount and
skip mkfs (already formatted).

## Mount / install onto disk

```
mount -t ext4 /dev/vda /mnt/disk
SBX_ROOT=/mnt/disk sbx-apk add alpine-baselayout busybox
SBX_ROOT=/mnt/disk sbx-apk add gcc musl-dev binutils file
```

Always umount (and tear down `sbx-chroot` bind mounts) before power-off.

## Failure → fix

| Symptom | Fix |
| --- | --- |
| `sh: mkfs.ext4` / exit **127** | Missing `sbx-apk add e2fsprogs` (or fetch). Rewrite script — do not identical retry. |
| `mount failed` | Disk not formatted, or forgot `--attach` |
| Packages only on ramdisk rootfs | Use `SBX_ROOT=/mnt/disk sbx-apk add …` |
