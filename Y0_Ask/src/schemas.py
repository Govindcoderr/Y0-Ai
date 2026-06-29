
from pydantic import BaseModel, Field
import logging
import os 
logger = logging.getLogger(__name__)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=2)


class DeleteDocumentRequest(BaseModel):
    file_name: str = Field(..., min_length=1)


class SourceInfo(BaseModel):
    file_name: str | None = None
    source: str | None = None
    score: float | None = None


class AskResponse(BaseModel):
    status: str
    answer: str
    sources: list[SourceInfo] = Field(default_factory=list)


class UploadResponse(BaseModel):
    status: str
    file: str
    chunks: int



def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        logger.warning("Invalid float for %s=%r; using %s", name, raw, default)
        return default


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("Invalid int for %s=%r; using %s", name, raw, default)
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}

