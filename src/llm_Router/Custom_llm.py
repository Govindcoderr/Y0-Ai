

from __future__ import annotations

import json
from typing import Any, Dict, Iterator, List, Optional, Tuple

import requests
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult


from src.utils.config import Config


# ── Q0 custom model endpoint ───────────────────────────────────────────────────
_Q0_API_URL = Config.Q0_API_URL  # e.g. "http://localhost:8000/v1/generate_stream"

# Prompt template expected by the Q0 model
_Q0_PROMPT_TEMPLATE = (
    "<|start|>system<|message|>{system_prompt}<|end|>"
    "<|start|>user<|message|>{user_message}<|end|>"
    "<|start|>assistant"
)

# Q0CustomLLM  —  drop-in BaseChatModel wrapping the Q0 HTTP endpoint


class Q0CustomLLM(BaseChatModel):
    """
    LangChain-compatible chat model that calls the Q0 generate_stream endpoint.

    Compatible with all LangChain / LangGraph agents that accept BaseChatModel.
    Now supports tool calling via Q0ToolCallingLLM wrapper.

    Usage:
        llm = Q0CustomLLM(max_tokens=512, temperature=0.2)
        response = await llm.ainvoke([HumanMessage(content="Hello")])
    """

    model_name: str = "gpt-oss-120b"
    api_url: str = _Q0_API_URL
    max_tokens: int = 1024
    temperature: float = 0.2
    top_p: float = 1.0
    timeout: int = 60

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # print(f"   [Q0CustomLLM] ✅ Initialized: {self.model_name} @ {self.api_url[:50]}...")

    # ── Required by BaseChatModel ─────────────────────────────────

    @property
    def _llm_type(self) -> str:
        return "q0_custom"

    # ── Message → prompt conversion ───────────────────────────────

    @staticmethod
    def _messages_to_prompt(messages: List[BaseMessage]) -> str:
        """
        Collapse a LangChain message list into the Q0 prompt format.

        Strategy:
          - Collect SystemMessages into a single system block.
          - Join remaining Human / AI messages as a single user turn
            (Q0 model expects one user message; multi-turn is approximated
            by concatenating earlier turns into the user block).
        """
        system_parts: List[str] = []
        conversation_parts: List[str] = []

        for msg in messages:
            if isinstance(msg, SystemMessage):
                system_parts.append(msg.content)
            elif isinstance(msg, HumanMessage):
                conversation_parts.append(f"User: {msg.content}")
            elif isinstance(msg, AIMessage):
                conversation_parts.append(f"Assistant: {msg.content}")
            else:
                # Fallback for ToolMessage, FunctionMessage, etc.
                role = getattr(msg, "type", "user")
                conversation_parts.append(f"{role.capitalize()}: {msg.content}")

        system_prompt = "\n\n".join(system_parts) if system_parts else "You are a helpful assistant."
        user_message = "\n\n".join(conversation_parts) if conversation_parts else ""

        return _Q0_PROMPT_TEMPLATE.format(
            system_prompt=system_prompt,
            user_message=user_message,
        )

    # ── Build request payload ─────────────────────────────────────

    def _build_payload(self, prompt: str) -> Dict[str, Any]:
        return {
            "text_input": prompt,
            "parameters": {
                "stream": True,                   # endpoint always streams regardless
                "return_num_input_tokens": True,
                "return_num_output_tokens": True,
            },
            "sampling_parameters": json.dumps({
                "max_tokens": self.max_tokens,
                "temperature": self.temperature,
                "top_p": self.top_p,
            }),
        }

    # ── Extract text from a single parsed chunk ───────────────────

    @staticmethod
    def _text_from_chunk(chunk: Dict[str, Any]) -> str:
        """
        Pull the generated text out of one streamed JSON chunk.

        Q0 / Triton generate_stream chunks look like one of:
          { "text_output": "word" }
          { "outputs": [{"text": "word"}] }
          { "choices": [{"text": "word"}] }
          { "choices": [{"delta": {"content": "word"}}] }   ← SSE / OpenAI style
        """
        if "text_output" in chunk:
            return chunk["text_output"]

        outputs = chunk.get("outputs", [])
        if outputs and isinstance(outputs, list):
            return outputs[0].get("text", "")

        choices = chunk.get("choices", [])
        if choices and isinstance(choices, list):
            first = choices[0]
            # delta style (SSE)
            delta = first.get("delta", {})
            if delta:
                return delta.get("content", "")
            return first.get("text") or first.get("message", {}).get("content", "") or ""

        return ""

    @staticmethod
    def _usage_from_chunk(chunk: Dict[str, Any]) -> Dict[str, int]:
        """Normalize provider token usage from Q0/Triton/OpenAI-style chunks."""

        candidates = [
            chunk,
            chunk.get("usage") or {},
            chunk.get("token_usage") or {},
            ]

        outputs = chunk.get("outputs")
        if isinstance(outputs, list) and outputs:
            first = outputs[0] or {}
            candidates.extend([
            first,
            first.get("usage") or {},
            first.get("token_usage") or {},
        ])

        input_tokens = 0
        output_tokens = 0
        total_tokens = 0

        for meta in candidates:
            if not isinstance(meta, dict):
                continue

            input_tokens = input_tokens or int(
                meta.get("input_tokens")
                or meta.get("prompt_tokens")
                or meta.get("num_input_tokens")
                or meta.get("num_prompt_tokens")
                or 0
            )

            output_tokens = output_tokens or int(
                meta.get("output_tokens")
                or meta.get("completion_tokens")
                or meta.get("num_output_tokens")
                or meta.get("num_completion_tokens")
                or 0
            )

            total_tokens = total_tokens or int(
                meta.get("total_tokens")
                or meta.get("num_tokens")
                or 0
            )

        if total_tokens == 0:
            total_tokens = input_tokens + output_tokens

        if not any((input_tokens, output_tokens, total_tokens)):
            return {}

        return {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": total_tokens,
        }

    # ── Read and concatenate the streaming response ───────────────

    def _read_stream(self, resp: requests.Response) -> Tuple[str, Dict[str, int]]:
        """
        The generate_stream endpoint returns newline-delimited JSON (NDJSON).
        Each line is one chunk; we concatenate all text fragments.

        Also handles:
          - Lines prefixed with "data: " (SSE format)
          - "[DONE]" sentinel
          - Blank / non-JSON lines (skipped silently)
        """
        collected: List[str] = []
        usage_metadata: Dict[str, int] = {}

        for raw_line in resp.iter_lines(decode_unicode=True):
            if not raw_line:
                continue

            line = raw_line.strip()

            # SSE prefix
            if line.startswith("data:"):
                line = line[len("data:"):].strip()

            # Stream-done sentinel
            if line == "[DONE]":
                break

            try:
                chunk = json.loads(line)
            except json.JSONDecodeError:
                # Non-JSON line (e.g. keep-alive comment) — skip
                print(f"   Q0 stream: skipping non-JSON line: {line[:80]}")
                continue

            # Surface model-side errors early
            if chunk.get("error"):
                raise RuntimeError(f"Q0 model error: {chunk['error']}")

            fragment = self._text_from_chunk(chunk)
            if fragment:
                collected.append(fragment)

            chunk_usage = self._usage_from_chunk(chunk)
            if chunk_usage:
                usage_metadata = chunk_usage

        return "".join(collected), usage_metadata

    # ── Sync _generate (required by BaseChatModel) ────────────────

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> ChatResult:
        prompt = self._messages_to_prompt(messages)
        payload = self._build_payload(prompt)

        try:
            resp = requests.post(
                self.api_url,
                json=payload,
                timeout=self.timeout,
                headers={"Content-Type": "application/json"},
                stream=True,          # keep the socket open for streaming
            )
            resp.raise_for_status()
            text, usage_metadata = self._read_stream(resp)
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Q0CustomLLM request failed: {e}") from e

        if not text:
            print("⚠️  Q0CustomLLM: empty response received — check endpoint / payload")
            text = ""

        message_kwargs = {"content": text}
        if usage_metadata:
            message_kwargs["usage_metadata"] = usage_metadata
        message = AIMessage(**message_kwargs)
        return ChatResult(generations=[ChatGeneration(message=message)])

    # ── Async _agenerate (optional but strongly recommended) ──────

    async def _agenerate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> ChatResult:
        """
        Async version — runs the sync HTTP call in a thread executor
        so it doesn't block the event loop.
        """
        import asyncio

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._generate, messages, stop)

    # ── Identification ────────────────────────────────────────────

    @property
    def _identifying_params(self) -> Dict[str, Any]:
        return {
            "model_name": self.model_name,
            "api_url": self.api_url,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }

