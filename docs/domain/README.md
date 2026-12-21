# Domain docs (alpine-static-c)

Short facts for small models. Prefer `read_doc` with the **doc key**
(basename without `.md`). Paths must stay under `docs/domain/`.

| Doc key | Read when |
| --- | --- |
| `qemu-disk-images` | Creating or attaching a qcow2 |
| `linux-filesystems` | mkfs / mount / `SBX_ROOT` |
| `tmp-ramfs-vs-disk` | Compile paths, missing `hello.c`, umount busy |
| `alpine-static-c-exercise` | Running this scenario end-to-end (full guest scripts) |

Exercise script bodies are generated from `SCRIPT_M2_*` / `SCRIPT_M3_*` /
`SCRIPT_M4_*` in `src/mlx_lfm_demo/alpine_static_c.py` — do not hand-edit
the fenced scripts in `alpine-static-c-exercise.md`; regenerate instead:

```bash
PYTHONPATH=src python scripts/generate_domain_exercise.py
```
