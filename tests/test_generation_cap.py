"""Per-turn token cap and truncation handling (no model load)."""

from __future__ import annotations

from types import SimpleNamespace

from mlx_lfm_demo.chat import Chat
from mlx_lfm_demo.main import _run_tool_loop
from mlx_lfm_demo.model import DEFAULT_MAX_TOKENS, MINICPM_MAX_TOKENS


def test_generation_caps_are_raised_and_consistent():
    assert DEFAULT_MAX_TOKENS == 16384
    assert MINICPM_MAX_TOKENS == DEFAULT_MAX_TOKENS


def test_record_generation_chunk_keeps_empty_terminal_finish_reason():
    chat = Chat.__new__(Chat)
    chat.last_finish_reason = None
    chat.last_generation_tokens = 0
    chat.last_max_tokens = DEFAULT_MAX_TOKENS

    chat._record_generation_chunk(SimpleNamespace(text="hello", finish_reason=None, generation_tokens=1))
    chat._record_generation_chunk(
        SimpleNamespace(text="", finish_reason="length", generation_tokens=16384)
    )

    assert chat.last_finish_reason == "length"
    assert chat.last_generation_tokens == 16384
    assert chat.generation_truncated() is True


def test_finalize_generation_status_infers_length_when_finish_reason_missing():
    chat = Chat.__new__(Chat)
    chat.backend = "mlx-vlm"
    chat.last_finish_reason = None
    chat.last_generation_tokens = DEFAULT_MAX_TOKENS
    chat.last_max_tokens = DEFAULT_MAX_TOKENS

    chat._finalize_generation_status()

    assert chat.last_finish_reason == "length"
    assert chat.generation_truncated() is True


class _FakeChat:
    def __init__(self, replies):
        self.replies = list(replies)
        self.last_finish_reason = None
        self.last_generation_tokens = 0
        self.last_max_tokens = DEFAULT_MAX_TOKENS
        self.tool_calls = 0

    def chat(self, conversation):
        reply = self.replies.pop(0)
        self.last_finish_reason = reply.get("finish_reason")
        self.last_generation_tokens = reply.get("generation_tokens", 0)
        return list(conversation) + [
            {"role": "assistant", "content": reply["content"]}
        ]

    def execute_tool_calls(self, conversation):
        last = conversation[-1]
        content = last.get("content") or ""
        if last.get("role") == "assistant" and "<function=linux>" in content:
            self.tool_calls += 1
            return list(conversation) + [{"role": "tool", "content": '{"exit_code": 0}'}]
        return conversation


def test_tool_loop_warns_when_truncated_turn_has_no_tool_call(capsys):
    chat = _FakeChat(
        [
            {
                "content": "The checkout is /Users/snoe/src/ml",
                "finish_reason": "length",
                "generation_tokens": 16384,
            }
        ]
    )

    _run_tool_loop(chat, [{"role": "user", "content": "follow the guide"}], 4, None)

    out = capsys.readouterr().out
    assert "WARNING: generation hit the token cap" in out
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
    assert "WARNING: generation hit the token cap" not in out
    assert "user" in out.splitlines()


def test_tool_loop_executes_complete_tool_call_even_if_truncated(capsys):
    chat = _FakeChat(
        [
            {
                "content": "<tool_call><function=linux><parameter=script_file_name>./share/tmp/x.sh</parameter></function></tool_call>",
                "finish_reason": "length",
                "generation_tokens": 16384,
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
    assert "WARNING: generation hit the token cap" in out
    assert chat.tool_calls == 1
    assert "truncated generation produced no complete tool call" not in out
    assert "user" in out.splitlines()
