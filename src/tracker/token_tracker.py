# src/utils/token_tracker.py
from dataclasses import dataclass
from threading import RLock
from typing import Dict, Any


@dataclass
class TokenUsage:
    prompt_tokens:     int = 0
    completion_tokens: int = 0
    total_tokens:      int = 0

    def add(self, other: "TokenUsage") -> None:
        self.prompt_tokens     += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.total_tokens      += other.total_tokens

    def to_dict(self) -> Dict[str, int]:
        return {
            "prompt_tokens":     self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens":      self.total_tokens,
        }


class TokenTracker:
    """Accumulates token counts across all LLM calls in one request."""

    def __init__(self):
        self._by_phase: Dict[str, TokenUsage] = {}
        self._lock = RLock()

    @staticmethod
    def _extract_usage(response) -> TokenUsage:
        meta = getattr(response, "usage_metadata", None)

        if not meta:
            response_meta = getattr(response, "response_metadata", None) or {}
            meta = response_meta.get("token_usage") or response_meta.get("usage") or {}

        prompt_tokens = int(
            meta.get("input_tokens")
            or meta.get("prompt_tokens")
            or meta.get("num_input_tokens")
            or meta.get("num_prompt_tokens")
            or 0
        )
        completion_tokens = int(
            meta.get("output_tokens")
            or meta.get("completion_tokens")
            or meta.get("num_output_tokens")
            or meta.get("num_completion_tokens")
            or 0
        )
        total_tokens = int(
            meta.get("total_tokens")
            or meta.get("num_tokens")
            or 0
        )
        
        if total_tokens == 0:
            total_tokens = prompt_tokens + completion_tokens

        return TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )

    def record(self, phase: str, response) -> None:
        """
        Call this after every llm.ainvoke() / llm.invoke().
        Groq responses expose usage_metadata on the AIMessage object.
        """
        usage = self._extract_usage(response)
        if not any(
            (
                usage.prompt_tokens,
                usage.completion_tokens,
                usage.total_tokens,
            )
        ):
            return

        with self._lock:
            if phase not in self._by_phase:
                self._by_phase[phase] = TokenUsage()
            self._by_phase[phase].add(usage)

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            by_phase = {phase: usage.to_dict() for phase, usage in self._by_phase.items()}

        total = TokenUsage()
        for usage in by_phase.values():
            total.add(TokenUsage(**usage))

        return {"total": total.to_dict(), "by_phase": by_phase}

    @property
    def total_tokens(self) -> int:
        return self.summary()["total"]["total_tokens"]
