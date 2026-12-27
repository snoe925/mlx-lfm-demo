from typing import List, Dict, Any, Optional

from .chat import Chat
from .model import DEFAULT_MODEL_NAME, resolve_model_name
from .tools import (
    tool_call,
    extract_xml_tool_calls,
    extract_minicpm_tool_calls,
)

TOOL_START_TOKEN = "<tool_call>"
TOOL_END_TOKEN = "</tool_call>"

# Appended to tool results so the next model turn continues the run loop
# instead of re-asking for confirmation or narrating without acting.
TOOL_RESULT_NUDGE = (
    "\n\n[Tool result above. Next: follow qemu-skill "
    "(host the next --guide/RUN command, or -c / --run-script), or answer — "
    "one tool call per turn, or give the final answer.]"
)


def _assistant_has_tool_call(content: str) -> bool:
    if not content:
        return False
    if extract_minicpm_tool_calls(content):
        return True
    if extract_xml_tool_calls(content):
        return True
    return (
        "<|tool_call_start|>" in content
        and "(" in content
        and ")" in content
    )


class LfmChat(Chat):
    def __init__(
        self,
        model_name: Optional[str] = None,
        backend: Optional[str] = None,
    ):
        resolved_model_name = resolve_model_name(model_name or DEFAULT_MODEL_NAME)
        super().__init__(model_name=resolved_model_name, backend=backend)
        self.tool_call_count = 0

    def chat(
        self, messages: List[Dict[str, Any]], canned_response: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        if canned_response is not None:
            reset = getattr(self, "_reset_generation_status", None)
            if callable(reset):
                reset()
                self.last_finish_reason = "stop"
            return [dict(m) for m in messages] + [
                {"role": "assistant", "content": canned_response}
            ]

        chat_messages = []
        if not messages or messages[0].get("role") != "system":
            chat_messages.append({"role": "system", "content": self.system_content})

        for m in messages:
            chat_messages.append(dict(m))

        prompt = self._format_prompt(chat_messages)
        assistant_response = self._stream_assistant_text(prompt)
        chat_messages.append({"role": "assistant", "content": assistant_response})
        return chat_messages

    def execute_tool_calls(
        self, messages: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        updated_messages = [dict(m) for m in messages]
        i = 0
        while i < len(updated_messages):
            msg = updated_messages[i]
            content = msg.get("content") or ""
            if (
                msg["role"] == "assistant"
                and not msg.get("tool_executed")
                and _assistant_has_tool_call(content)
            ):
                result = tool_call(content)
                msg["tool_executed"] = True
                self.tool_call_count = getattr(self, "tool_call_count", 0) + 1
                updated_messages.append(
                    {"role": "tool", "content": f"{result}{TOOL_RESULT_NUDGE}"}
                )
                return updated_messages
            i += 1
        return updated_messages

    def execute_all_tool_calls(
        self, messages: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        current_messages = list(messages)
        while True:
            new_messages = self.execute_tool_calls(current_messages)
            if len(new_messages) == len(current_messages):
                break
            current_messages = new_messages
        return current_messages

    def execute_tool_call(self, content: str) -> Dict[str, Any]:
        """
        Execute a raw assistant tool-call payload.

        Supports LFM3 XML, MiniCPM5 ``<function name=…>``, and legacy
        LFM2.5 pythonic forms (see ``tools.tool_call``).
        """
        return {"role": "tool", "content": tool_call(content)}
