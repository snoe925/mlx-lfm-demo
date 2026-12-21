# `/tmp` ramfs vs disk vs share

| Path | Backing | Use for |
| --- | --- | --- |
| Guest `/tmp` | **ramfs** (limited by guest RAM) | logs, `hello.c`, compile cwd under `sbx-chroot` |
| `/mnt/disk/...` | **ext4 on qcow2** | persistent toolchain; optional `root/hello` copy |
| `/mnt/share/tmp/` | host `./share/tmp` via **9p** | scripts in; artifact `hello` out |

## Critical: `sbx-chroot` and `/tmp`

`sbx-chroot` bind-mounts ramdisk `/tmp` over `$SBX_ROOT/tmp`. Writing only to
`/mnt/disk/tmp` then `cd /tmp` inside chroot uses the **ramdisk**, which may
not see the disk file.

## Canonical compile

1. Write `/tmp/hello.c` (ramdisk).
2. `SBX_ROOT=/mnt/disk sbx-chroot sh -c 'cd /tmp && gcc -static -o hello hello.c …'`
3. `cp /tmp/hello /mnt/share/tmp/hello` (and optionally `/mnt/disk/root/hello`).
4. Umount chroot binds under `/mnt/disk`, then umount `/mnt/disk`.

## Failure → fix

| Symptom | Fix |
| --- | --- |
| `hello.c: No such file` under chroot | Source was on disk tmp; write under ramdisk `/tmp` |
| `umount: busy` | Tear down `/mnt/disk/{tmp,mnt/share,dev,sys,proc}` first |
| Missing `./share/tmp/hello` on host | Forgot copy to `/mnt/share/tmp/hello` |
