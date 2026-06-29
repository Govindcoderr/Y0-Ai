
import json
import logging
import os
import threading
from typing import Any
from .schemas import _env,_env_bool,_env_float,_env_int

import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# Version marker — if you ever see "llama-index-core is not installed" again,
# check this constant via /health or a debug print to confirm whether THIS
# file is actually the one being imported, or a stale cached copy.
CONFIG_VERSION = "q0-text-input-groq-runtime-fallback-v4"

_lock = threading.Lock()
_embed_model = None
_llm = None
_llm_backend = None  # "q0" or "groq" - set once get_llm() succeeds


# ------------------------------------------------------------------------------
# Custom LLM wrapper for Q0 self-hosted streaming endpoint
# ------------------------------------------------------------------------------

class Q0StreamingLLM:
    """
    Minimal LLM wrapper for the Q0 self-hosted model.

    Endpoint: Q0_MODEL_URL (generate_stream - SSE format)
    Expected SSE line format (adjust _parse_token if yours differs):
        data: {"token": {"text": "..."}, "generated_text": null, ...}
    or plain JSON lines:
        {"token": {"text": "..."}}
    """

    def __init__(
        self,
        url: str,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        top_p: float = 0.9,
    ):
        self.url = url
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.top_p = top_p
        # Discovered by _q0_health_check(); defaults to TGI-style 'inputs' shape.
        self.payload_shape: dict | None = None

    def _build_payload(self, prompt: str) -> dict:
        """Build the request body using whichever shape the health check found
        worked, substituting the real prompt/limits in place of the ping values."""
        if self.payload_shape is None:
            return {
                "inputs": prompt,
                "parameters": {
                    "temperature": self.temperature,
                    "max_new_tokens": self.max_tokens,
                    "do_sample": True,
                },
            }

        keys = self.payload_shape.keys()
        if "text_input" in keys:
            return {
                "text_input": prompt,
                "parameters": {
                    "stream": True,
                    "return_num_input_tokens": True,
                    "return_num_output_tokens": True,
                },
                "sampling_parameters": json.dumps(
                    {
                        "max_tokens": self.max_tokens,
                        "temperature": self.temperature,
                        "top_p": self.top_p,
                    }
                ),
            }
        if "inputs" in keys:
            return {
                "inputs": prompt,
                "parameters": {
                    "temperature": self.temperature,
                    "max_new_tokens": self.max_tokens,
                    "do_sample": True,
                },
            }
        if "prompt" in keys:
            return {
                "prompt": prompt,
                "max_tokens": self.max_tokens,
                "temperature": self.temperature,
            }
        if "messages" in keys:
            return {
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": self.max_tokens,
                "temperature": self.temperature,
            }
        if "text" in keys:
            return {"text": prompt, "max_new_tokens": self.max_tokens}

        # Fallback
            return {
                "inputs": prompt,
                "parameters": {
                    "temperature": self.temperature,
                    "max_new_tokens": self.max_tokens,
                    "do_sample": True,
                },
            }

    @staticmethod
    def _parse_token(line: str) -> str:
        """Extract the text token from one SSE/JSON line. Returns '' on skip."""
        line = line.strip()
        if not line:
            return ""
        if line.startswith("data:"):
            line = line[5:].strip()
        if not line or line == "[DONE]":
            return ""
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return ""

        token = obj.get("token")
        if isinstance(token, dict):
            return token.get("text", "")
        if obj.get("generated_text"):
            return str(obj.get("generated_text", ""))
        for key in ("text_output", "text", "output", "response", "content"):
            value = obj.get(key)
            if isinstance(value, str):
                return value
        choices = obj.get("choices")
        if choices and isinstance(choices, list):
            choice = choices[0]
            delta = choice.get("delta", {})
            if isinstance(delta, dict) and delta.get("content"):
                return delta.get("content", "")
            message = choice.get("message", {})
            if isinstance(message, dict) and message.get("content"):
                return message.get("content", "")
            if choice.get("text"):
                return choice.get("text", "")
        return ""

    def _stream_text(self, prompt: str) -> str:
        """POST to the streaming endpoint and return the full generated text."""
        payload = self._build_payload(prompt)

        logger.debug("Q0 LLM request -> %s | shape=%s", self.url, list(payload.keys()))

        with requests.post(
            self.url,
            json=payload,
            stream=True,
            timeout=120,
            headers={"Accept": "text/event-stream"},
        ) as resp:
            resp.raise_for_status()
            parts: list[str] = []
            for raw_line in resp.iter_lines(decode_unicode=True):
                token_text = self._parse_token(raw_line)
                if token_text:
                    parts.append(token_text)
            return "".join(parts).strip()

    def complete(self, prompt: str, **kwargs: Any) -> "_TextResponse":
        try:
            text = self._stream_text(prompt)
            return _TextResponse(text=text)
        except Exception as exc:
            logger.warning("Q0 generation failed; falling back to Groq. Error: %s", exc)
            return _fallback_to_groq(prompt)

    def predict(self, prompt: Any, **kwargs: Any) -> str:
        prompt_str = str(prompt) if not isinstance(prompt, str) else prompt
        try:
            return self._stream_text(prompt_str)
        except Exception as exc:
            logger.warning("Q0 prediction failed; falling back to Groq. Error: %s", exc)
            return str(_fallback_to_groq(prompt_str))

    @property
    def metadata(self) -> dict:
        return {"model_name": "q0-gpt-oss-120b"}


class _TextResponse:
    """Minimal stand-in for LlamaIndex CompletionResponse."""
    def __init__(self, text: str):
        self.text = text

    def __str__(self) -> str:
        return self.text


# ------------------------------------------------------------------------------
# Embedding model singleton
# ------------------------------------------------------------------------------

try:
    from llama_index.core.embeddings import BaseEmbedding
except Exception:
    BaseEmbedding = object


class Q0Embedding(BaseEmbedding):
    """LlamaIndex-compatible embedding wrapper for the deployed Q0 embedding API."""

    def __init__(self, url: str, timeout: int = 60, max_chars: int = 1800):
        if not url:
            raise RuntimeError("Q0_EMBEDDING_URL is missing from .env.")
        super().__init__(model_name="q0-bge-large")
        object.__setattr__(self, "url", url)
        object.__setattr__(self, "timeout", timeout)
        object.__setattr__(self, "max_chars", max_chars)

    def _embed_one(self, text: str) -> list[float]:
        safe_text = text or ""
        if self.max_chars > 0 and len(safe_text) > self.max_chars:
            logger.warning(
                "Q0 embedding input too long (%d chars); truncating to %d.",
                len(safe_text), self.max_chars,
            )
            safe_text = safe_text[: self.max_chars].rsplit(" ", 1)[0].strip()

        resp = requests.post(
            self.url,
            json={"input": safe_text},
            timeout=self.timeout,
            headers={"Content-Type": "application/json"},
        )
        try:
            resp.raise_for_status()
        except requests.HTTPError as exc:
            detail = resp.text[:500]
            raise RuntimeError(
                "Q0 embedding request failed "
                f"(status={resp.status_code}, input_chars={len(safe_text)}): {detail}"
            ) from exc
        payload = resp.json()
        try:
            embedding = payload["data"][0]["embedding"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"Unexpected Q0 embedding response shape: {payload}") from exc

        if len(embedding) != 1024:
            raise RuntimeError(
                f"Q0 embedding dimension mismatch: expected 1024, got {len(embedding)}"
            )
        return embedding

    def _get_text_embedding(self, text: str) -> list[float]:
        return self._embed_one(text)

    def _get_query_embedding(self, query: str) -> list[float]:
        return self._embed_one(query)

    async def _aget_text_embedding(self, text: str) -> list[float]:
        return self._get_text_embedding(text)

    async def _aget_query_embedding(self, query: str) -> list[float]:
        return self._get_query_embedding(query)



def _build_q0_embed_model():
    url = _env("Q0_EMBEDDING_URL")
    timeout = _env_int("Q0_EMBEDDING_TIMEOUT", 60)
    max_chars = _env_int("Q0_EMBEDDING_MAX_CHARS", 1800)
    logger.info("Using Q0 embedding endpoint: %s", url)
    return Q0Embedding(url=url, timeout=timeout, max_chars=max_chars)


def get_embed_model():
    """Return the embedding model singleton. Thread-safe."""
    global _embed_model
    if _embed_model is not None:
        return _embed_model

    with _lock:
        if _embed_model is not None:
            return _embed_model

        provider = _env("EMBED_PROVIDER", "local").lower()
        fallback_local = _env_bool("EMBED_FALLBACK_LOCAL", False)

        if provider == "q0":
            try:
                _embed_model = _build_q0_embed_model()
            except Exception:
                if not fallback_local:
                    raise
                logger.exception("Q0 embedding unavailable; falling back to local embeddings.") 


        logger.info("Embedding model ready: %s", getattr(_embed_model, "model_name", provider))
        return _embed_model


# ------------------------------------------------------------------------------
# LLM singleton - Q0 first, Groq fallback
# ------------------------------------------------------------------------------

def _try_build_q0() -> "Q0StreamingLLM":
    """Build the Q0 LLM. Raises RuntimeError on misconfiguration only -
    does NOT make a network call, so this cannot fail due to the model
    being down. Actual reachability is checked by _q0_health_check()."""
    url = _env("Q0_MODEL_URL")
    if not url:
        raise RuntimeError("Q0_MODEL_URL is missing from .env.")
    temperature = _env_float("LLM_TEMPERATURE", 0.2)
    max_tokens = _env_int("Q0_MAX_TOKENS", 1024)
    top_p = _env_float("Q0_TOP_P", 0.9)
    return Q0StreamingLLM(
        url=url,
        temperature=temperature,
        max_tokens=max_tokens,
        top_p=top_p,
    )


def _q0_health_check(llm: "Q0StreamingLLM", timeout: float = 8.0) -> bool:
    """
    Quick reachability probe so we don't silently fall back to Groq only
    after a full 120s timeout on the first real question.

    Tries a few common request shapes since self-hosted endpoints vary
    (HF TGI-style 'inputs', OpenAI-style 'prompt', chat-style 'messages').
    The first shape that returns a non-error status is recorded on the
    llm instance for use by all subsequent real requests.
    """
    candidate_payloads = [
        {
            "text_input": "ping",
            "parameters": {
                "stream": True,
                "return_num_input_tokens": True,
                "return_num_output_tokens": True,
            },
            "sampling_parameters": json.dumps(
                {
                    "max_tokens": 1,
                    "temperature": 0.0,
                    "top_p": 1.0,
                }
            ),
        },
        {"inputs": "ping", "parameters": {"temperature": 0.0, "max_new_tokens": 1}},
        {"prompt": "ping", "max_tokens": 1, "temperature": 0.0},
        {"messages": [{"role": "user", "content": "ping"}], "max_tokens": 1, "temperature": 0.0},
        {"text": "ping", "max_new_tokens": 1},
    ]

    for payload in candidate_payloads:
        try:
            resp = requests.post(
                llm.url,
                json=payload,
                stream=True,
                timeout=timeout,
                headers={"Accept": "text/event-stream"},
            )
            if resp.status_code < 400:
                resp.close()
                llm.payload_shape = payload  # remember what worked
                logger.info("Q0 health check OK using payload shape: %s", list(payload.keys()))
                return True
            else:
                logger.debug(
                    "Q0 shape %s rejected: %s %s",
                    list(payload.keys()), resp.status_code, resp.text[:200],
                )
                resp.close()
        except Exception as exc:
            logger.debug("Q0 shape %s errored: %s", list(payload.keys()), exc)
            continue

    logger.warning("Q0 health check failed: no known payload shape was accepted.")
    return False


class GroqRestLLM:
    """
    Direct REST wrapper for Groq's OpenAI-compatible chat completions API.

    Bypasses llama-index-llms-groq entirely, which avoids its hard version
    coupling to llama-index-llms-openai-like / llama-index-llms-openai /
    llama-index-core (a chain that breaks on every llama-index upgrade).
    Same .complete()/.predict() interface as Q0StreamingLLM, so the rest
    of the app (retrieval_service.py) needs no changes.

    MAX_PROMPT_CHARS caps the outgoing prompt to avoid Groq's
    "413 Payload Too Large" when retrieval pulls in many/large chunks
    (e.g. Y0ASK_TOP_K * Y0ASK_CHUNK_SIZE can easily exceed the request
    size limit for some Groq models/plans).
    """

    API_URL = "https://api.groq.com/openai/v1/chat/completions"  # imp
    MAX_PROMPT_CHARS = 24000  # ~6k tokens; adjust if your Groq plan allows more

    def __init__(self, model: str, api_key: str, temperature: float = 0.2, max_tokens: int = 1024):
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.max_tokens = max_tokens

    def _call(self, prompt: str) -> str:
        if len(prompt) > self.MAX_PROMPT_CHARS:
            logger.warning(
                "Groq prompt too long (%d chars); truncating to %d.",
                len(prompt), self.MAX_PROMPT_CHARS,
            )
            prompt = prompt[: self.MAX_PROMPT_CHARS]

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        resp = requests.post(self.API_URL, headers=headers, json=payload, timeout=60)

        if resp.status_code == 413:
            raise RuntimeError(
                "Groq rejected the request as too large (413) even after truncation. "
                "Lower Y0ASK_TOP_K or Y0ASK_CHUNK_SIZE in .env, or reduce MAX_PROMPT_CHARS."
            )
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"].strip()

    def complete(self, prompt: str, **kwargs: Any) -> "_TextResponse":
        return _TextResponse(text=self._call(prompt))

    def predict(self, prompt: Any, **kwargs: Any) -> str:
        prompt_str = str(prompt) if not isinstance(prompt, str) else prompt
        return self._call(prompt_str)

    @property
    def metadata(self) -> dict:
        return {"model_name": self.model}


def _build_groq() -> "GroqRestLLM":
    """Build the Groq LLM via direct REST call (no llama-index-llms-groq dependency)."""
    api_key = _env("GROQ_API_KEY")
    model = _env("LLM_MODEL") or _env("LLM_MODEL_FAST")
    temperature = _env_float("LLM_TEMPERATURE", 0.2)

    if not api_key:
        raise RuntimeError("GROQ_API_KEY is missing from .env.")
    if not model:
        raise RuntimeError("LLM_MODEL is missing from .env.")

    logger.info("Building Groq REST LLM: %s (temperature=%.2f)", model, temperature)
    return GroqRestLLM(model=model, api_key=api_key, temperature=temperature)


def _fallback_to_groq(prompt: str) -> "_TextResponse":
    """Use Groq for this request and promote it to the active backend."""
    global _llm, _llm_backend
    groq = _build_groq()
    _llm = groq
    _llm_backend = "groq"
    return groq.complete(prompt)


def get_llm():
    """
    Return the LLM singleton.

    Priority order:
      1. Q0 self-hosted model (Q0_MODEL_URL) - tried first, always, regardless
         of USE_Q0_MODEL, since Q0 is the primary backend.
      2. Groq cloud - used only if Q0 is unreachable or misconfigured.

    Thread-safe. Raises RuntimeError only if BOTH backends fail.
    """
    global _llm, _llm_backend
    if _llm is not None:
        return _llm

    with _lock:
        if _llm is not None:
            return _llm

        q0_errors = None
        try:
            candidate = _try_build_q0()
            if _q0_health_check(candidate):
                _llm = candidate
                _llm_backend = "q0"
                logger.info("Using Q0 self-hosted LLM at %s", candidate.url)
                return _llm
            q0_errors = "Q0 health check failed (endpoint unreachable or erroring)."
        except Exception as exc:
            q0_errors = str(exc)

        logger.warning("Q0 model unavailable (%s). Falling back to Groq.", q0_errors)

        try:
            _llm = _build_groq()
            _llm_backend = "groq"
            logger.info("Using Groq LLM as fallback.")
            return _llm
        except Exception as exc:
            raise RuntimeError(
                f"Both LLM backends failed.\nQ0 error: {q0_errors}\nGroq error: {exc}"
            ) from exc


def get_active_backend():
    """Return which backend is currently in use: 'q0', 'groq', or None if not yet built."""
    return _llm_backend


def initialize_llamaindex() -> tuple[object, object]:
    """
    Configure LlamaIndex global Settings and return (embed_model, None).
    Safe to call multiple times - the embedding model is only loaded once.

    The integrated application uses llm_provider.get_llm_no_tools() for answer
    generation, so this function intentionally avoids building a second Q0/Groq
    LLM stack inside the ask package.
    """
    try:
        from llama_index.core import Settings
    except Exception as exc:
        raise RuntimeError(
            "Failed to import llama_index.core. This usually means a dependency "
            "conflict (run 'pip check') rather than a missing package. "
            f"Underlying error: {exc}"
        ) from exc

    embed_model = get_embed_model()

    Settings.embed_model = embed_model
    return embed_model, None


def reset_singletons() -> None:
    """Clear cached singletons. Useful in tests, after a config change, or to
    force a retry of Q0 after it was previously unreachable."""
    global _embed_model, _llm, _llm_backend
    with _lock:
        _embed_model = None
        _llm = None
        _llm_backend = None
    logger.info("LlamaIndex singletons reset.")
