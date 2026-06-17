# exceptions.py
"""
Structured exceptions for Y-Zero pipeline.
Each exception has a user_message (shown in UI) and a technical detail (for logs).
"""


class YZeroError(Exception):
    """Base exception — always has a user-facing message."""

    def __init__(self, user_message: str, detail: str = "", status_code: int = 500):
        self.user_message = user_message
        self.detail = detail or user_message
        self.status_code = status_code
        super().__init__(detail or user_message)


# ── LLM / API errors ──────────────────────────────────────────────────────────

class LLMUnavailableError(YZeroError):
    """Groq / LLM API is unreachable or returned an error."""

    def __init__(self, detail: str = ""):
        super().__init__(
            user_message=(
                "⚠️ The AI service is temporarily unavailable. "
                "Please check your GROQ_API_KEY and try again in a moment."
            ),
            detail=detail or "LLM API unreachable",
            status_code=503,
        )


class LLMRateLimitError(YZeroError):
    """Hit Groq rate limit."""

    def __init__(self, detail: str = ""):
        super().__init__(
            user_message=(
                "⏳ The AI service is busy right now (rate limit reached). "
                "Please wait 30–60 seconds and try again."
            ),
            detail=detail or "LLM rate limit exceeded",
            status_code=429,
        )


class LLMAuthError(YZeroError):
    """Invalid or missing API key."""

    def __init__(self, detail: str = ""):
        super().__init__(
            user_message=(
                "🔑 Invalid API key. "
                "Please check your GROQ_API_KEY in the .env file and restart the server."
            ),
            detail=detail or "LLM auth failed (invalid API key)",
            status_code=401,
        )


class LLMTimeoutError(YZeroError):
    """LLM took too long to respond."""

    def __init__(self, detail: str = ""):
        super().__init__(
            user_message=(
                "⌛ The AI took too long to respond. "
                "Try a simpler workflow description or try again."
            ),
            detail=detail or "LLM request timed out",
            status_code=504,
        )


class LLMToolCallError(YZeroError):
    """Model doesn't support tool calling."""

    def __init__(self, model_name: str = "", detail: str = ""):
        super().__init__(
            user_message=(
                f"🔧 The selected AI model ({model_name or 'current model'}) "
                "does not support tool calling. "
                "Set LLM_MODEL=llama-3.3-70b-versatile in your .env file."
            ),
            detail=detail or f"Model '{model_name}' does not support tool calling",
            status_code=422,
        )


# ── Pipeline / workflow errors ────────────────────────────────────────────────

class BuilderFailedError(YZeroError):
    """Builder agent failed to build a valid workflow."""

    def __init__(self, reason: str = ""):
        super().__init__(
            user_message=(
                f"❌ Could not build the workflow. "
                f"{reason or 'The AI could not generate a valid workflow from your description.'} "
                "Try rephrasing or adding more details."
            ),
            detail=reason or "Builder agent failed",
            status_code=422,
        )


class NoNodesError(YZeroError):
    """Builder ran but produced zero nodes."""

    def __init__(self):
        super().__init__(
            user_message=(
                "😕 The AI built a workflow with no nodes. "
                "Please describe your automation in more detail — "
                "for example: 'Every day at 9am, fetch weather data and send a Telegram message.'"
            ),
            detail="Builder produced 0 nodes",
            status_code=422,
        )


class ElasticsearchUnavailableError(YZeroError):
    """Elasticsearch not reachable on startup."""

    def __init__(self, detail: str = ""):
        super().__init__(
            user_message=(
                "🔍 The node database (Elasticsearch) is not reachable. "
                "Start it with: docker compose up -d"
            ),
            detail=detail or "Elasticsearch ping failed",
            status_code=503,
        )


class OrchestratorNotReadyError(YZeroError):
    """Orchestrator failed to initialize."""

    def __init__(self, detail: str = ""):
        super().__init__(
            user_message=(
                "🚫 The workflow builder is not ready. "
                "Check server logs for startup errors."
            ),
            detail=detail or "Orchestrator not initialized",
            status_code=503,
        )