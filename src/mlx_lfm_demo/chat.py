from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
import json

from .model import (
    DEFAULT_MODEL_NAME,
    DEFAULT_TEMPERATURE,
    DEFAULT_TOP_K,
    DEFAULT_REPETITION_PENALTY,
    DEFAULT_MAX_TOKENS,
)
from .tools import TOOLS

TOOL_START_TOKEN = "<tool_call>"
TOOL_END_TOKEN = "</tool_call>"


class BaseChat(ABC):
    @abstractmethod
    def chat(
        self, messages: List[Dict[str, Any]], canned_response: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Sends a list of messages to the chat and returns the updated list of messages.
        """
        pass


class Chat(BaseChat):
    def __init__(self, model_name: Optional[str] = None):
        # Import mlx-vlm lazily so unit tests that never construct Chat can run
        # on hosts without a working MLX/Metal install (e.g. Linux CI).
        from mlx_vlm import load

        self.model_name = model_name or DEFAULT_MODEL_NAME
        self.model = None
        self.processor = None
        self.tokenizer = None
        self.tools = TOOLS
        self.system_content = ""

        # Always load the resolved checkpoint. Callers that need an unloaded
        # instance (unit tests) should use ``Chat.__new__`` / ``LfmChat.__new__``.
        model, processor = load(self.model_name)
        self.model = model
        self.processor = processor
        self.tokenizer = getattr(processor, "tokenizer", processor)
        self.system_content = self._build_system_content()

    def _build_system_content(self) -> str:
        system_content = "List of tools: " + json.dumps(self.tools)
        try:
            with open("LFMAGENT.md", "r") as f:
                system_md_content = f.read().strip()
                system_content = f"{system_md_content}\n\n{system_content}"
        except FileNotFoundError:
            pass
        return system_content

    def _format_prompt(self, chat_messages: List[Dict[str, Any]]) -> str:
        """Apply the model chat template, preferring mlx-vlm's helper."""
        from mlx_vlm.prompt_utils import apply_chat_template

        tools_for_template = [
            {"type": "function", "function": tool} for tool in self.tools
        ]
        try:
            return apply_chat_template(
                self.processor,
                self.model.config,
                chat_messages,
                add_generation_prompt=True,
                tools=tools_for_template,
            )
        except TypeError:
            # Older processors may not accept tools=; fall back without it.
            return apply_chat_template(
                self.processor,
                self.model.config,
                chat_messages,
                add_generation_prompt=True,
            )

    def _stream_assistant_text(self, prompt: str) -> str:
        from mlx_vlm import stream_generate

        assistant_response = ""
        for response in stream_generate(
            self.model,
            self.processor,
            prompt,
            max_tokens=DEFAULT_MAX_TOKENS,
            temperature=DEFAULT_TEMPERATURE,
            top_k=DEFAULT_TOP_K,
            repetition_penalty=DEFAULT_REPETITION_PENALTY,
            enable_thinking=True,
        ):
            if not response.text:
                continue
            assistant_response += response.text
        return assistant_response

    def chat(
        self, messages: List[Dict[str, Any]], canned_response: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        if canned_response is not None:
            return messages + [{"role": "assistant", "content": canned_response}]

        if not messages or messages[0].get("role") != "system":
            chat_messages = [{"role": "system", "content": self.system_content}]
            chat_messages.extend(messages)
        else:
            chat_messages = list(messages)

        prompt = self._format_prompt(chat_messages)
        assistant_response = self._stream_assistant_text(prompt)
        if assistant_response:
            chat_messages.append({"role": "assistant", "content": assistant_response})
        return chat_messages
