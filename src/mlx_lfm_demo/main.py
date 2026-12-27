import argparse
import os
import re
import sys
import json
import datetime
from .lfm_chat import LfmChat, _assistant_has_tool_call
from .model import DEFAULT_MODEL_NAME, BACKEND_MLX_VLM, BACKEND_MLX_LM
from . import tools


def _print_new_messages(previous, current):
    for message in current[len(previous) :]:
        role = message.get("role")
        if role == "assistant":
            print(message.get("content", ""))
        elif role == "tool":
            print(f"[tool] {message.get('content', '')}")
        elif role == "user":
            print("user")


def _append_new_messages_jsonl(jsonl_path, previous_conversation, current_conversation):
    new_messages = current_conversation[len(previous_conversation):]
    if not new_messages:
        return
    with open(jsonl_path, "a") as f:
        for msg in new_messages:
            enriched = {**msg, "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat()}
            f.write(json.dumps(enriched, ensure_ascii=False) + "\n")


def _log_event(jsonl_path, event_type, **extra):
    timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
    event = {"role": "event", "event": event_type, "timestamp": timestamp, **extra}
    with open(jsonl_path, "a") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


def _rotate_jsonl_log(jsonl_path):
    """Rotate an existing JSONL log to ``<jsonl_path>.<N>``.

    The first rotation produces ``<jsonl_path>.0``, the second ``.1``, and so
    on. The next suffix is chosen by scanning the parent directory for files
    matching ``<basename>.<int>`` and taking ``max + 1``. Returns the new path
    on success, or ``None`` if there was nothing to rotate.
    """
    if not jsonl_path or not os.path.exists(jsonl_path):
        return None

    parent = os.path.dirname(jsonl_path) or "."
    base = os.path.basename(jsonl_path)
    pattern = re.compile(r"^" + re.escape(base) + r"\.(\d+)$")

    max_n = -1
    try:
        entries = os.listdir(parent)
    except OSError:
        entries = []
    for name in entries:
        match = pattern.match(name)
        if match is None:
            continue
        try:
            n = int(match.group(1))
        except ValueError:
            continue
        if n > max_n:
            max_n = n

    rotated = f"{jsonl_path}.{max_n + 1}"
    os.rename(jsonl_path, rotated)
    return rotated


def _assistant_tool_signature(content: str) -> str:
    """Stable fingerprint of the first tool call in an assistant message."""
    if not content:
        return ""
    # Prefer MiniCPM, then LFM3 XML function name + arguments.
    calls = tools.extract_minicpm_tool_calls(content) or tools.extract_xml_tool_calls(
        content
    )
    if calls:
        call = calls[0]
        args = call.get("arguments") or {}
        return json.dumps(
            {"name": call.get("name"), "arguments": args},
            sort_keys=True,
            ensure_ascii=False,
        )
    return content.strip()


def _strip_tool_nudge(tool_content: str) -> str:
    """Remove the optional post-tool run-loop nudge before JSON parsing."""
    from .lfm_chat import TOOL_RESULT_NUDGE

    if not tool_content:
        return tool_content
    if tool_content.endswith(TOOL_RESULT_NUDGE):
        return tool_content[: -len(TOOL_RESULT_NUDGE)]
    marker = "\n\n[Tool result above."
    idx = tool_content.find(marker)
    if idx >= 0:
        return tool_content[:idx]
    return tool_content


def _tool_result_looks_failed(tool_content: str) -> bool:
    """Heuristic: treat harness errors and any nonzero guest exit as failed.

    Guest exit_code > 0 (e.g. 127 missing mkfs.ext4) must trip anti-spin the
    same way as harness exit_code < 0 or an explicit JSON ``error`` key.
    """
    if not tool_content:
        return True
    body = _strip_tool_nudge(tool_content)
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return "error" in body.lower()
    if isinstance(payload, dict):
        if "error" in payload:
            return True
        exit_code = payload.get("exit_code")
        if exit_code is not None and int(exit_code) != 0:
            return True
    return False


def _run_tool_loop(chat, conversation, max_turns, jsonl_path):
    """Drive chat → tool → chat until done, with anti-spin on identical failures."""
    last_failed_signature = None
    for _ in range(max_turns):
        previous_conversation = list(conversation)
        print("model", flush=True)
        conversation = chat.chat(conversation)
        _print_new_messages(previous_conversation, conversation)
        if jsonl_path:
            _append_new_messages_jsonl(
                jsonl_path, previous_conversation, conversation
            )

        assistant_content = ""
        if conversation and conversation[-1].get("role") == "assistant":
            assistant_content = conversation[-1].get("content") or ""
        signature = _assistant_tool_signature(assistant_content)
        finish_reason = getattr(chat, "last_finish_reason", None)
        truncated = finish_reason in ("length", "timeout")
        if truncated:
            max_tokens = getattr(chat, "last_max_tokens", None)
            tokens = getattr(chat, "last_generation_tokens", None)
            timeout = getattr(chat, "last_turn_timeout_seconds", None)
            elapsed = getattr(chat, "last_elapsed_seconds", None)
            if finish_reason == "timeout":
                elapsed_note = (
                    f" after {elapsed:.0f}s" if isinstance(elapsed, (int, float)) else ""
                )
                limit_note = (
                    f" (limit {timeout:.0f}s)"
                    if isinstance(timeout, (int, float))
                    else ""
                )
                print(
                    "WARNING: generation hit the time limit"
                    f"{elapsed_note}{limit_note}; this assistant turn was truncated.",
                    flush=True,
                )
            else:
                cap_note = f" after {tokens} tokens" if tokens else ""
                limit_note = f" (max_tokens={max_tokens})" if max_tokens else ""
                print(
                    "WARNING: generation hit the context token ceiling"
                    f"{cap_note}{limit_note}; this assistant turn was truncated.",
                    flush=True,
                )
            if jsonl_path:
                _log_event(
                    jsonl_path,
                    "generation_truncated",
                    finish_reason=finish_reason,
                    generation_tokens=tokens,
                    max_tokens=max_tokens,
                    timeout_seconds=timeout,
                    elapsed_seconds=elapsed,
                )

        previous_conversation = list(conversation)
        conversation = chat.execute_tool_calls(conversation)
        _print_new_messages(previous_conversation, conversation)
        if jsonl_path:
            _append_new_messages_jsonl(
                jsonl_path, previous_conversation, conversation
            )

        if len(previous_conversation) == len(conversation):
            if truncated and not _assistant_has_tool_call(assistant_content):
                print(
                    "Stopping: truncated generation produced no complete tool call; "
                    "this is not a finished answer.",
                    flush=True,
                )
                break
            print("user", flush=True)
            break

        tool_content = ""
        if conversation and conversation[-1].get("role") == "tool":
            tool_content = conversation[-1].get("content") or ""

        if signature and _tool_result_looks_failed(tool_content):
            if last_failed_signature is not None and signature == last_failed_signature:
                print(
                    "Stopping: repeated identical failed tool call "
                    "(anti-spin). Adjust the script or fetch, then /go again.",
                    flush=True,
                )
                break
            last_failed_signature = signature
        else:
            last_failed_signature = None

    return conversation


def main():
    parser = argparse.ArgumentParser(
        prog="mlx-lfm-demo",
        description=(
            "Interactive LFM chat CLI. Linux commands in the guest go through "
            "qemu-skill via the host tool."
        ),
    )
    parser.add_argument(
        "--prompt",
        type=str,
        help="File containing the prompt to send. If '-', read from stdin.",
    )
    parser.add_argument(
        "--no-jsonl",
        action="store_true",
        help="Disable automatic JSONL chat logging (default: logs to chat_log.jsonl).",
    )
    parser.add_argument(
        "--jsonl-path",
        type=str,
        default="chat_log.jsonl",
        help="Path for the JSONL chat log (default: chat_log.jsonl).",
    )
    parser.add_argument(
        "--scenario",
        choices=["alpine-static-c"],
        help=(
            "Append a scenario overlay to the system prompt. "
            "alpine-static-c: compiler-on-disk L4 demo (raises default max turns)."
        ),
    )
    parser.add_argument(
        "--inject-exercise",
        action="store_true",
        help=(
            "With --scenario alpine-static-c, also inject the full guest script "
            "bodies into the system prompt (hybrid docs path for weaker models)."
        ),
    )
    parser.add_argument(
        "--max-turns",
        type=int,
        default=None,
        help="Max tool-loop turns for --prompt mode (default 20; 32 with alpine-static-c).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help=(
            "HF / MLX model id or alias. Default: "
            f"{DEFAULT_MODEL_NAME}. Aliases: lfm3, minicpm5 "
            "(openbmb/MiniCPM5-2B-MLX via mlx-lm)."
        ),
    )
    parser.add_argument(
        "--backend",
        choices=[BACKEND_MLX_VLM, BACKEND_MLX_LM],
        default=None,
        help=(
            "Inference backend. Default: mlx-vlm for LFM3, mlx-lm for MiniCPM. "
            "Override only when needed."
        ),
    )
    args = parser.parse_args()

    if args.inject_exercise and args.scenario != "alpine-static-c":
        parser.error("--inject-exercise requires --scenario alpine-static-c")

    tools.ensure_share_dirs()

    # Resolve JSONL logging path
    jsonl_path = None if args.no_jsonl else args.jsonl_path

    # Rotate any existing JSONL log to chat_log.jsonl.N before opening a fresh
    # one for this session.
    if jsonl_path:
        rotated = _rotate_jsonl_log(jsonl_path)
        if rotated:
            print(f"Rotated previous chat log to {rotated}")
        _log_event(jsonl_path, "session_start")

    # Initialize the chat instance once and reuse it across prompt-mode and
    # interactive mode. LfmChat() loads model weights which is the slowest
    # step in startup; constructing it twice (once just to grab system_content
    # for logging) would double that cost.
    chat = LfmChat(model_name=args.model, backend=args.backend)
    print(f"Model: {chat.model_name} (backend={chat.backend})")

    if args.scenario == "alpine-static-c":
        from .alpine_static_c import build_system_overlay

        chat.system_content = build_system_overlay(
            chat.system_content, inject_exercise=args.inject_exercise
        )
        inject_note = " + inject-exercise" if args.inject_exercise else ""
        print(f"Scenario overlay: alpine-static-c (compiler-on-disk L4){inject_note}")

    if jsonl_path:
        _log_event(
            jsonl_path,
            "system_prompt",
            content=chat.system_content,
            model=chat.model_name,
            backend=chat.backend,
        )

    # Handle prompt argument if provided
    if args.prompt is not None:
        if args.prompt == "-":
            # Read from stdin
            prompt_content = sys.stdin.read()
        else:
            # Read from file
            try:
                with open(args.prompt, "r") as f:
                    prompt_content = f.read()
            except FileNotFoundError:
                print(f"Error: Prompt file '{args.prompt}' not found.", file=sys.stderr)
                sys.exit(1)
            except Exception as e:
                print(f"Error reading prompt file '{args.prompt}': {e}", file=sys.stderr)
                sys.exit(1)

        # Conversation history with the prompt as the first user message
        conversation = [{"role": "user", "content": prompt_content}]

        # Process the chat loop (anti-spin: stop on repeated identical failed tools)
        if args.max_turns is not None:
            max_turns = args.max_turns
        elif args.scenario == "alpine-static-c":
            max_turns = 32
        else:
            max_turns = 20
        conversation = _run_tool_loop(chat, conversation, max_turns, jsonl_path)
        sys.exit(0)

    # Interactive mode with scenario: seed the default user ask as a hint.
    if args.scenario == "alpine-static-c":
        from .alpine_static_c import USER_PROMPT as _ALPINE_USER_PROMPT

        print(f"Hint (paste or edit): {_ALPINE_USER_PROMPT}\n")

    # Initialize conversation history for interactive mode
    conversation = []

    print(
        "Enter your messages. Type '/go' or press Enter twice to process the accumulated messages."
    )
    print("Type '/clear' to clear conversation history.")
    print("Type '/context' to dump conversation context as JSON.")
    print("Type '/quit' to exit.")
    print("Type Ctrl+D (Unix) or Ctrl+Z (Windows) to exit.\n")

    previous_blank = False
    try:
        while True:
            # Read a line from stdin
            line = sys.stdin.readline()
            if not line:  # EOF
                break
            line = line.rstrip("\n")

            # Two consecutive blank lines act as /go
            if line == "":
                if previous_blank:
                    line = "/go"
                    previous_blank = False
                else:
                    previous_blank = True
                    continue
            else:
                previous_blank = False

            if line == "/go":
                conversation = _run_tool_loop(chat, conversation, 20, jsonl_path)
            elif line == "/clear":
                # Clear the conversation history
                conversation = []
                if jsonl_path:
                    _log_event(jsonl_path, "clear")
                print("Conversation history cleared.")
            elif line == "/context":
                # Dump conversation context as JSON
                print(json.dumps(conversation, indent=2))
            elif line == "/quit":
                # Exit the program
                if jsonl_path:
                    _log_event(jsonl_path, "session_end")
                break
            else:
                # Add user message to conversation
                conversation.append({"role": "user", "content": line})
                if jsonl_path:
                    _append_new_messages_jsonl(jsonl_path, conversation[:-1], conversation)

    except KeyboardInterrupt:
        print("\nExiting...")

    print("Chat session ended.")


if __name__ == "__main__":
    main()
