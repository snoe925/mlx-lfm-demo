from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
import json

from .model import (
    DEFAULT_MODEL_NAME,
    DEFAULT_TEMPERATURE,
    DEFAULT_TOP_K,
    DEFAULT_REPETITION_PENALTY,
    DEFAULT_MAX_TOKENS,
    MINICPM_TEMPERATURE,
    MINICPM_TOP_P,
    MINICPM_MAX_TOKENS,
    BACKEND_MLX_VLM,
    BACKEND_MLX_LM,
    resolve_model_name,
    resolve_backend,
)
from .tools import TOOLS

TOOL_START_TOKEN = "<tool_call>"
TOOL_END_TOKEN = "</tool_call>"

# Appended when the active backend is MiniCPM so LFMAGENT.md's LFM3 examples
# do not win over the native <function name=…><param…> dialect.
MINICPM_FORMAT_OVERRIDE = """
## Active tool call format (MiniCPM5 — required)

This session uses MiniCPM5. Emit tool calls in MiniCPM XML only:

```
<function name="TOOL_NAME"><param name="PARAM_NAME">PARAM_VALUE</param></function>
```

- Multi-line values (or values containing `<` / `&`) MUST use CDATA:
  `<param name="content"><![CDATA[#!/bin/sh
date]]></param>`
- You may think inside `<think>...</think>` before the call; keep it short.
- Do **not** use LFM3 `<tool_call>` / `<function=…>` / `<parameter=…>` in this session.
- One function call per assistant turn for this demo harness.
""".strip()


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
    def __init__(
        self,
        model_name: Optional[str] = None,
        backend: Optional[str] = None,
    ):
        self.model_name = resolve_model_name(model_name or DEFAULT_MODEL_NAME)
        self.backend = resolve_backend(self.model_name, backend)
        self.model = None
        self.processor = None
        self.tokenizer = None
        self.tools = TOOLS
        self.system_content = ""
        self.last_finish_reason = None
        self.last_generation_tokens = 0
        self.last_max_tokens = (
            MINICPM_MAX_TOKENS if self.backend == BACKEND_MLX_LM else DEFAULT_MAX_TOKENS
        )

        # Always load the resolved checkpoint. Callers that need an unloaded
        # instance (unit tests) should use ``Chat.__new__`` / ``LfmChat.__new__``.
        if self.backend == BACKEND_MLX_LM:
            self._load_mlx_lm()
        else:
            self._load_mlx_vlm()
        self.system_content = self._build_system_content()

    def _load_mlx_vlm(self) -> None:
        # Import mlx-vlm lazily so unit tests that never construct Chat can run
        # on hosts without a working MLX/Metal install (e.g. Linux CI).
        from mlx_vlm import load

        model, processor = load(self.model_name)
        self.model = model
        self.processor = processor
        self.tokenizer = getattr(processor, "tokenizer", processor)

    def _load_mlx_lm(self) -> None:
        from mlx_lm import load

        model, tokenizer = load(self.model_name)
        self.model = model
        self.tokenizer = tokenizer
        self.processor = tokenizer

    def _build_system_content(self) -> str:
        system_content = "List of tools: " + json.dumps(self.tools)
        try:
            with open("LFMAGENT.md", "r") as f:
                system_md_content = f.read().strip()
                system_content = f"{system_md_content}\n\n{system_content}"
        except FileNotFoundError:
            pass
        if self.backend == BACKEND_MLX_LM:
            system_content = f"{system_content}\n\n{MINICPM_FORMAT_OVERRIDE}"
        return system_content

    def _tools_for_template(self) -> list[dict]:
        return [{"type": "function", "function": tool} for tool in self.tools]

    def _format_prompt(self, chat_messages: List[Dict[str, Any]]) -> str:
        """Apply the model chat template for the active backend."""
        if self.backend == BACKEND_MLX_LM:
            return self._format_prompt_mlx_lm(chat_messages)
        return self._format_prompt_mlx_vlm(chat_messages)

    def _format_prompt_mlx_vlm(self, chat_messages: List[Dict[str, Any]]) -> str:
        from mlx_vlm.prompt_utils import apply_chat_template

        tools_for_template = self._tools_for_template()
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

    def _format_prompt_mlx_lm(self, chat_messages: List[Dict[str, Any]]) -> str:
        tools_for_template = self._tools_for_template()
        apply = getattr(self.tokenizer, "apply_chat_template", None)
        if apply is None:
            raise RuntimeError(
                f"tokenizer for {self.model_name} has no apply_chat_template"
            )
        try:
            return apply(
                chat_messages,
                tools=tools_for_template,
                add_generation_prompt=True,
                tokenize=False,
            )
        except TypeError:
            try:
                return apply(
                    chat_messages,
                    add_generation_prompt=True,
                    tokenize=False,
                )
            except TypeError:
                return apply(chat_messages, add_generation_prompt=True)

    def max_tokens_for_backend(self) -> int:
        if getattr(self, "backend", None) == BACKEND_MLX_LM:
            return MINICPM_MAX_TOKENS
        return DEFAULT_MAX_TOKENS

    def generation_truncated(self) -> bool:
        return getattr(self, "last_finish_reason", None) == "length"

    def _reset_generation_status(self) -> None:
        self.last_finish_reason = None
        self.last_generation_tokens = 0
        self.last_max_tokens = self.max_tokens_for_backend()

    def _record_generation_chunk(self, response: Any) -> None:
        """Keep finish_reason even when the terminal chunk has empty text.

        mlx-lm and mlx-vlm both yield a last chunk whose ``text`` may be empty
        and whose ``finish_reason`` is ``"stop"`` or ``"length"``.
        """
        reason = getattr(response, "finish_reason", None)
        if reason:
            self.last_finish_reason = reason
        tokens = getattr(response, "generation_tokens", None)
        if tokens is not None:
            self.last_generation_tokens = int(tokens)

    def _finalize_generation_status(self) -> None:
        max_tokens = getattr(self, "last_max_tokens", None) or (
            self.max_tokens_for_backend()
        )
        tokens = getattr(self, "last_generation_tokens", 0) or 0
        if self.last_finish_reason is None and max_tokens and tokens >= max_tokens:
            self.last_finish_reason = "length"

    def _stream_assistant_text(self, prompt: str) -> str:
        self._reset_generation_status()
        if self.backend == BACKEND_MLX_LM:
            text = self._stream_assistant_text_mlx_lm(prompt)
        else:
            text = self._stream_assistant_text_mlx_vlm(prompt)
        self._finalize_generation_status()
        return text

    def _stream_assistant_text_mlx_vlm(self, prompt: str) -> str:
        from mlx_vlm import stream_generate

        assistant_response = ""
        for response in stream_generate(
            self.model,
            self.processor,
            prompt,
            max_tokens=self.last_max_tokens,
            temperature=DEFAULT_TEMPERATURE,
            top_k=DEFAULT_TOP_K,
            repetition_penalty=DEFAULT_REPETITION_PENALTY,
            enable_thinking=True,
        ):
            self._record_generation_chunk(response)
            if not response.text:
                continue
            assistant_response += response.text
        return assistant_response

    def _stream_assistant_text_mlx_lm(self, prompt: str) -> str:
        from mlx_lm import stream_generate

        kwargs: Dict[str, Any] = {"max_tokens": self.last_max_tokens}
        # mlx-lm >=0.22 prefers sampler=; older builds accept temp/top_p kwargs.
        try:
            from mlx_lm.sample_utils import make_sampler

            kwargs["sampler"] = make_sampler(
                temp=MINICPM_TEMPERATURE, top_p=MINICPM_TOP_P
            )
        except Exception:
            kwargs["temp"] = MINICPM_TEMPERATURE
            kwargs["top_p"] = MINICPM_TOP_P

        assistant_response = ""
        for response in stream_generate(
            self.model, self.tokenizer, prompt=prompt, **kwargs
        ):
            self._record_generation_chunk(response)
            text = getattr(response, "text", None)
            if not text:
                continue
            assistant_response += text
        return assistant_response

    def chat(
        self, messages: List[Dict[str, Any]], canned_response: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        if canned_response is not None:
            self._reset_generation_status()
            self.last_finish_reason = "stop"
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
