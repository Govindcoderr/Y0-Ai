
import logging
import os
import threading
from dotenv import load_dotenv

from .llama_config import initialize_llamaindex
from .qdrant_store import delete_file_points, get_vector_store

load_dotenv()

logger = logging.getLogger(__name__)

# Prevent concurrent uploads of the same file from racing each other.
_upload_locks: dict[str, threading.Lock] = {}
_upload_locks_lock = threading.Lock()


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("Invalid int for %s=%r; using %s", name, raw, default)
        return default


def _get_upload_lock(filename: str) -> threading.Lock:
    with _upload_locks_lock:
        if filename not in _upload_locks:
            _upload_locks[filename] = threading.Lock()
        return _upload_locks[filename]


def ingest_document(text: str, filename: str) -> dict:
    """
    Chunk, embed, and store a document in Qdrant.

    Safe ordering:
      1. Validate inputs.
      2. Initialize LlamaIndex (embed model + LLM).
      3. Confirm Qdrant is reachable by getting the vector store.
      4. ONLY THEN delete old chunks for this file.
      5. Embed and store new chunks.

    This ensures that if Qdrant is unreachable, the old chunks are not lost.
    """
    if not filename or not filename.strip():
        raise ValueError("Filename is required.")
    if not text or not text.strip():
        raise ValueError("Document text is empty.")

    try:
        from llama_index.core import Document, StorageContext, VectorStoreIndex
        from llama_index.core.node_parser import SentenceSplitter
    except ImportError as exc:
        raise RuntimeError(
            "llama-index-core is not installed. Run: pip install llama-index"
        ) from exc

    chunk_size = _env_int("Y0ASK_CHUNK_SIZE", 1024)
    chunk_overlap = _env_int("Y0ASK_CHUNK_OVERLAP", 150)

    # Step 1 — init models (raises clearly if .env is misconfigured)
    initialize_llamaindex()

    # Step 2 — confirm Qdrant is reachable BEFORE deleting anything
    vector_store = get_vector_store()

    # Step 3 — chunk the document
    metadata = {
        "file_name": filename,
        "source": filename,
        "type": "uploaded_document",
    }
    document = Document(text=text, metadata=metadata)
    splitter = SentenceSplitter(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    nodes = splitter.get_nodes_from_documents([document])

    if not nodes:
        raise ValueError(f"Document '{filename}' produced no chunks after splitting.")

    logger.info(
        "Ingesting '%s': %d chunks (size=%d, overlap=%d)",
        filename, len(nodes), chunk_size, chunk_overlap,
    )

    # Step 4 — now it is safe to delete old chunks and store new ones
    with _get_upload_lock(filename):
        delete_file_points(filename)
        storage_context = StorageContext.from_defaults(vector_store=vector_store)
        VectorStoreIndex(nodes, storage_context=storage_context)

    logger.info("Ingestion complete: %d chunks stored for '%s'", len(nodes), filename)
    return {"status": "success", "chunks": len(nodes)}
