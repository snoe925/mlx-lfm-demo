# QEMU disk images (host)

## Facts

- A **qcow2** is a sparse **host** file. Create it with the host tool
  `qemu_disk`, never with guest `dd` of a huge image (guest RAM is ~256 MB).
- Default path for this demo: `./share/dl/alpine-c.qcow2`, size `1G`.
- `qemu_disk` `action=info` inspects an existing image.
- Refuse overwrite unless `force=true` **and** the user confirms.
- The guest sees the disk as **`/dev/vda` only when** `linux` is called with
  `attach=./share/dl/….qcow2`.

## Create (host)

```
qemu_disk action=create path=./share/dl/alpine-c.qcow2 size=1G
```

## Failure → fix

| Symptom | Fix |
| --- | --- |
| `already exists` | Resume: `list_files` / `qemu_disk info`; do **not** identical create loop |
| Guest `no /dev/vda` | Pass `attach=./share/dl/alpine-c.qcow2` on `linux` |
| OOM / hung guest while creating a disk | You created the image **inside** the guest — use host `qemu_disk` |
