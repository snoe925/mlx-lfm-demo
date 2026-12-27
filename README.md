# mlx-lfm-demo
LiquidAI LFM in MLX

Run the LiquidAI LFM model with optional Linux execution in a QEMU aarch64
guest via the vendored [qemu-skill](https://github.com/snoe925/qemu-skill)
(`vendor/qemu-vm`).

## Models

Default checkpoint: [`LiquidAI/LFM3-1.7B-MLX-4bit`](https://huggingface.co/LiquidAI/LFM3-1.7B-MLX-4bit)
(official Liquid AI MLX 4-bit build of [LFM3-1.7B](https://huggingface.co/LiquidAI/LFM3-1.7B)).

Selectable trial checkpoint: [`openbmb/MiniCPM5-2B-MLX`](https://huggingface.co/openbmb/MiniCPM5-2B-MLX)
(official OpenBMB MLX 4-bit; ~1.42 GB). Alias: `--model minicpm5`.

| | LFM3-1.7B (default) | MiniCPM5-2B |
| --- | --- | --- |
| MLX 4-bit weights | **~0.97 GB** | **~1.42 GB** |
| Memory target | Fits ~8 GB Apple Silicon with KV / QEMU headroom | Same; more headroom than 8B MiniCPM |
| Loader / backend | `mlx-vlm==0.8.0` | `mlx-lm>=0.31` |
| Tool calls | LFM3 XML / `qwen3_coder` (`<tool_call>` / `<function=` / `<parameter=`) | MiniCPM XML (`<function name=` / `<param name=` + optional `<think>` / CDATA) |

Liquid’s on-device MLX docs route **LFM3 through MLX-VLM**; `mlx-lm` does not load
LFM3-1.7B yet. MiniCPM5-*-MLX is the reverse: use **mlx-lm** (not mlx-vlm).

```bash
# Default LFM3
uv run --python 3.13 --with-editable . python -m mlx_lfm_demo.main

# MiniCPM5-2B trial (alias or full HF id)
uv run --python 3.13 --with-editable . python -m mlx_lfm_demo.main \
  --model minicpm5
```

Override at construction time with `LfmChat(model_name="minicpm5")` or
`LfmChat(model_name="openbmb/MiniCPM5-2B-MLX", backend="mlx-lm")`.

# Unsafe tool calls
THIS PROGRAM MAKES UNSAFE AI TOOL CALLS

This program can make unsafe tool calls.
You probably want to run it in a container.
The `host` tool can run qemu-skill commands. Guest Linux is isolated in
qemu-skill’s toybox ramdisk — **not** a security boundary against a hostile
model. The AI can still ruin your machine with allowed host companions
(`mkdir`, `qemu-img`, `rm`, `cp`) and with whatever qemu-skill itself does.

# TODO
Rework the chat proper cli program for the last refactoring.
Add more step wise tests in pytest.

# Clone / submodule

```bash
git clone --recurse-submodules https://github.com/snoe925/mlx-lfm-demo
# or after a plain clone:
git submodule update --init --recursive
```

# Tools
The tools are: `host`, `read_file`, `read_doc`, `write_file`, `list_files`,
`wget`, and `clean_tmp`.

The model is told to load qemu-skill (`vendor/qemu-vm/SKILL.md`) and to run
that skill’s host commands with `host`. `--guide` RUN lines are host commands
(`python3 …/sandbox.py`, `qemu-img`, `mkdir`, `rm`, `cp`). `host` uses the
demo checkout as cwd and fills `--home ./.qemu-vm` when the command omits it.

Linux in the guest is a qemu-skill command, for example:

```bash
python3 vendor/qemu-vm/scripts/sandbox.py --home ./.qemu-vm -c 'uname -a' --json
python3 vendor/qemu-vm/scripts/sandbox.py --home ./.qemu-vm --run-script ./share/tmp/task.sh --timeout 300
```

Share file I/O stays under `./share/`, **except** `read_file` /
`read_doc name=qemu-skill`, which load `vendor/qemu-vm/SKILL.md`, and
`read_doc` for short allowlisted markdown under `docs/domain/`. Scripts and
downloads live under `./share/tmp/`; host fetch caches use
`./share/{apk,dl,wheels,modules}` and persistent guest installs use
`./share/rootfs/`. Subdirectories anywhere under `./share/` are allowed.

Share paths passed to file tools MUST start with `./share/` — for example
`./share/a`, `./share/tmp/`, `./share/tmp/run_date.sh`. Bare names, `tmp/...`,
`share/...` (without `./`), absolute paths, and `..` traversal are rejected
for those tools. `list_files` returns entries prefixed with `./share/...`;
directories end with a trailing `/`. `host` commands use the paths qemu-skill
prints.

LFM3 emits XML tool calls (a superset of `qwen3_coder`). Parameter bodies are
literal text inside `<parameter=…>` tags (newlines are real newlines, not
`\n` escapes). MiniCPM5 emits `<function name="…"><param name="…">…</param></function>`
(with CDATA for multi-line values and optional `<think>` blocks). The harness
accepts MiniCPM first, then LFM3 XML, then the older LFM2.5 pythonic
`name(key="value")` form as a fallback. See `LFMAGENT.md`.

`clean_tmp` removes files under `./share/tmp/` only — never the apk/rootfs/wheels/modules/dl caches.

## Smoke test (wget tool)

```bash
python - <<'PY'
from mlx_lfm_demo.tools import handle_wget, ensure_share_dirs
ensure_share_dirs()
print(handle_wget({
    "url": "https://example.com",
    "file_name": "example.html",
}))
PY
```

# Chat interactions
The chat reads stdin for multiline inputs.
Send the messages to the model with the go command.
```
/go        process the accumulated messages (two blank lines works too)
/clear     wipe the conversation history
/context   dump the conversation as JSON
/quit      exit
```

# qemu-skill VM home
VM state lives under **`QEMU_VM_HOME`** (default **`./.qemu-vm`**, gitignored).
`./share` is the host tool tree; `.qemu-vm/share` is symlinked to it so the
guest and file tools see the same files. Every `sandbox.py` command should
include `--home ./.qemu-vm` so qemu-skill does not fall back to `~/.qemu-vm`.

## First-run QEMU setup (Apple Silicon)

```bash
export QEMU_VM_HOME=./.qemu-vm
python3 vendor/qemu-vm/scripts/sandbox.py --home "$QEMU_VM_HOME" --preflight
python3 vendor/qemu-vm/scripts/sandbox.py --home "$QEMU_VM_HOME" --download-kernel
python3 vendor/qemu-vm/scripts/sandbox.py --home "$QEMU_VM_HOME" --download-toybox
```

Requires `qemu-system-aarch64` on PATH (Homebrew `qemu` on Mac). Kernel +
toybox are ~50 MB minimum; full apk/python/gcc caches under the VM home can
approach ~1 GB — keep `./.qemu-vm` off iCloud Desktop.

On **8 GB** unified memory: keep guest RAM at the **256 MB** default while the
model is loaded. Use `--memory 512` only for heavy installs (gcc). Prefer
unloading the model if the 512 MB guest OOMs. Host `--fetch-*` is always fine
with the model loaded.

Host fetches for the offline guest:

```bash
python3 vendor/qemu-vm/scripts/sandbox.py --home "$QEMU_VM_HOME" --fetch-apk python3
```

Then in a guest script: `sbx-apk add python3` and `sbx-chroot …`.

## Alpine static-C compiler disk (L4)

Goal: a reusable qcow2 under `./share/dl/alpine-c.qcow2` with musl/gcc that
can `gcc -static` a hello printing `hello-static`, proven static, with the
binary at `./share/tmp/hello`.

Scripted golden path (no model; Mac + qemu-skill assets):

```bash
export QEMU_VM_HOME="$(pwd)/.qemu-vm"
# Prefer uv (Homebrew or astral) for Python >=3.13. Use PYTHONPATH=src so uv
# does not need to install the MLX chat deps just to run the golden script.
export PYTHONPATH=src
uv run --python 3.13 python scripts/alpine_static_c_golden.py --force-disk
```

Live model path (LFM3 or MiniCPM5): use `--scenario alpine-static-c` (raises
default max turns to 32), and ask the model to build the disk. Domain docs
live in `docs/domain/`; the model should `read_doc` the exercise script (or
pass `--inject-exercise` to pre-inject script bodies for weaker models).
Example MiniCPM trial:

```bash
uv run --python 3.13 --with-editable . python -m mlx_lfm_demo.main \
  --model minicpm5 --scenario alpine-static-c --inject-exercise \
  --max-turns 32 --prompt /path/to/prompt.txt
```

Regenerate the exercise markdown after editing `SCRIPT_M*` constants:

```bash
PYTHONPATH=src python3 scripts/generate_domain_exercise.py
```

# LFMAGENT.md
Setup the chat context with this file.
This tells the model to load qemu-skill and run its host commands.
Customize this file to make the model achieve a specific goal.

# Tests

```bash
# Unit tests (no live model, no QEMU boot)
pytest tests/test_tools.py tests/test_qemu_skill_host.py tests/test_alpine_static_c_golden.py tests/test_domain_docs.py -q

# Live model tests (Apple Silicon + MLX)
pytest tests/test_lfm_chat.py -q

# Optional full Alpine static-C golden (Mac; slow; network for first apk fetch)
pytest -m "qemu and mac" tests/test_alpine_static_c_golden.py -q
```
