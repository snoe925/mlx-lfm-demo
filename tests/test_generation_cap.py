"""Per-turn time limit and truncation handling (no model load)."""

from __future__ import annotations

from types import SimpleNamespace

from mlx_lfm_demo.chat import Chat
from mlx_lfm_demo.main import _run_tool_loop
from mlx_lfm_demo.model import (
    DEFAULT_CONTEXT_TOKENS,
    DEFAULT_MAX_TOKENS,
    DEFAULT_TURN_TIMEOUT_SECONDS,
    MINICPM_CONTEXT_TOKENS,
    MINICPM_MAX_TOKENS,
)


def test_turn_timeout_is_fifteen_minutes_and_token_ceilings_match_context():
    assert DEFAULT_TURN_TIMEOUT_SECONDS == 15 * 60
    assert DEFAULT_CONTEXT_TOKENS == 262144
    assert MINICPM_CONTEXT_TOKENS == 131072
    assert DEFAULT_MAX_TOKENS == DEFAULT_CONTEXT_TOKENS
    assert MINICPM_MAX_TOKENS == MINICPM_CONTEXT_TOKENS
    assert DEFAULT_MAX_TOKENS > 16384
    assert MINICPM_MAX_TOKENS > 16384


def test_max_tokens_for_prompt_uses_remaining_context():
    chat = Chat.__new__(Chat)
    chat.backend = "mlx-vlm"
    chat.tokenizer = SimpleNamespace(encode=lambda prompt: list(prompt))
    chat.processor = chat.tokenizer

    remaining = chat.max_tokens_for_prompt("abcd")
    assert remaining == DEFAULT_CONTEXT_TOKENS - 4

    chat.backend = "mlx-lm"
    remaining = chat.max_tokens_for_prompt("abcd")
    assert remaining == MINICPM_CONTEXT_TOKENS - 4


def test_record_generation_chunk_keeps_empty_terminal_finish_reason():
    chat = Chat.__new__(Chat)
    chat.last_finish_reason = None
    chat.last_generation_tokens = 0
    chat.last_max_tokens = DEFAULT_MAX_TOKENS

    chat._record_generation_chunk(
        SimpleNamespace(text="hello", finish_reason=None, generation_tokens=1)
    )
    chat._record_generation_chunk(
        SimpleNamespace(text="", finish_reason="length", generation_tokens=12)
    )

    assert chat.last_finish_reason == "length"
    assert chat.last_generation_tokens == 12
    assert chat.generation_truncated() is True


def test_finalize_generation_status_infers_length_when_finish_reason_missing():
    chat = Chat.__new__(Chat)
    chat.backend = "mlx-vlm"
    chat.last_finish_reason = None
    chat.last_generation_tokens = 32
    chat.last_max_tokens = 32

    chat._finalize_generation_status()

    assert chat.last_finish_reason == "length"
    assert chat.generation_truncated() is True


def test_consume_stream_stops_on_complete_tool_call():
    chat = Chat.__new__(Chat)
    chat.last_finish_reason = None
    chat.last_generation_tokens = 0
    chat.last_max_tokens = DEFAULT_MAX_TOKENS
    chat.last_turn_timeout_seconds = 900
    chat.last_elapsed_seconds = 0.0

    chunks = [
        SimpleNamespace(text="<tool_call>\n", finish_reason=None, generation_tokens=1),
        SimpleNamespace(
            text="<function=host>\n<parameter=command>\n"
            "python3 vendor/qemu-vm/scripts/sandbox.py --home ./.qemu-vm -c 'date' --json\n"
            "</parameter>\n</function>\n</tool_call>",
            finish_reason=None,
            generation_tokens=2,
        ),
        SimpleNamespace(text=" SHOULD_NOT_APPEAR", finish_reason=None, generation_tokens=3),
    ]

    text = chat._consume_generation_stream(chunks)

    assert "SHOULD_NOT_APPEAR" not in text
    assert "<function=host>" in text
    assert chat.last_finish_reason == "stop"
    assert chat.generation_truncated() is False


def test_consume_stream_stops_on_time_limit(monkeypatch):
    chat = Chat.__new__(Chat)
    chat.last_finish_reason = None
    chat.last_generation_tokens = 0
    chat.last_max_tokens = DEFAULT_MAX_TOKENS
    chat.last_turn_timeout_seconds = 15 * 60
    chat.last_elapsed_seconds = 0.0

    times = iter([100.0, 100.5, 100.0 + (15 * 60), 100.0 + (15 * 60)])
    monkeypatch.setattr("mlx_lfm_demo.chat.time.monotonic", lambda: next(times))

    chunks = [
        SimpleNamespace(text="still ", finish_reason=None, generation_tokens=1),
        SimpleNamespace(text="writing", finish_reason=None, generation_tokens=2),
        SimpleNamespace(text=" more", finish_reason=None, generation_tokens=3),
    ]

    text = chat._consume_generation_stream(chunks)

    assert text == "still writing"
    assert chat.last_finish_reason == "timeout"
    assert chat.generation_truncated() is True


class _FakeChat:
    def __init__(self, replies):
        self.replies = list(replies)
        self.last_finish_reason = None
        self.last_generation_tokens = 0
        self.last_max_tokens = DEFAULT_MAX_TOKENS
        self.last_turn_timeout_seconds = DEFAULT_TURN_TIMEOUT_SECONDS
        self.last_elapsed_seconds = 0.0
        self.tool_calls = 0

    def chat(self, conversation):
        reply = self.replies.pop(0)
        self.last_finish_reason = reply.get("finish_reason")
        self.last_generation_tokens = reply.get("generation_tokens", 0)
        self.last_elapsed_seconds = reply.get("elapsed_seconds", 0.0)
        return list(conversation) + [
            {"role": "assistant", "content": reply["content"]}
        ]

    def execute_tool_calls(self, conversation):
        last = conversation[-1]
        content = last.get("content") or ""
        if last.get("role") == "assistant" and "<function=host>" in content:
            self.tool_calls += 1
            return list(conversation) + [{"role": "tool", "content": '{"exit_code": 0}'}]
        return conversation


def test_tool_loop_warns_when_truncated_turn_has_no_tool_call(capsys):
    chat = _FakeChat(
        [
            {
                "content": "The checkout is /Users/snoe/src/ml",
                "finish_reason": "length",
                "generation_tokens": 32,
            }
        ]
    )

    _run_tool_loop(chat, [{"role": "user", "content": "follow the guide"}], 4, None)

    out = capsys.readouterr().out
    assert "WARNING: generation hit the context token ceiling" in out
    assert "truncated generation produced no complete tool call" in out
    assert "\nuser\n" not in out
    assert chat.tool_calls == 0


def test_tool_loop_warns_when_time_limit_hits_with_no_tool_call(capsys):
    chat = _FakeChat(
        [
            {
                "content": "The checkout is /Users/snoe/src/ml",
                "finish_reason": "timeout",
                "generation_tokens": 4000,
                "elapsed_seconds": 900.0,
            }
        ]
    )

    _run_tool_loop(chat, [{"role": "user", "content": "follow the guide"}], 4, None)

    out = capsys.readouterr().out
    assert "WARNING: generation hit the time limit" in out
    assert "limit 900s" in out
    assert "truncated generation produced no complete tool call" in out
    assert "\nuser\n" not in out
    assert chat.tool_calls == 0


def test_tool_loop_still_prints_user_for_complete_final_answer(capsys):
    chat = _FakeChat(
        [
            {
                "content": "The nearest star is the Sun.",
                "finish_reason": "stop",
                "generation_tokens": 12,
            }
        ]
    )

    _run_tool_loop(chat, [{"role": "user", "content": "nearest star?"}], 4, None)

    out = capsys.readouterr().out
    assert "WARNING: generation hit the time limit" not in out
    assert "WARNING: generation hit the context token ceiling" not in out
    assert "user" in out.splitlines()


def test_tool_loop_executes_complete_tool_call_even_if_truncated(capsys):
    chat = _FakeChat(
        [
            {
                "content": "<tool_call><function=host><parameter=command>python3 vendor/qemu-vm/scripts/sandbox.py --home ./.qemu-vm -c 'date' --json</parameter></function></tool_call>",
                "finish_reason": "timeout",
                "generation_tokens": 80,
                "elapsed_seconds": 900.0,
            },
            {
                "content": "done",
                "finish_reason": "stop",
                "generation_tokens": 4,
            },
        ]
    )

    _run_tool_loop(chat, [{"role": "user", "content": "run it"}], 4, None)

    out = capsys.readouterr().out
    assert "WARNING: generation hit the time limit" in out
    assert chat.tool_calls == 1
    assert "truncated generation produced no complete tool call" not in out
    assert "user" in out.splitlines()
