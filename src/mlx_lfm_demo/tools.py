import json
import re
import os
import shlex
import subprocess
from pathlib import Path
import stat
from urllib.parse import urlparse
from urllib.request import urlopen

# Define the sandbox root and the single user-visible share root.
# Share file I/O (write/list/exec/download/clean) is confined under ./share.
# read_file / read_doc may also load vendor/qemu-vm/SKILL.md. The host tool
# runs qemu-skill host commands from the demo checkout (not ./share/tmp).
# ./share/tmp is the conventional scratch/script location; subdirectories are
# allowed anywhere under ./share. When sandbox mode is ON, qemu-skill mounts
# the same tree via <QEMU_VM_HOME>/share (symlinked to ./share).
SANDBOX_ROOT = os.path.abspath(os.getcwd())
SHARE_DIRNAME = "share"
SHARE_ROOT = os.path.join(SANDBOX_ROOT, SHARE_DIRNAME)
SHARE_TMP = os.path.join(SHARE_ROOT, "tmp")

# Host-fetch / guest-install caches under ./share. clean_tmp must never wipe
# these (it only walks ./share/tmp).
PROTECTED_SHARE_SUBDIRS = ("apk", "rootfs", "wheels", "modules", "dl")

# Whether the `linux` tool should execute scripts inside the QEMU sandbox.
# Default is False because QEMU boot is slow and painful in unit tests and
# most interactive flows. The chat application's `/sandbox` command flips
# this at runtime via set_sandbox_enabled().
USE_SANDBOX = False


def set_sandbox_enabled(enabled):
    """Enable or disable QEMU sandboxed execution for the `linux` tool.

    Returns the new value of the flag.
    """
    global USE_SANDBOX
    USE_SANDBOX = bool(enabled)
    return USE_SANDBOX


def is_sandbox_enabled():
    """True if the `linux` tool will run scripts inside the QEMU sandbox."""
    return USE_SANDBOX


def ensure_share_dirs():
    """Create ./share (+ tmp and fetch caches) and unify with QEMU_VM_HOME."""
    os.makedirs(SHARE_TMP, exist_ok=True)
    for name in PROTECTED_SHARE_SUBDIRS:
        os.makedirs(os.path.join(SHARE_ROOT, name), exist_ok=True)
    # Best-effort: keep <QEMU_VM_HOME>/share -> ./share so the guest sees
    # the same tree. Import is deferred so unit tests without the submodule
    # still import tools.py.
    try:
        from .qemu_vm import ensure_vm_home_and_share

        ensure_vm_home_and_share(SHARE_ROOT)
    except Exception:
        pass


SHARE_PREFIX = "./share"
SHARE_PREFIX_SLASH = SHARE_PREFIX + "/"


def get_safe_path(requested_path):
    """
    Resolve a requested path under ./share.

    The caller MUST use the './share' prefix explicitly. Accepted forms:
        "./share"                (the share root itself)
        "./share/a"              (a file or dir directly under ./share)
        "./share/tmp/run.sh"     (any depth under ./share)

    Anything else -- bare names, 'share/...' without './', absolute '/...',
    '../...', etc. -- is rejected and returns None.

    The resolved path must stay inside ./share after realpath (symlink)
    resolution. Returns the absolute filesystem path on success, or None
    on any violation.
    """
    if not isinstance(requested_path, str) or not requested_path:
        return None

    # Strip a single trailing slash for uniform handling, except when the
    # input is exactly "./share/" -> treat as "./share".
    if requested_path != SHARE_PREFIX_SLASH and requested_path.endswith("/"):
        requested_path = requested_path.rstrip("/")

    if requested_path == SHARE_PREFIX or requested_path == SHARE_PREFIX_SLASH:
        tail = ""
    elif requested_path.startswith(SHARE_PREFIX_SLASH):
        tail = requested_path[len(SHARE_PREFIX_SLASH) :]
    else:
        return None

    # Reject absolute components and traversal anywhere in the tail.
    if tail.startswith("/"):
        return None
    parts = tail.split("/") if tail else []
    if any(p in ("", ".", "..") for p in parts):
        return None

    full_path = os.path.abspath(os.path.join(SHARE_ROOT, tail))
    real_path = os.path.realpath(full_path)
    real_share = os.path.realpath(SHARE_ROOT)

    try:
        if os.path.commonpath([real_path, real_share]) == real_share:
            return full_path
    except ValueError:
        pass
    return None


def is_under_share_root(path):
    """True iff path (after realpath) is ./share itself or a descendant."""
    if path is None:
        return False
    real_path = os.path.realpath(path)
    real_share = os.path.realpath(SHARE_ROOT)
    try:
        return os.path.commonpath([real_path, real_share]) == real_share
    except ValueError:
        return False


def to_display_path(abs_path, is_dir=None):
    """
    Format an absolute path (under ./share) as a model-visible string.

    Always prefixed with './share/...'. Directories end with '/'. If is_dir
    is None, the filesystem is consulted.
    """
    rel = os.path.relpath(abs_path, SANDBOX_ROOT)  # e.g. "share/tmp/x"
    display = "./" + rel
    if is_dir is None:
        is_dir = os.path.isdir(abs_path)
    if is_dir and not display.endswith("/"):
        display += "/"
    return display


# Mapping of single-character escape sequences decoded by parse_tool_args.
# Any backslash escape not listed here passes through verbatim (the two
# characters '\' + x are preserved) so the parser never silently corrupts
# content it does not understand.
_SINGLE_CHAR_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "0": "\0",
    "\\": "\\",
    '"': '"',
    "'": "'",
}


def parse_tool_args(args_str):
    """
    Parse a comma-separated list of ``key="value"`` pairs from the inside of
    a tool call's parentheses.

    The value is a C-style double-quoted string that supports these escape
    sequences:

        \\n     newline       (0x0a)
        \\t     tab           (0x09)
        \\r     carriage ret  (0x0d)
        \\0     NUL           (0x00)
        \\\\    backslash     (\\)
        \\"     double quote  (")
        \\'     single quote  (')

    Any other backslash escape (e.g. ``\\x``) is preserved literally, so the
    parser never silently drops characters it does not understand.

    Whitespace and commas between ``key="value"`` pairs are skipped. The
    function is forgiving: on the first structural error it returns whatever
    has already been parsed rather than raising, so a model that emits a
    slightly malformed call can still make partial progress.
    """
    params = {}
    i = 0
    n = len(args_str)
    while i < n:
        # Skip inter-param whitespace and commas.
        while i < n and args_str[i] in " \t\r\n,":
            i += 1
        if i >= n:
            break

        # Parse a key: [A-Za-z_][A-Za-z0-9_]*
        key_start = i
        if not (args_str[i].isalpha() or args_str[i] == "_"):
            break
        i += 1
        while i < n and (args_str[i].isalnum() or args_str[i] == "_"):
            i += 1
        key = args_str[key_start:i]
        if not key:
            break

        # Optional whitespace, then '='.
        while i < n and args_str[i] in " \t":
            i += 1
        if i >= n or args_str[i] != "=":
            break
        i += 1
        while i < n and args_str[i] in " \t":
            i += 1

        # Opening quote.
        if i >= n or args_str[i] != '"':
            break
        i += 1

        # Scan the quoted value, decoding escapes.
        value_chars = []
        while i < n:
            c = args_str[i]
            if c == "\\" and i + 1 < n:
                nxt = args_str[i + 1]
                if nxt in _SINGLE_CHAR_ESCAPES:
                    value_chars.append(_SINGLE_CHAR_ESCAPES[nxt])
                else:
                    # Unknown escape: keep both bytes literal so content the
                    # parser does not understand is preserved rather than lost.
                    value_chars.append(c)
                    value_chars.append(nxt)
                i += 2
                continue
            if c == '"':
                i += 1
                break
            value_chars.append(c)
            i += 1

        params[key] = "".join(value_chars)

    return params


def _parse_optional_int(raw, *, default: int, name: str):
    """Parse an optional int tool param; return (value, error_dict_or_None)."""
    if raw is None or raw == "":
        return default, None
    try:
        return int(str(raw).strip()), None
    except (TypeError, ValueError):
        return None, {"error": f"invalid {name}: {raw!r} (expected integer)"}


def handle_linux_execution(params):
    """
    Executes a script file located under ./share (typically ./share/tmp).
    The script runs with cwd set to its containing directory.

    Optional sandbox params: ``attach`` (qcow2 as /dev/vda), ``memory``
    (guest MB, default 256), ``timeout`` (seconds, default 300).
    """
    script_file_name = params.get("script_file_name", "")
    action = params.get("action", "run")

    if not script_file_name:
        return {"error": "No script_file_name provided"}
    if "run" not in action:
        return {"error": f"unknown action {action}"}

    safe = get_safe_path(script_file_name)
    if safe is None:
        return {
            "error": "script_file_name must start with './share' (e.g. './share/tmp/run.sh')"
        }
    if not os.path.isfile(safe):
        return {"error": f"script not found: {script_file_name}"}

    # Note: write_file now stores `content` with real newlines already, since
    # parse_tool_args decodes backslash escapes at parse time. No post-write
    # fixup is needed here.

    p = Path(safe)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)

    # Optional attach / memory / timeout (sandbox path). Host path ignores
    # attach; timeout still bounds the subprocess when provided.
    attach = params.get("attach") or None
    if attach is not None:
        attach = str(attach).strip() or None
    if attach is not None:
        attach_safe = get_safe_path(attach)
        if attach_safe is None:
            return {
                "error": (
                    "attach must start with './share' "
                    "(e.g. './share/dl/alpine-c.qcow2')"
                )
            }
        attach = to_display_path(attach_safe, is_dir=False)

    memory_raw = params.get("memory")
    if memory_raw is None or memory_raw == "":
        memory = "256"
    else:
        memory = str(memory_raw).strip()

    from .qemu_vm import DEFAULT_TIMEOUT_SEC

    timeout, err = _parse_optional_int(
        params.get("timeout"), default=DEFAULT_TIMEOUT_SEC, name="timeout"
    )
    if err is not None:
        return err

    if USE_SANDBOX:
        # Route through vendored qemu-skill (Alpine virt + toybox ramdisk).
        # Host subprocess path below stays for unit tests / --no-sandbox.
        try:
            from .qemu_vm import run_script_in_sandbox
        except ImportError as exc:
            return {
                "stdout": "",
                "stderr": f"qemu_vm adapter unavailable: {exc}",
                "exit_code": -2,
            }
        ensure_share_dirs()
        return run_script_in_sandbox(
            str(p), memory=memory, timeout=timeout, attach=attach
        )

    try:
        result = subprocess.run(
            "./" + p.name,
            shell=True,
            cwd=str(p.parent),
            capture_output=True,
            text=True,
            timeout=min(timeout, 60) if attach is None else timeout,
        )
        return {
            "stdout": result.stdout,
            "stderr": result.stderr,
            "exit_code": result.returncode,
        }
    except subprocess.TimeoutExpired:
        return {"stdout": "", "stderr": "Command timed out", "exit_code": -1}
    except Exception as e:
        return {"stdout": "", "stderr": f"Execution failed: {str(e)}", "exit_code": -2}


def handle_qemu_disk(params):
    """Create or inspect a qcow2/raw disk under ./share (typically ./share/dl/)."""
    action = params.get("action", "create")
    path = params.get("path", "")
    size = params.get("size", "1G")
    fmt = params.get("format", "qcow2")
    force = str(params.get("force", "")).lower() in ("1", "true", "yes", "on")

    if not path:
        return {"error": "missing path (e.g. './share/dl/alpine-c.qcow2')"}

    ensure_share_dirs()
    try:
        from .qemu_vm import qemu_disk
    except ImportError as exc:
        return {"error": f"qemu_vm adapter unavailable: {exc}"}

    return qemu_disk(
        action=action, path=path, size=size or "1G", format=fmt or "qcow2", force=force
    )


def handle_qemu_fetch(params):
    """Host-side fetch into ./share caches via qemu-skill (guest has no network)."""
    kind = params.get("kind", "")
    raw_items = params.get("items", "")
    refresh = str(params.get("refresh_index", "")).lower() in (
        "1",
        "true",
        "yes",
        "on",
    )

    if isinstance(raw_items, list):
        items = [str(x).strip() for x in raw_items if str(x).strip()]
    elif isinstance(raw_items, str):
        items = [part for part in raw_items.replace(",", " ").split() if part]
    else:
        items = []

    if not kind:
        return {"error": "missing kind (apk|url|pypi|modules)"}
    if not items:
        return {"error": "missing items (space-separated package/URL/module names)"}

    ensure_share_dirs()
    try:
        from .qemu_vm import qemu_fetch
    except ImportError as exc:
        return {"error": f"qemu_vm adapter unavailable: {exc}"}

    return qemu_fetch(kind=kind, items=items, refresh_index=refresh)


def handle_list_files(params):
    location = params.get("location")
    if not location:
        return {"error": "missing location (must start with './share')"}

    path = get_safe_path(location)
    if path is None:
        return {"error": "paths must start with './share' (e.g. './share/tmp')"}
    if not os.path.isdir(path):
        return {"error": "Invalid directory or access denied"}

    try:
        visible_entries = []
        for name in os.listdir(path):
            entry_path = os.path.join(path, name)
            if not is_under_share_root(entry_path):
                continue
            visible_entries.append(
                to_display_path(entry_path, is_dir=os.path.isdir(entry_path))
            )
        return sorted(visible_entries)
    except Exception as e:
        return {"error": str(e)}


def handle_read_file(params):
    path_str = params.get("file_path")
    if not path_str:
        return {"error": "missing file_path"}

    if _is_qemu_skill_read_path(path_str):
        skill = find_qemu_skill_path()
        if skill is None:
            return {
                "error": (
                    "qemu-skill not found at vendor/qemu-vm/SKILL.md "
                    "(init the vendor/qemu-vm git submodule)"
                )
            }
        return _read_text_file_capped(skill)

    path = get_safe_path(path_str)
    if path is None:
        return {
            "error": (
                "file_path must start with './share' "
                "(e.g. './share/tmp/foo.sh'), or be vendor/qemu-vm/SKILL.md"
            )
        }
    try:
        with open(path, "r") as f:
            return f.read()
    except Exception as e:
        return {"error": str(e)}


# ---------------------------------------------------------------------------
# qemu-skill SKILL.md + host commands (guide RUN lines)
# ---------------------------------------------------------------------------

READ_DOC_MAX_BYTES = 32 * 1024
READ_DOC_TRUNCATION_MARKER = "\n\n[truncated: doc exceeds 32 KiB cap]\n"

# qemu-skill lives in the vendored checkout, not under ./share.
QEMU_SKILL_REL = Path("vendor") / "qemu-vm" / "SKILL.md"
QEMU_SKILL_READ_NAMES = frozenset(
    {
        "qemu-skill",
        "qemu-vm",
        "SKILL",
        "SKILL.md",
    }
)
QEMU_SKILL_READ_PATHS = frozenset(
    {
        "vendor/qemu-vm/SKILL.md",
        "./vendor/qemu-vm/SKILL.md",
    }
)

# Host RUN lines from qemu-skill --guide, plus the same commands in SKILL.md.
HOST_COMMAND_TIMEOUT_SEC = 600
_HOST_FORBIDDEN_SUBSTRINGS = (";", "&&", "||", "|", "`", "$(", "${", ">", "<", "\n")
_HOST_ALLOWED_BINARIES = frozenset({"python3", "mkdir", "qemu-img", "rm", "cp"})


def demo_checkout_root() -> Path:
    """Repo checkout that holds LFMAGENT.md and vendor/qemu-vm."""
    pkg_root = Path(__file__).resolve().parents[2]
    if (pkg_root / "LFMAGENT.md").is_file():
        return pkg_root
    return Path.cwd().resolve()


def vendor_sandbox_path() -> Path:
    return (demo_checkout_root() / "vendor" / "qemu-vm" / "scripts" / "sandbox.py").resolve()


def find_qemu_skill_path() -> Path | None:
    """Locate vendor/qemu-vm/SKILL.md relative to cwd or this repo."""
    candidates = [
        Path.cwd() / QEMU_SKILL_REL,
        demo_checkout_root() / QEMU_SKILL_REL,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def _is_qemu_skill_read_path(path_str: str) -> bool:
    if not isinstance(path_str, str):
        return False
    raw = path_str.strip()
    if raw in QEMU_SKILL_READ_PATHS:
        return True
    skill = find_qemu_skill_path()
    if skill is None:
        return False
    try:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = (demo_checkout_root() / candidate).resolve()
        else:
            candidate = candidate.resolve()
        return candidate == skill
    except (OSError, RuntimeError):
        return False


def _read_text_file_capped(path: Path) -> str | dict:
    try:
        data = path.read_bytes()
    except OSError as e:
        return {"error": str(e)}
    truncated = False
    if len(data) > READ_DOC_MAX_BYTES:
        data = data[:READ_DOC_MAX_BYTES]
        truncated = True
    text = data.decode("utf-8", errors="replace")
    if truncated:
        text = text + READ_DOC_TRUNCATION_MARKER
    return text


def _resolve_host_sandbox_script(token: str) -> Path | None:
    """Return the vendored sandbox.py path if token names that file."""
    vendor = vendor_sandbox_path()
    if not vendor.is_file():
        return None
    raw = Path(token).expanduser()
    candidates = []
    if raw.is_absolute():
        candidates.append(raw)
    else:
        checkout = demo_checkout_root()
        skill_dir = checkout / "vendor" / "qemu-vm"
        candidates.extend(
            [
                checkout / raw,
                skill_dir / raw,
                Path.cwd() / raw,
            ]
        )
        if token in {"scripts/sandbox.py", "./scripts/sandbox.py"}:
            candidates.append(skill_dir / "scripts" / "sandbox.py")
    for candidate in candidates:
        try:
            if candidate.resolve() == vendor:
                return vendor
        except (OSError, RuntimeError):
            continue
    return None


def _validate_host_line(line: str) -> tuple[str | None, str | None]:
    """Validate one host command line. Return (rewritten_line, error)."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return "", None
    for bad in _HOST_FORBIDDEN_SUBSTRINGS:
        if bad in stripped:
            return None, (
                "host commands must be qemu-skill RUN lines "
                "(python3 sandbox.py, mkdir, qemu-img, rm, cp); "
                f"rejected {bad!r}"
            )
    try:
        argv = shlex.split(stripped)
    except ValueError as e:
        return None, f"could not parse host command: {e}"
    if not argv:
        return "", None
    binary = Path(argv[0]).name
    if binary not in _HOST_ALLOWED_BINARIES:
        return None, (
            f"host command {binary!r} is not a qemu-skill host command; "
            "use python3 vendor/qemu-vm/scripts/sandbox.py, mkdir, qemu-img, rm, or cp"
        )
    if binary == "python3":
        if len(argv) < 2:
            return None, "python3 host commands must run vendor/qemu-vm/scripts/sandbox.py"
        resolved = _resolve_host_sandbox_script(argv[1])
        if resolved is None:
            return None, (
                "python3 host commands must run the vendored qemu-skill "
                "script vendor/qemu-vm/scripts/sandbox.py"
            )
        argv[1] = str(resolved)
        return " ".join(shlex.quote(part) for part in argv), None
    return stripped, None


def handle_host_command(params):
    """Run qemu-skill host commands from the demo checkout (not ./share/tmp)."""
    command = params.get("command")
    if not isinstance(command, str) or not command.strip():
        return {"error": "missing command (paste the qemu-skill RUN line)"}

    timeout, err = _parse_optional_int(
        params.get("timeout"), default=HOST_COMMAND_TIMEOUT_SEC, name="timeout"
    )
    if err is not None:
        return err
    if timeout is None or timeout <= 0:
        return {"error": f"invalid timeout: {params.get('timeout')!r}"}

    rewritten_lines = []
    for raw_line in command.splitlines():
        rewritten, line_err = _validate_host_line(raw_line)
        if line_err is not None:
            return {"error": line_err, "command": raw_line.strip()}
        if rewritten:
            rewritten_lines.append(rewritten)
    if not rewritten_lines:
        return {"error": "missing command (paste the qemu-skill RUN line)"}

    ensure_share_dirs()
    script = "\n".join(rewritten_lines)
    try:
        result = subprocess.run(
            script,
            shell=True,
            cwd=str(demo_checkout_root()),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "stdout": result.stdout,
            "stderr": result.stderr,
            "exit_code": result.returncode,
            "cwd": str(demo_checkout_root()),
        }
    except subprocess.TimeoutExpired:
        return {"stdout": "", "stderr": "Command timed out", "exit_code": -1}
    except Exception as e:
        return {"stdout": "", "stderr": f"Execution failed: {str(e)}", "exit_code": -2}


# ---------------------------------------------------------------------------
# read_doc: allowlisted host docs under docs/domain/ (not ./share)
# ---------------------------------------------------------------------------

DOMAIN_DOCS_REL = Path("docs") / "domain"


def find_domain_docs_root() -> Path | None:
    """Locate docs/domain relative to cwd or the package's repo checkout."""
    candidates = [
        Path.cwd() / DOMAIN_DOCS_REL,
        Path(__file__).resolve().parents[2] / DOMAIN_DOCS_REL,
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate.resolve()
    return None


def _domain_docs_allowlist(root: Path) -> set[str]:
    """Basenames without .md that may be read (every *.md under the root)."""
    return {p.stem for p in root.glob("*.md") if p.is_file()}


def _resolve_domain_doc_path(
    *, name: str | None, path: str | None, root: Path
) -> Path | dict:
    """Resolve name or path to an absolute file under docs/domain.

    Returns a Path on success, or an error dict.
    """
    if name and path:
        return {"error": "provide either name or path, not both"}
    if not name and not path:
        return {"error": "missing name or path"}

    allow = _domain_docs_allowlist(root)
    root_real = root.resolve()

    if name:
        key = name.strip()
        if key.endswith(".md"):
            key = key[: -len(".md")]
        if "/" in key or "\\" in key or key in (".", "..") or not key:
            return {"error": f"invalid doc name: {name!r}"}
        if key not in allow and key != "README":
            # README.md stem is README; also allow explicit index.
            return {
                "error": (
                    f"unknown doc name {name!r}; "
                    f"known: {', '.join(sorted(allow))}"
                )
            }
        candidate = (root / f"{key}.md").resolve()
    else:
        raw = path.strip()
        # Accept docs/domain/foo.md or ./docs/domain/foo.md
        if raw.startswith("./"):
            raw = raw[2:]
        parts = Path(raw).parts
        if ".." in parts or Path(raw).is_absolute():
            return {"error": "path must stay under docs/domain/"}
        if parts[:2] != ("docs", "domain"):
            return {
                "error": (
                    "path must be under docs/domain/ "
                    "(e.g. docs/domain/tmp-ramfs-vs-disk.md)"
                )
            }
        candidate = (Path.cwd() / raw).resolve()
        # Also try relative to domain root's parent/parent if cwd differs.
        if not candidate.is_file():
            alt = (root_real.parent.parent / raw).resolve()
            if alt.is_file():
                candidate = alt

    try:
        if os.path.commonpath([str(candidate), str(root_real)]) != str(root_real):
            return {"error": "path escapes docs/domain/"}
    except ValueError:
        return {"error": "path escapes docs/domain/"}

    if not candidate.is_file():
        return {"error": f"doc not found: {candidate.name}"}
    return candidate


def _is_qemu_skill_doc_request(*, name: str | None, path: str | None) -> bool:
    if name:
        key = name.strip()
        if key.endswith(".md"):
            key = key[: -len(".md")]
        if key in QEMU_SKILL_READ_NAMES or key.lower() in {
            n.lower() for n in QEMU_SKILL_READ_NAMES
        }:
            return True
    if path and _is_qemu_skill_read_path(path):
        return True
    return False


def _read_qemu_skill_doc() -> dict:
    skill = find_qemu_skill_path()
    if skill is None:
        return {
            "error": (
                "qemu-skill not found at vendor/qemu-vm/SKILL.md "
                "(init the vendor/qemu-vm git submodule)"
            )
        }
    text = _read_text_file_capped(skill)
    if isinstance(text, dict):
        return text
    return {
        "ok": True,
        "name": "qemu-skill",
        "path": "vendor/qemu-vm/SKILL.md",
        "content": text,
    }


def handle_read_doc(params):
    """Read qemu-skill SKILL.md or a short domain doc under docs/domain/."""
    name = params.get("name")
    path = params.get("path")
    if name is not None and not isinstance(name, str):
        return {"error": "name must be a string"}
    if path is not None and not isinstance(path, str):
        return {"error": "path must be a string"}

    if name and path:
        return {"error": "provide either name or path, not both"}
    if _is_qemu_skill_doc_request(name=name or None, path=path or None):
        return _read_qemu_skill_doc()

    root = find_domain_docs_root()
    if root is None:
        return {"error": "docs/domain/ not found (run from repo checkout)"}

    resolved = _resolve_domain_doc_path(name=name or None, path=path or None, root=root)
    if isinstance(resolved, dict):
        return resolved

    try:
        data = resolved.read_bytes()
    except OSError as e:
        return {"error": str(e)}

    truncated = False
    if len(data) > READ_DOC_MAX_BYTES:
        data = data[:READ_DOC_MAX_BYTES]
        truncated = True

    text = data.decode("utf-8", errors="replace")
    if truncated:
        text = text + READ_DOC_TRUNCATION_MARKER
    return {
        "ok": True,
        "name": resolved.stem,
        "path": f"docs/domain/{resolved.name}",
        "content": text,
    }


# Interpreters the model routinely picks when writing shell/python scripts.
# We use this list to detect and repair the common failure mode where the
# model emits a shebang without the required trailing newline, e.g.:
#
#     content="#!/bin/shdate"        -> becomes "#!/bin/sh\ndate"
#     content="#!/bin/bashecho hi"   -> becomes "#!/bin/bash\necho hi"
#
# A shebang line MUST be terminated by a newline (or at minimum a space
# before any interpreter args) for the kernel to execve it correctly. When
# the model forgets the `\n`, the resulting script looks like a single
# very long command name and the `linux` tool fails with "command not
# found" / "no such file". Normalising at write time is strictly safer
# than writing the broken file and letting the model try to debug it.
# NOTE: keep longer / more specific entries FIRST so the prefix match does
# not accidentally consume part of a longer interpreter name. For example,
# "#!/usr/bin/env python3print('x')" must match "#!/usr/bin/env python3",
# not "#!/usr/bin/env python" (which would leave "3print('x')" as tail).
_SHEBANG_INTERPRETERS = (
    "#!/usr/bin/env python3",
    "#!/usr/bin/env python",
    "#!/usr/bin/env bash",
    "#!/usr/bin/env zsh",
    "#!/usr/bin/env sh",
    "#!/usr/bin/python3",
    "#!/usr/bin/python",
    "#!/bin/bash",
    "#!/bin/zsh",
    "#!/bin/sh",
)


def _normalize_shebang_newline(content):
    """Ensure a known shebang at the start of ``content`` is followed by a
    newline.

    The model is instructed (see LFMAGENT.md) to always emit ``\\n`` after
    the shebang, but it frequently forgets. If we see one of the well-known
    interpreter prefixes at position 0 and the very next character is
    neither a newline nor whitespace (which would be valid interpreter
    arguments such as ``#!/bin/sh -eu\\n``), we insert a ``\\n`` between
    the shebang and the rest of the content.

    When the model's content already starts with a correctly terminated
    shebang, this function returns the original string unchanged.
    """
    if not isinstance(content, str) or not content.startswith("#!"):
        return content

    for prefix in _SHEBANG_INTERPRETERS:
        if content.startswith(prefix):
            tail = content[len(prefix) :]
            if tail and tail[0] not in ("\n", "\r", " ", "\t"):
                return prefix + "\n" + tail
            return content

    # Unknown shebang interpreter (e.g. "#!/opt/custom/bin/tool"). Fall back
    # to a generic rule: if the first line of content contains no newline
    # at all and begins with "#!", append a "\n" after the first token so
    # the rest of the content does not merge into the shebang path.
    if "\n" not in content:
        # No newline anywhere -> can't repair safely without guessing the
        # end of the shebang. Leave untouched; the script will fail loudly
        # at execution time and the model can retry.
        return content

    return content


def handle_write_file(params):
    path_str = params.get("file_path")
    content = params.get("content")

    if not path_str or content is None:
        return {"error": "missing file_path or content"}

    path = get_safe_path(path_str)
    if path is None:
        return {
            "error": "file_path must start with './share' (e.g. './share/tmp/foo.sh')"
        }

    # Repair a missing newline after a well-known shebang before writing.
    # This is forgiving-by-default so the model can keep moving even when
    # it forgets the `\n` escape after e.g. `#!/bin/sh`.
    content = _normalize_shebang_newline(content)

    try:
        ensure_share_dirs()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(content)
        return "SUCCESS"
    except Exception as e:
        return {"error": str(e)}


def _is_protected_share_path(real_path: str) -> bool:
    """True if real_path is under a protected ./share cache (apk/rootfs/...)."""
    real_share = os.path.realpath(SHARE_ROOT)
    for name in PROTECTED_SHARE_SUBDIRS:
        protected = os.path.realpath(os.path.join(SHARE_ROOT, name))
        try:
            if os.path.commonpath([real_path, protected]) == protected:
                return True
        except ValueError:
            continue
        # Also treat the cache root itself as protected.
        if real_path == protected or real_path == real_share:
            # share root alone is not a wipe target of clean_tmp anyway.
            pass
    return False


def handle_clean_tmp(params):
    """
    Remove files under ./share/tmp only.

    Never touches ./share/apk, ./share/rootfs, ./share/wheels, ./share/modules,
    or ./share/dl (host-fetch / guest-install caches).
    With no arguments, removes all regular files (recursively) under ./share/tmp
    while preserving the directory structure.
    With file_name, removes a single file at ./share/tmp/<file_name> (or a
    relative sub-path under ./share/tmp).
    """
    ensure_share_dirs()
    tmp_root = os.path.realpath(SHARE_TMP)
    if not os.path.isdir(tmp_root):
        return {"error": "./share/tmp does not exist"}

    file_name = params.get("file_name") if params else None
    removed = []

    try:
        if file_name:
            # Normalize user-supplied value; forbid absolute and traversal.
            if os.path.isabs(file_name) or ".." in Path(file_name).parts:
                return {"error": "invalid file_name"}

            target = os.path.abspath(os.path.join(tmp_root, file_name))
            real_target = os.path.realpath(target)

            # Must resolve under ./share/tmp specifically.
            try:
                if os.path.commonpath([real_target, tmp_root]) != tmp_root:
                    return {"error": "file_name is outside ./share/tmp"}
            except ValueError:
                return {"error": "file_name is outside ./share/tmp"}

            if _is_protected_share_path(real_target):
                return {
                    "error": (
                        "refusing to delete protected share cache "
                        "(apk/rootfs/wheels/modules/dl)"
                    )
                }

            if not os.path.exists(real_target):
                return {"error": f"{file_name} not found in ./share/tmp"}
            if os.path.isdir(real_target):
                return {"error": "clean_tmp only removes files"}

            os.remove(real_target)
            removed.append(to_display_path(real_target, is_dir=False))
        else:
            for dirpath, _dirnames, filenames in os.walk(tmp_root):
                for name in filenames:
                    entry = os.path.join(dirpath, name)
                    real_entry = os.path.realpath(entry)
                    try:
                        if os.path.commonpath([real_entry, tmp_root]) != tmp_root:
                            continue
                    except ValueError:
                        continue
                    if _is_protected_share_path(real_entry):
                        continue
                    try:
                        os.remove(entry)
                        removed.append(to_display_path(real_entry, is_dir=False))
                    except OSError:
                        continue

        return {"status": "SUCCESS", "removed": sorted(removed)}
    except Exception as e:
        return {"error": f"clean_tmp failed: {str(e)}"}


def handle_wget(params):
    """Download a URL into ./share/tmp and return metadata."""
    url = params.get("url")
    file_name = params.get("file_name")

    if not url:
        return {"error": "missing url"}

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return {"error": "url must use http or https"}

    if not file_name:
        guessed_name = os.path.basename(parsed.path)
        file_name = guessed_name or "download.bin"

    # Allow a sub-path under ./share/tmp, but forbid absolute/traversal.
    if os.path.isabs(file_name) or ".." in Path(file_name).parts:
        return {"error": "invalid file_name"}
    if not file_name or file_name.endswith("/"):
        return {"error": "invalid file_name"}

    ensure_share_dirs()
    output_path = os.path.abspath(os.path.join(SHARE_TMP, file_name))
    tmp_real = os.path.realpath(SHARE_TMP)
    try:
        if (
            os.path.commonpath(
                [os.path.realpath(os.path.dirname(output_path)), tmp_real]
            )
            != tmp_real
        ):
            return {"error": "file_name is outside ./share/tmp"}
    except ValueError:
        return {"error": "file_name is outside ./share/tmp"}

    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    try:
        with urlopen(url, timeout=30) as response:
            content = response.read()

        with open(output_path, "wb") as f:
            f.write(content)

        return {
            "status": "SUCCESS",
            "file_path": to_display_path(output_path, is_dir=False),
            "bytes": len(content),
        }
    except Exception as e:
        return {"error": f"download failed: {str(e)}"}


# Map tool names to their handler functions
TOOL_HANDLERS = {
    "linux": handle_linux_execution,
    "host": handle_host_command,
    "list_files": handle_list_files,
    "read_file": handle_read_file,
    "read_doc": handle_read_doc,
    "write_file": handle_write_file,
    "wget": handle_wget,
    "clean_tmp": handle_clean_tmp,
    "qemu_fetch": handle_qemu_fetch,
    "qemu_disk": handle_qemu_disk,
}


def _extract_args_span(tool_call_str):
    """
    Return the substring between the first '(' that follows the tool name
    and its matching ')'. The matcher walks the string respecting
    double-quoted regions and backslash escapes, so stray ')' inside a
    value (for example inside a shell command stored in `content`) does
    not close the argument list prematurely.

    Returns the args body string, or None if no balanced parenthesis pair
    can be located.
    """
    open_idx = tool_call_str.find("(")
    if open_idx < 0:
        return None

    i = open_idx + 1
    depth = 1
    in_str = False
    while i < len(tool_call_str):
        c = tool_call_str[i]
        if in_str:
            if c == "\\" and i + 1 < len(tool_call_str):
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return tool_call_str[open_idx + 1 : i]
        i += 1
    return None


# LFM3 / qwen3_coder XML tool-call markers.
TOOL_CALL_XML_START = "<tool_call>"
TOOL_CALL_XML_END = "</tool_call>"
_FUNCTION_XML_RE = re.compile(
    r"<function=([^>]+)>(.*?)</function>", re.DOTALL | re.IGNORECASE
)
_PARAMETER_XML_RE = re.compile(
    r"<parameter=([^>]+)>(.*?)</parameter>", re.DOTALL | re.IGNORECASE
)
_TOOL_CALL_XML_RE = re.compile(
    r"<tool_call>(.*?)</tool_call>", re.DOTALL | re.IGNORECASE
)

# MiniCPM5 XML: <function name="fn"><param name="p">value</param></function>
# Distinct from LFM3's <function=fn> (no `name=` attribute).
MINICPM_FUNCTION_MARKER = "<function name="
_MINICPM_FUNCTION_RE = re.compile(
    r"<function\s+name=(['\"])([^'\"]+)\1\s*>(.*?)</function>",
    re.DOTALL | re.IGNORECASE,
)
_MINICPM_PARAM_RE = re.compile(
    r"<param\s+name=(['\"])([^'\"]+)\1\s*>(.*?)</param>",
    re.DOTALL | re.IGNORECASE,
)
_CDATA_RE = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.DOTALL)
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _strip_xml_param_value(value: str) -> str:
    """Normalize a qwen3_coder / LFM3 parameter body.

    Liquid's examples wrap values with a leading/trailing newline inside the
    parameter tags. Strip one outer newline pair so ``content`` for scripts
    keeps the intended shebang line without an extra blank first line, while
    preserving interior newlines.
    """
    if value.startswith("\n"):
        value = value[1:]
    if value.endswith("\n"):
        value = value[:-1]
    return value


def _unwrap_minicpm_param_value(value: str) -> str:
    """Unwrap MiniCPM CDATA and normalize outer newlines."""
    if not isinstance(value, str):
        return ""
    stripped = value.strip()
    match = _CDATA_RE.fullmatch(stripped)
    if match:
        return match.group(1)
    # Template may leave whitespace around a CDATA-only body.
    embedded = _CDATA_RE.search(value)
    if embedded and value.strip().startswith("<![CDATA["):
        return embedded.group(1)
    return _strip_xml_param_value(value)


def strip_think_blocks(text: str) -> str:
    """Remove MiniCPM / hybrid ``<think>...</think>`` blocks from model text."""
    if not isinstance(text, str) or "<think>" not in text.lower():
        return text
    return _THINK_BLOCK_RE.sub("", text)


def extract_minicpm_tool_calls(text: str) -> list[dict]:
    """
    Parse MiniCPM5 XML tool calls from model output.

    Expected shape::

        <think>optional reasoning</think>
        <function name="write_file"><param name="file_path">./share/tmp/a.sh</param>
        <param name="content"><![CDATA[#!/bin/sh
        date]]></param></function>

    Returns a list of ``{"name": str, "arguments": dict}``. Empty when no
    well-formed MiniCPM function call is present.
    """
    if not isinstance(text, str):
        return []
    # Fast reject: require the MiniCPM attribute form (not LFM3 <function=name>).
    if "function" not in text.lower() or "name=" not in text.lower():
        return []
    if MINICPM_FUNCTION_MARKER not in text and "<function name='" not in text:
        # Also accept single-quoted name= form via the regex below; marker check
        # above covers the common double-quote path from the chat template.
        if not re.search(r"<function\s+name=", text, re.IGNORECASE):
            return []

    calls = []
    for match in _MINICPM_FUNCTION_RE.finditer(text):
        func_name = match.group(2).strip()
        func_body = match.group(3)
        params = {}
        for param_match in _MINICPM_PARAM_RE.finditer(func_body):
            param_name = param_match.group(2).strip()
            params[param_name] = _unwrap_minicpm_param_value(param_match.group(3))
        calls.append({"name": func_name, "arguments": params})
    return calls


def extract_xml_tool_calls(text: str) -> list[dict]:
    """
    Parse LFM3 XML / qwen3_coder tool calls from model output.

    Expected shape::

        <tool_call>
        <function=write_file>
        <parameter=file_path>
        ./share/tmp/run.sh
        </parameter>
        <parameter=content>
        #!/bin/sh
        date
        </parameter>
        </function>
        </tool_call>

    Returns a list of ``{"name": str, "arguments": dict}``. Empty when no
    well-formed XML tool call is present.
    """
    if not isinstance(text, str) or TOOL_CALL_XML_START not in text:
        return []

    calls = []
    for block in _TOOL_CALL_XML_RE.findall(text):
        for func_name, func_body in _FUNCTION_XML_RE.findall(block):
            params = {}
            for param_name, param_value in _PARAMETER_XML_RE.findall(func_body):
                params[param_name.strip()] = _strip_xml_param_value(param_value)
            calls.append({"name": func_name.strip(), "arguments": params})
    return calls


def _dispatch_tool(tool_name: str, params: dict) -> str:
    handler = TOOL_HANDLERS.get(tool_name)
    if not handler:
        return json.dumps({"error": f"Unknown tool: {tool_name}"})
    result = handler(params)
    if isinstance(result, (dict, list)):
        return json.dumps(result)
    return json.dumps(str(result))


def _tool_call_minicpm(tool_call_str: str) -> str | None:
    """Dispatch the first MiniCPM XML tool call, or return None if none found."""
    calls = extract_minicpm_tool_calls(tool_call_str)
    if not calls:
        return None
    call = calls[0]
    return _dispatch_tool(call["name"], call["arguments"])


def _tool_call_xml(tool_call_str: str) -> str | None:
    """Dispatch the first LFM3 XML tool call, or return None if none found."""
    calls = extract_xml_tool_calls(tool_call_str)
    if not calls:
        return None
    call = calls[0]
    return _dispatch_tool(call["name"], call["arguments"])


def _tool_call_pythonic(tool_call_str: str) -> str:
    """
    Legacy LFM2.5 pythonic path (kept as a fallback for older transcripts).

    Input looks like (the wrappers are optional)::

        <|tool_call_start|>[tool_name(key="value", key2="value")]<|tool_call_end|>

    Values are C-style double-quoted strings; parse_tool_args() decodes the
    common escape sequences.
    """
    match = re.search(r"(\w+)\(", tool_call_str)
    if not match:
        return json.dumps({"error": "Invalid tool call format"})

    tool_name = match.group(1)
    args_str = _extract_args_span(tool_call_str[match.start() :])
    if args_str is None:
        return json.dumps(
            {"error": "Invalid tool call format: unbalanced parentheses"}
        )

    params = parse_tool_args(args_str)
    return _dispatch_tool(tool_name, params)


def tool_call(tool_call_str):
    """
    Parse a tool-call string and dispatch it to the matching handler.

    Preference order:

    1. MiniCPM5 ``<function name="…"><param name="…">…</param></function>``
    2. LFM3 XML / qwen3_coder (``<tool_call>`` / ``<function=`` / ``<parameter=``)
    3. Legacy LFM2.5 pythonic ``name(key="value")``
    """
    try:
        minicpm_result = _tool_call_minicpm(tool_call_str)
        if minicpm_result is not None:
            return minicpm_result
        xml_result = _tool_call_xml(tool_call_str)
        if xml_result is not None:
            return xml_result
        return _tool_call_pythonic(tool_call_str)
    except Exception as e:
        return json.dumps({"error": f"Execution failed: {str(e)}"})


TOOLS = [
    {
        "name": "host",
        "description": (
            "Run a qemu-skill host command from the demo checkout. Use this for "
            "SKILL.md host lines and every --guide RUN/NEXT command "
            "(python3 …/sandbox.py, mkdir, qemu-img, rm, cp). cwd is the repo "
            "root, not ./share/tmp, so vendor/qemu-vm/scripts/sandbox.py resolves. "
            "Paste the RUN block exactly, including multiple lines. Default "
            "timeout=600. Returns JSON {stdout, stderr, exit_code, cwd}."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": (
                        "Exact host command or RUN block from qemu-skill. "
                        "Do not wrap it in a ./share/tmp script."
                    ),
                },
                "timeout": {
                    "type": "string",
                    "description": (
                        "Optional host timeout in seconds (default '600')."
                    ),
                },
            },
            "required": ["command"],
        },
    },
    {
        "name": "linux",
        "description": (
            "Runs a guest shell script under ./share (typically ./share/tmp). "
            "Use this only for a guest task body after qemu-skill says to run "
            "a script in the VM. Do not put --guide or sandbox.py host commands "
            "in a linux script: linux cwd is ./share/tmp. "
            "With sandbox ON the guest is toybox sh (no network, cwd is share tmp); "
            "returns JSON {stdout, stderr, exit_code, console_log?}. "
            "Optional attach=./share/dl/*.qcow2 exposes the disk as /dev/vda. "
            "Default memory=256; use memory=512 for gcc install/compile. "
            "Default timeout=300. If a binary is missing, use qemu_fetch on the "
            "host then retry (e.g. sbx-apk add after fetch-apk). Long logic: "
            "write a helper and run via sbx-chroot sh after busybox is installed."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "script_file_name": {
                    "type": "string",
                    "description": (
                        "Path to the script; MUST start with './share/' "
                        "(e.g. './share/tmp/run.sh'). First create it with write_file."
                    ),
                },
                "action": {
                    "type": "string",
                    "enum": ["run"],
                    "description": "run action will run the script.",
                },
                "attach": {
                    "type": "string",
                    "description": (
                        "Optional qcow2/raw disk under ./share to attach as "
                        "/dev/vda (e.g. './share/dl/alpine-c.qcow2')."
                    ),
                },
                "memory": {
                    "type": "string",
                    "description": (
                        "Optional guest RAM in MB (default '256'). Use '512' "
                        "for gcc install/compile on 8 GB Macs."
                    ),
                },
                "timeout": {
                    "type": "string",
                    "description": (
                        "Optional guest timeout in seconds (default '300')."
                    ),
                },
            },
            "required": ["script_file_name", "action"],
        },
    },
    {
        "name": "qemu_disk",
        "description": (
            "Host-only disk image helper via qemu-img. "
            "action=create makes a qcow2 under ./share/dl/ (default size 1G); "
            "action=info returns qemu-img JSON. Never create huge disks inside "
            "the guest ramdisk."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["create", "info"],
                    "description": "create a new image, or info on an existing one.",
                },
                "path": {
                    "type": "string",
                    "description": (
                        "Disk path under ./share (e.g. './share/dl/alpine-c.qcow2')."
                    ),
                },
                "size": {
                    "type": "string",
                    "description": "For create: size string (default '1G').",
                },
                "format": {
                    "type": "string",
                    "enum": ["qcow2", "raw"],
                    "description": "For create: image format (default qcow2).",
                },
                "force": {
                    "type": "string",
                    "description": (
                        "Optional. Set to 'true' to overwrite an existing disk "
                        "(confirm with the user first)."
                    ),
                },
            },
            "required": ["action", "path"],
        },
    },
    {
        "name": "qemu_fetch",
        "description": (
            "Host-only download into ./share caches for the offline QEMU guest. "
            "kind=apk -> ./share/apk (then guest: sbx-apk add ...); "
            "kind=url -> ./share/dl; kind=pypi -> ./share/wheels; "
            "kind=modules -> ./share/modules. Guest has no network."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["apk", "url", "pypi", "modules"],
                    "description": "Which fetch backend to use.",
                },
                "items": {
                    "type": "string",
                    "description": (
                        "Space-separated package names, URLs, or module names "
                        "(e.g. 'python3 gcc' or 'https://example.com/a.tgz')."
                    ),
                },
                "refresh_index": {
                    "type": "string",
                    "description": (
                        "Optional. For kind=apk, set to 'true' to re-download APKINDEX."
                    ),
                },
            },
            "required": ["kind", "items"],
        },
    },
    {
        "name": "list_files",
        "description": (
            "Lists files in a directory under ./share. Returned entries are "
            "prefixed with './share/...'; directories end with a trailing '/'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "description": (
                        "Directory path; MUST start with './share' "
                        "(e.g. './share', './share/tmp')."
                    ),
                },
            },
            "required": ["location"],
        },
    },
    {
        "name": "read_file",
        "description": (
            "Reads a file under ./share, or the qemu-skill file "
            "vendor/qemu-vm/SKILL.md."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": (
                        "Path to a file; MUST start with './share/' "
                        "(e.g. './share/tmp/foo.sh'), or be "
                        "'vendor/qemu-vm/SKILL.md' to load qemu-skill."
                    ),
                }
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "read_doc",
        "description": (
            "Load qemu-skill with name=qemu-skill (vendor/qemu-vm/SKILL.md), "
            "or read a short domain/exercise doc under docs/domain/. "
            "Provide name OR path, not both."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": (
                        "Doc key: 'qemu-skill' for vendor/qemu-vm/SKILL.md, "
                        "or a docs/domain/ key such as 'alpine-static-c-exercise'."
                    ),
                },
                "path": {
                    "type": "string",
                    "description": (
                        "Repo-relative path: 'vendor/qemu-vm/SKILL.md' or a "
                        "path under docs/domain/ "
                        "(e.g. 'docs/domain/tmp-ramfs-vs-disk.md')."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "write_file",
        "description": (
            "Writes content to a file under ./share. Subdirectories under "
            "./share are created automatically."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": (
                        "Destination path; MUST start with './share/' "
                        "(e.g. './share/tmp/run.sh')."
                    ),
                },
                "content": {
                    "type": "string",
                    "description": "The content to write to the file",
                },
            },
            "required": ["file_path", "content"],
        },
    },
    {
        "name": "wget",
        "description": "Downloads a URL into ./share/tmp.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "HTTP/HTTPS URL to download",
                },
                "file_name": {
                    "type": "string",
                    "description": (
                        "Optional output path relative to ./share/tmp "
                        "(e.g. 'a.zip' or 'nested/x.bin'). May include "
                        "subdirectories; must not start with '/' or contain '..'."
                    ),
                },
            },
            "required": ["url"],
        },
    },
    {
        "name": "clean_tmp",
        "description": (
            "Removes files from ./share/tmp only. Never deletes ./share/apk, "
            "./share/rootfs, ./share/wheels, ./share/modules, or ./share/dl. "
            "With no arguments, removes every regular file under ./share/tmp "
            "(recursively). With file_name, removes just that file (relative "
            "to ./share/tmp). Destructive — confirm with the user first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "file_name": {
                    "type": "string",
                    "description": (
                        "Optional file path relative to ./share/tmp "
                        "(e.g. 'run_date.sh' or 'sub/x.bin'). If omitted, "
                        "all files under ./share/tmp are removed."
                    ),
                },
            },
            "required": [],
        },
    },
]
