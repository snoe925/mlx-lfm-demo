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
uv run --python 3.13 --with-editable . python -m mlx_lfm_demo.main --sandbox

# MiniCPM5-2B trial (alias or full HF id)
uv run --python 3.13 --with-editable . python -m mlx_lfm_demo.main \
  --model minicpm5 --sandbox
```

Override at construction time with `LfmChat(model_name="minicpm5")` or
`LfmChat(model_name="openbmb/MiniCPM5-2B-MLX", backend="mlx-lm")`.

# Unsafe tool calls
THIS PROGRAM MAKES UNSAFE AI TOOL CALLS

This program can make unsafe tool calls.
You probably want to run it in a container.
Sandbox ON uses qemu-skill’s toybox ramdisk guest for isolation of accidents —
**not** a security boundary against a hostile model. The AI can still ruin your
machine when sandbox is OFF (host subprocess).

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
`wget`, `qemu_fetch`, `qemu_disk`, `clean_tmp`, and `linux`.

The model is told to load qemu-skill (`vendor/qemu-vm/SKILL.md`) and to run
that skill’s host commands with `host`. `--guide` RUN lines are host commands
(`python3 …/sandbox.py`, `qemu-img`, `mkdir`, `rm`, `cp`). `host` uses the
demo checkout as cwd. `linux` still runs a guest script under `./share/`
with cwd `./share/tmp`, so a relative `sandbox.py` path fails there.

Share file I/O stays under `./share/`, **except** `read_file` /
`read_doc name=qemu-skill`, which load `vendor/qemu-vm/SKILL.md`, and
`read_doc` for short allowlisted markdown under `docs/domain/` (disk/mkfs/`/tmp`
facts and the alpine-static-c exercise runbook). Scripts and downloads live
under `./share/tmp/`; host fetch caches use `./share/{apk,dl,wheels,modules}`
and persistent guest installs use `./share/rootfs/`. Subdirectories anywhere
under `./share/` are allowed. `qemu_disk` creates qcow2 images under
`./share/dl/` (default **1G**). `linux` accepts optional `attach`, `memory`
(default 256), and `timeout` (default 300) when sandbox is ON.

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

The `host` tool runs qemu-skill host commands from the checkout. The `linux`
tool runs a guest script under `./share/`. With sandbox ON it executes
inside qemu-skill’s guest; with sandbox OFF it uses a host `subprocess`
(unit-test default) whose cwd is the script directory `./share/tmp`. See
[Sandbox mode](#sandbox-mode).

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
/sandbox   toggle QEMU sandbox mode for the linux tool
/quit      exit
```

`/sandbox` with no argument toggles the flag. You can also be explicit:
`/sandbox on`, `/sandbox off`, `/sandbox toggle`, or `/sandbox status`.

# Sandbox mode
The `linux` tool can run its generated shell scripts two different ways:

- **Sandbox ON** (default for `mlx-lfm-demo`): each script is run via
  vendored qemu-skill (`vendor/qemu-vm/scripts/sandbox.py --run-script`).
  The guest is Alpine virt + toybox ramdisk (~1 s boot), **no guest network**,
  default **256 MB** RAM. Output is JSON `{stdout, stderr, exit_code, console_log}`.
- **Sandbox OFF**: each script runs directly on the host via
  `subprocess.run`. Fast — why unit tests keep sandbox OFF
  (`tools.USE_SANDBOX = False`). Also what lets the AI ruin your machine.

How to control it:

- When you launch the CLI with `mlx-lfm-demo`, sandbox mode starts **ON**.
  Use `mlx-lfm-demo --no-sandbox` to launch with it OFF, or
  `mlx-lfm-demo --sandbox` to be explicit.
- Inside a session, type `/sandbox` (or `/sandbox on|off`) to flip at
  runtime.
- Programmatic callers of `mlx_lfm_demo.tools` can use
  `tools.set_sandbox_enabled(True|False)` and `tools.is_sandbox_enabled()`.

## First-run QEMU setup (Apple Silicon)

VM state lives under **`QEMU_VM_HOME`** (default **`./.qemu-vm`**, gitignored).
`./share` is the host tool tree; `.qemu-vm/share` is symlinked to it so the
guest and file tools see the same files.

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
LFM3 model is loaded. Use `memory=512` (linux tool) / `--memory 512` only for
heavy installs (gcc). Prefer unloading the model if the 512 MB guest OOMs;
host `qemu_fetch` is always fine with the model loaded.

Host fetches for the offline guest:

```bash
python3 vendor/qemu-vm/scripts/sandbox.py --home "$QEMU_VM_HOME" --fetch-apk python3
# or via the model tool: qemu_fetch kind=apk items="python3"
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

Live model path (LFM3 or MiniCPM5): enable sandbox, use
`--scenario alpine-static-c` (raises default max turns to 32), and ask the
model to build the disk. Domain docs live in `docs/domain/`; the model should
`read_doc` the exercise script (or pass `--inject-exercise` to pre-inject
script bodies for weaker models). Example MiniCPM trial:

```bash
uv run --python 3.13 --with-editable . python -m mlx_lfm_demo.main \
  --model minicpm5 --sandbox --scenario alpine-static-c --inject-exercise \
  --max-turns 32 --prompt /path/to/prompt.txt
```

Regenerate the exercise markdown after editing `SCRIPT_M*` constants:

```bash
PYTHONPATH=src python3 scripts/generate_domain_exercise.py
```

Legacy UTM/`sandbox.qcow2`/`Image.gz` BusyBox install paths in `src/sandbox.py`
are **deprecated**; the hot path is qemu-skill only.

# LFMAGENT.md
Setup the chat context with this file.
This tells the model to load qemu-skill and run its host commands.
Customize this file to make the model achieve a specific goal.

# Tests

```bash
# Unit tests (host linux path; qemu mocked where needed)
pytest tests/test_tools.py tests/test_qemu_sandbox.py tests/test_alpine_static_c_golden.py tests/test_qemu_skill_host.py -q

# Live model tests (Apple Silicon + MLX)
pytest tests/test_lfm_chat.py -q

# Optional live QEMU smoke (needs qemu-system-aarch64 + downloaded Image/toybox)
pytest -m qemu tests/test_qemu_sandbox.py -q

# Optional full Alpine static-C golden (Mac; slow; network for first apk fetch)
pytest -m "qemu and mac" tests/test_alpine_static_c_golden.py -q
```
