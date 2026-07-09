# src/utils/es_indexer.py

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, List, Dict, Any
from elasticsearch.helpers import bulk
from src.engines.node_search_engine import ES_INDEX, _node_to_doc, INDEX_MAPPING

if TYPE_CHECKING:
    from src.engines.node_search_engine import NodeSearchEngine


async def reindex_all(
    search_engine: "NodeSearchEngine",
    node_types: List[Dict[str, Any]],
) -> None:
    """
    Re-index ALL nodes into Elasticsearch.

    CHANGED: Now does a full DELETE + RECREATE before indexing,
    so stale nodes (no longer in the API) are removed instead of
    lingering forever. Safe to call on every startup.
    """
    if not getattr(search_engine, "_es_available", False):
        print("⏭️  ES not available — skipping reindex")
        return

    print(f"🔄 Starting FULL ES reindex of {len(node_types)} nodes (delete + recreate)...")

    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _sync_full_reindex, search_engine, node_types)

    print("✅ ES reindex complete")


def _sync_full_reindex(
    search_engine: "NodeSearchEngine",
    node_types: List[Dict[str, Any]],
) -> None:
    """
    Synchronous full reindex — called inside executor.

    1. Delete the existing index completely (removes ALL stale docs)
    2. Recreate the index with correct mapping
    3. Bulk-insert only the current node_types
    """


    es = search_engine._es
    if es is None:
        return

    # ── 1. Delete existing index (removes stale nodes completely) ─────────
    try:
        if es.indices.exists(index=ES_INDEX):
            es.indices.delete(index=ES_INDEX)
            print(f"   🗑️  Deleted old index '{ES_INDEX}' (clearing stale nodes)")
    except Exception as e:
        print(f"   ⚠️  Could not delete old index: {e}")

    # ── 2. Recreate index with correct mapping ─────────────────────────────
    try:
        es.indices.create(index=ES_INDEX, body=INDEX_MAPPING)
        print(f"   📦 Recreated index '{ES_INDEX}' with fresh mapping")
    except Exception as e:
        print(f"   ❌ Could not recreate index: {e}")
        return

    # ── 3. Bulk insert only current nodes ───────────────────────────────────
    actions = [
        {
            "_index": ES_INDEX,
            "_id":    node.get("name", ""),
            "_source": _node_to_doc(node),
        }
        for node in node_types
        if node.get("name")
    ]

    try:
        success, errors = bulk(es, actions, raise_on_error=False)
        print(f"   📥 {success} nodes indexed | {len(errors) if errors else 0} errors")
        if errors:
            for err in errors[:3]:
                print(f"   ⚠️  Index error: {err}")
    except Exception as e:
        print(f"   ❌ Bulk index failed: {e}")