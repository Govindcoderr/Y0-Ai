# llm_provider.py

from __future__ import annotations
from typing import Any, Dict, Iterator, List, Optional
from langchain_core.language_models import BaseChatModel
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI
from src.utils.config import Config
from src.llm_Router.Custom_llm import Q0CustomLLM
import os



# ══════════════════════════════════════════════════════════════════════════════
# Shared helpers
# ══════════════════════════════════════════════════════════════════════════════




# def _safe_model(requested: str, valid_set: set, fallback: str, label: str) -> str:
#     """
#     Validate requested model name.
#     Falls back to `fallback` when:
#       - empty string
#       - in _INVALID_CHAT_MODELS
#       - not in valid_set (only checked when valid_set is non-empty)
#     """
#     if not requested or requested in _INVALID_CHAT_MODELS:
#         if requested:
#             print(f"⚠️  {label}='{requested}' is not a valid chat model. Using '{fallback}'.")
#         return fallback

#     if valid_set and requested not in valid_set:
#         print(f"⚠️  {label}='{requested}' not in tool-capable list. Using '{fallback}'.")
#         return fallback

#     return requested


# ══════════════════════════════════════════════════════════════════════════════
# Public factory functions
# ══════════════════════════════════════════════════════════════════════════════

# def get_llm(temperature: float = None) -> ChatGroq:
#     """
#     Tool-calling capable LLM — used by Builder and Configurator agents.

#     Always returns a ChatGroq instance because tool calling requires
#     OpenAI-compatible function-call support that the Q0 endpoint does not provide.
#     """
#     api_key = _get_api_key()
#     temp = temperature if temperature is not None else float(Config.LLM_TEMPERATURE)

#     requested = Config.LLM_MODEL or DEFAULT_TOOL_MODEL
#     model = _safe_model(requested, TOOL_CAPABLE_MODELS, DEFAULT_TOOL_MODEL, "LLM_MODEL")

#     print(f"🤖 Tool LLM: {model}")
#     return ChatGroq(
#         model=model,
#         groq_api_key=api_key,
#         temperature=temp,
#         max_retries=2,
#     )

def get_llm(temperature: float = None) -> BaseChatModel:
    """
    Tool-calling capable LLM used by Builder and Configurator agents.
    Q0_tools_URL is used exactly as provided.
    """
    temp = temperature if temperature is not None else float(Config.LLM_TEMPERATURE)
    q0_tools_url = Config.Q0_tools_URL
    Q0_dummy_KEY = Config.Q0_dummy_KEY
    Mx_tokens = int(Config.Q0_MAX_TOKENS)

    model = Config.Q0_TOOLS_MODEL
    print(f"Tool LLM: Q0 native tools ({model})")
    return ChatOpenAI(
        model=model,
        base_url=q0_tools_url,
        api_key=Q0_dummy_KEY,
        temperature=temp,
        max_tokens=Mx_tokens,
    )

def _get_api_key() -> str:
    api_key = Config.GROQ_API_KEY
    if not api_key:
        raise ValueError("GROQ_API_KEY not set in .env")
    return api_key

def get_llm_no_tools(temperature: float = None) -> BaseChatModel:
    """
    Plain chat LLM — used by Greeter, Discovery, Supervisor.
    """

    import os

    temp = (
        temperature
        if temperature is not None
        else float(Config.LLM_TEMPERATURE)
    )

    use_q0 = Config.USE_Q0_MODEL
    q0_url = Config.Q0_API_URL

    # ── Try Q0 ─────────────────────────────
    if use_q0:
        try:
            print(f"🤖 Fast LLM: Q0CustomLLM use ")

            return Q0CustomLLM(
                api_url=q0_url,
                temperature=temp,
                max_tokens=int(
                    os.getenv("Q0_MAX_TOKENS", "1024")
                ),
            )

        except Exception as e:
            print(
                f"⚠️ Q0 init failed: {e}"
            )
            print(
                "↪ Falling back to ChatGroq"
            )

    # ── Always fallback to Groq ─────────────────
    api_key = _get_api_key()

    model = Config.LLM_MODEL_FAST

    print(f"🤖 Fast LLM: Groq ({model})")

    return ChatGroq(
        model=model,
        groq_api_key=api_key,
        temperature=temp,
        max_retries=2,
    )

