# config.py
from typing import Dict, Any
import os
import dotenv
dotenv.load_dotenv() 



# ── Models jo tool calling support karte hain ──────────────────
TOOL_CAPABLE_MODELS = {
    "llama-3.3-70b-versatile",
    "llama3-groq-70b-8192-tool-use-preview",
    "llama3-groq-8b-8192-tool-use-preview",
    "llama-3.1-8b-instant",
    "llama3-70b-8192",
    "llama3-8b-8192",
}

# ── Models jo SIRF single HumanMessage accept karte hain ───────
# (text classification / audio — chat ke liye invalid)
_INVALID_CHAT_MODELS = {
    "whisper-large-v3",
    "whisper-large-v3-turbo",
    "distil-whisper-large-v3-en",
    "openai/gpt-oss-120b",   # text classification model — chat completions ke liye nahi
}

DEFAULT_TOOL_MODEL  = "llama-3.3-70b-versatile"
DEFAULT_FAST_MODEL  = "llama-3.3-70b-versatile"


class Config:
    # Q0 Model Configuration 
    Q0_API_URL = os.getenv("Q0_MODEL_URL", "").strip()
    USE_Q0_MODEL = os.getenv("USE_Q0_MODEL", "false").strip().lower() in ("true", "1", "yes")   

    #Q0 Tools Configuration
    Q0_tools_URL = os.getenv("Q0_tools_URL", "").strip()
    Q0_dummy_KEY = os.getenv("Q0_API_KEY", "dummy").strip()
    Q0_TOOLS_MODEL = os.getenv("Q0_TOOLS_MODEL", "gpt-oss-120b").strip()
    Q0_MAX_TOKENS = int(os.getenv("Q0_MAX_TOKENS").strip())

    # LLM Configuration
    GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
    LLM_MODEL = os.getenv("LLM_MODEL", "").strip()
    LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.2"))
    LLM_MODEL_FAST = os.getenv("LLM_MODEL", "").strip()
    
    # Agent Configuration
    MAX_ITERATIONS = int(os.getenv("MAX_ITERATIONS"))
    MAX_BUILDER_ITERATIONS = 12
    MAX_MODIFIER_ITERATIONS = 12
    MAX_CONFIGURATOR_ITERATIONS = 10
    
    # Workflow Configuration
    DEFAULT_WORKFLOW_NAME = "New Workflow"
    NODE_HORIZONTAL_GAP = 280
    NODE_VERTICAL_GAP = 120
    INITIAL_NODE_X = 250
    INITIAL_NODE_Y = 300
    
    # Validation
    REQUIRE_TRIGGER_NODE = True
    REQUIRE_CONNECTED_NODES = True

    NODES_API_URL =os.getenv("NODES_API_URL")
    
    # ElasticSearch Configuration
    ES_INDEX = os.getenv("ES_NODE_INDEX")
    es_url  = os.getenv("ELASTICSEARCH_URL")
    es_user = os.getenv("ELASTICSEARCH_USER")
    es_pass = os.getenv("ELASTICSEARCH_PASSWORD")
    
    # 
    _ICON_BASE_URL =os.getenv("ICON_BASE_URL", "")

    #
    jsonl_file =os.getenv("NODES_JSONL_PATH")
    json_file = os.getenv("NODES_JSON_PATH")

    CORS_ORIGINS = [
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:8501/"
        ).split(",")
        if origin.strip()
    ]

    @classmethod
    def validate(cls):
        """Validate configuration"""
        if not cls.GROQ_API_KEY:
            raise ValueError("GROQ_API_KEY is required")