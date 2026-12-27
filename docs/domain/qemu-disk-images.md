# QEMU disk images (host)

## Facts

- A **qcow2** is a sparse **host** file. Create it with host `qemu-img`, never
  with guest `dd` of a huge image (guest RAM is ~256 MB).
- Default path for this demo: `./share/dl/alpine-c.qcow2`, size `1G`.
- Inspect with `qemu-img info`.
- The guest sees the disk as **`/dev/vda` only when** qemu-skill is run with
  `--attach ./share/dl/….qcow2`.

## Create (host)

Run with the `host` tool:

```
mkdir -p ./share/dl
qemu-img create -f qcow2 ./share/dl/alpine-c.qcow2 1G
```

## Failure → fix

| Symptom | Fix |
| --- | --- |
| `already exists` | Resume: `list_files` / `qemu-img info`; do **not** identical create loop |
| Guest `no /dev/vda` | Pass `--attach ./share/dl/alpine-c.qcow2` on the qemu-skill `--run-script` command |
| OOM / hung guest while creating a disk | You created the image **inside** the guest — use host `qemu-img create` |
