from __future__ import annotations

import logging
import os
import threading
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

DEFAULT_COLLECTION_NAME = "y0_ask_documents"
DEFAULT_VECTOR_SIZE = 1024  # bge-large-en-v1.5 output dimension
QDRANT_TIMEOUT = 10  # seconds — prevents hanging worker threads

_lock = threading.Lock()
_client = None


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def get_collection_name() -> str:
    return _env("QDRANT_COLLECTION_NAME", DEFAULT_COLLECTION_NAME)


def get_qdrant_client():
    """
    Return a cached Qdrant client.
    Thread-safe singleton. Raises RuntimeError if QDRANT_URL is missing.
    Includes a hard timeout so a slow/down Qdrant Cloud never hangs a worker.
    """
    global _client
    if _client is not None:
        return _client

    with _lock:
        if _client is not None:
            return _client

        try:
            from qdrant_client import QdrantClient
        except ImportError as exc:
            raise RuntimeError(
                "qdrant-client is not installed. Run: pip install qdrant-client"
            ) from exc
        
        url = _env("QDRANT_URL")
        api_key = _env("QDRANT_API_KEY")

        if not url:
            raise RuntimeError(
                "QDRANT_URL is missing from .env. "
                "Set it to your Qdrant Cloud cluster URL."
            )

        logger.info("Connecting to Qdrant: %s", url)
        _client = QdrantClient(
            url=url,
            api_key=api_key or None,
            timeout=QDRANT_TIMEOUT,
        )
        logger.info("Qdrant client ready.")
        return _client


def reset_client() -> None:
    """Force the next call to get_qdrant_client() to open a fresh connection."""
    global _client
    with _lock:
        _client = None
    logger.info("Qdrant client reset.")


def _ensure_payload_indexes() -> None:
    """Create keyword indexes needed for document-scoped filtering."""
    try:
        from qdrant_client.http.exceptions import UnexpectedResponse
        from qdrant_client.http.models import PayloadSchemaType
    except ImportError as exc:
        raise RuntimeError("qdrant-client is required.") from exc

    client = get_qdrant_client()
    collection_name = get_collection_name()

    for field_name in ("file_name", "source", "type"):
        try:
            client.create_payload_index(
                collection_name=collection_name,
                field_name=field_name,
                field_schema=PayloadSchemaType.KEYWORD,
                wait=True,
            )
            logger.debug("Payload index ensured: %s", field_name)
        except UnexpectedResponse as exc:
            if "already exists" in str(exc).lower():
                continue
            raise


def create_collection_if_not_exists() -> None:
    """Create the Qdrant collection and payload indexes when missing."""
    try:
        from qdrant_client.http.models import Distance, VectorParams
    except ImportError as exc:
        raise RuntimeError("qdrant-client is required.") from exc

    client = get_qdrant_client()
    collection_name = get_collection_name()

    existing = {c.name for c in client.get_collections().collections}
    if collection_name in existing:
        _ensure_payload_indexes()
        return

    client.create_collection(
        collection_name=collection_name,
        vectors_config=VectorParams(
            size=DEFAULT_VECTOR_SIZE,
            distance=Distance.COSINE,
        ),
    )
    logger.info("Created Qdrant collection: %s", collection_name)
    _ensure_payload_indexes()


def get_vector_store():
    """Return the LlamaIndex Qdrant vector store (collection is auto-created)."""
    try:
        from llama_index.vector_stores.qdrant import QdrantVectorStore
    except ImportError as exc:
        raise RuntimeError(
            "llama-index-vector-stores-qdrant is not installed. "
            "Run: pip install llama-index-vector-stores-qdrant"
        ) from exc

    create_collection_if_not_exists()
    return QdrantVectorStore(
        client=get_qdrant_client(),
        collection_name=get_collection_name(),
    )


def delete_file_points(filename: str) -> None:
    """
    Delete all stored chunks for a given filename.
    Called AFTER the vector store is confirmed healthy (see upload_service.py).
    """
    if not filename:
        return

    try:
        from qdrant_client.http.models import FieldCondition, Filter, MatchValue
    except ImportError as exc:
        raise RuntimeError("qdrant-client is required.") from exc

    client = get_qdrant_client()
    client.delete(
        collection_name=get_collection_name(),
        points_selector=Filter(
            must=[
                FieldCondition(
                    key="file_name",
                    match=MatchValue(value=filename),
                )
            ]
        ),
        wait=True,
    )
    logger.info("Deleted existing chunks for: %s", filename)


def clear_collection() -> None:
    """Drop and recreate the entire collection. Use with caution."""
    client = get_qdrant_client()
    collection_name = get_collection_name()
    existing = {c.name for c in client.get_collections().collections}

    if collection_name in existing:
        client.delete_collection(collection_name=collection_name)
        logger.info("Dropped Qdrant collection: %s", collection_name)

    create_collection_if_not_exists()


def list_indexed_files() -> list[str]:
    """
    Return a deduplicated list of all filenames currently stored in Qdrant.
    Useful for the /files endpoint and for validating ask requests.
    """
    client = get_qdrant_client()
    collection_name = get_collection_name()

    filenames: set[str] = set()
    offset = None

    while True:
        results, next_offset = client.scroll(
            collection_name=collection_name,
            limit=250,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        for point in results:
            fn = (point.payload or {}).get("file_name")
            if fn:
                filenames.add(fn)
        if next_offset is None:
            break
        offset = next_offset

    return sorted(filenames)