# backend/utils/error_classifier.py
"""
Classifies raw exceptions (from Groq, httpx, LangChain) into
user-friendly YZeroError subtypes.

Usage:
    from backend.utils.error_classifier import classify_llm_error

    try:
        response = await llm.ainvoke(...)
    except Exception as e:
        raise classify_llm_error(e, model_name="llama-3.3-70b-versatile")
"""

from __future__ import annotations
from src.error_handle.exceptions import (
    LLMUnavailableError,
    LLMRateLimitError,
    LLMAuthError,
    LLMTimeoutError,
    LLMToolCallError,
    YZeroError,
)


def classify_llm_error(exc: Exception, model_name: str = "") -> YZeroError:
    """
    Map any raw exception → a YZeroError with a user-friendly message.

    Handles:
    - groq.RateLimitError / groq.AuthenticationError / groq.APIConnectionError
    - httpx.TimeoutException / httpx.ConnectError
    - LangChain tool-call errors
    - Generic fallback
    """
    # If it's already classified, pass it through
    if isinstance(exc, YZeroError):
        return exc

    err_str = str(exc).lower()
    exc_type = type(exc).__name__

    # ── Rate limit ────────────────────────────────────────────────
    if any(kw in err_str for kw in ("rate_limit", "rate limit", "too many requests", "429")):
        return LLMRateLimitError(detail=str(exc))

    # ── Auth / API key ────────────────────────────────────────────
    if any(kw in err_str for kw in ("authentication", "invalid api key", "api key", "401", "unauthorized")):
        return LLMAuthError(detail=str(exc))

    # ── Timeout ───────────────────────────────────────────────────
    if any(kw in err_str for kw in ("timeout", "timed out", "read timeout", "connect timeout")):
        return LLMTimeoutError(detail=str(exc))

    # ── Connection / unavailable ──────────────────────────────────
    if any(kw in err_str for kw in (
        "connection", "connect error", "network", "503", "502",
        "service unavailable", "connection refused", "failed to connect",
    )):
        return LLMUnavailableError(detail=str(exc))

    # ── Tool calling not supported ────────────────────────────────
    if any(kw in err_str for kw in (
        "tool calling", "tool_use", "tool call", "not supported",
        "does not support", "function call",
    )):
        return LLMToolCallError(model_name=model_name, detail=str(exc))
    

# ADD these two new blocks:
    # ── OpenAI/Groq APIConnectionError ───────────────────────────
    if "apiconnectionerror" in exc_type.lower() or "connecterror" in exc_type.lower():
        return LLMUnavailableError(
            detail=f"API connection failed: {exc} — check internet/DNS or API endpoint"
        )

    # ── DNS / socket-level failure ────────────────────────────────
    if any(kw in err_str for kw in (
        "name or service not known", "errno -2", "nodename nor servname",
        "temporary failure in name resolution", "socket", "connect tcp",
    )):
        return LLMUnavailableError(
            detail=f"DNS/network failure: {exc}"
        )

    # ── Groq-specific error class names ──────────────────────────
    if "ratelimit" in exc_type.lower():
        return LLMRateLimitError(detail=str(exc))
    if "authentication" in exc_type.lower():
        return LLMAuthError(detail=str(exc))
    if "timeout" in exc_type.lower():
        return LLMTimeoutError(detail=str(exc))
    if "connection" in exc_type.lower() or "api" in exc_type.lower():
        return LLMUnavailableError(detail=str(exc))

    # ── Generic fallback ─────────────────────────────────────────
    return LLMUnavailableError(
        detail=f"{exc_type}: {exc}"
    )


def error_user_message(exc: Exception) -> str:
    if isinstance(exc, YZeroError):
        return exc.user_message
    return (
        f"❌ An unexpected error occurred: {type(exc).__name__}: {exc}\n\n"
        "Please try again or rephrase your request."
    )


def make_error_payload(session_id: str, message: str, token_usage: dict = None) -> dict:
    return {
        "step": "__final__",
        "data": {
            "id": 1,
            "name": "Error",
            "nodes": [],
            "edges": [],
            "viewport": {"x": 0, "y": 0, "zoom": 1},
            "publish": 0,
            "response": message,
            "session_id": session_id,
            "token_usage": token_usage or {},
            "usage_final": True,
        },
    }