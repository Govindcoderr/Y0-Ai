
# backend/engines/node_search_engine.py
"""
NodeSearchEngine — FULLY Elasticsearch-dependent (no in-memory fallback).

Public methods:
  search_by_name(query, limit)       → List[NodeSearchResult]
  search_by_node_type(type, limit)   → List[NodeSearchResult]
  resolve_node_type(requested)       → Tuple[str, str]
  get_node_details(name, version)    → Optional[NodeDetails]
  get_node_raw(name)                 → Dict (full raw node data from ES)
  get_all_node_names()               → List[Dict]   (cached)
  format_result(result)              → str
  add_or_update_node(node)           → None
  delete_node(node_name)             → None

ES is now the single source of truth. If ES is unreachable at startup,
this raises ElasticsearchUnavailableError — the app will NOT start in a
degraded in-memory mode.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional, Tuple

from elasticsearch import Elasticsearch, NotFoundError, ConnectionError as ESConnectionError
from ..types.workflow import get_properties_for_role, _infer_output_type

from ..types.nodes import NodeSearchResult, NodeDetails
from ..utils.es_utils.node_normalizer import normalize_nodes, normalize_node
from ..types.workflow import register_node_types
from ..utils.config import Config
from src.error_handle.exceptions import ElasticsearchUnavailableError

# ── Index name (override via env) ─────────────────────────────────────────────
ES_INDEX = Config.ES_INDEX

# ── Index mapping ─────────────────────────────────────────────────────────────
INDEX_MAPPING = {
    "settings": {
        "analysis": {
            "analyzer": {
                "node_analyzer": {
                    "type": "custom",
                    "tokenizer": "standard",
                    "filter": ["lowercase", "asciifolding"],
                },
                "node_search_analyzer": {
                    "type": "custom",
                    "tokenizer": "standard",
                    "filter": ["lowercase", "asciifolding"],
                },
            }
        },
        "index": {
            "number_of_shards": 1,
            "number_of_replicas": 0,
        },
    },
    "mappings": {
        "dynamic": "strict",
        "properties": {
            "name": {
                "type": "text",
                "analyzer": "node_analyzer",
                "search_analyzer": "node_search_analyzer",
                "fields": {
                    "keyword": {"type": "keyword"}
                },
            },
            "displayName": {
                "type": "text",
                "analyzer": "node_analyzer",
                "search_analyzer": "node_search_analyzer",
            },
            "description": {
                "type": "text",
                "analyzer": "node_analyzer",
                "search_analyzer": "node_search_analyzer",
            },
            "aliases": {
                "type": "text",
                "analyzer": "node_analyzer",
                "search_analyzer": "node_search_analyzer",
            },
            "nodeType": {
                "type": "keyword",
            },
            "version": {
                "type": "integer",
            },
            "_raw": {
                "type": "binary",
                "doc_values": False,
            },
        }
    },
}


def _get_latest_version(node: Dict[str, Any]) -> int:
    v = node.get("version", 1)
    if isinstance(v, list):
        valid_versions = [int(item) for item in v if item is not None]
        return max(valid_versions) if valid_versions else 1
    return int(v or 1)




def _node_to_doc(node: Dict[str, Any]) -> Dict[str, Any]:
    """Convert a normalized node dict → ES document.
    _raw is stored as base64-encoded JSON binary so ES never tries to parse it.
    nodeType is now a LIST (e.g. ["action", "trigger"]) — ES 'keyword' fields
    natively support multi-value arrays, so no mapping change is needed.
    """
    import base64

    aliases = node.get("codex", {}).get("alias", [])
    aliases_str = " ".join(aliases) if isinstance(aliases, list) else str(aliases)

    raw_bytes  = json.dumps(node, ensure_ascii=False).encode("utf-8")
    raw_b64    = base64.b64encode(raw_bytes).decode("utf-8")

    node_type_value = node.get("nodeType", ["action"])
    if isinstance(node_type_value, str):
        node_type_value = [node_type_value]   # safety net for any stray legacy string

    return {
        "name":        node.get("name", ""),
        "displayName": node.get("displayName", ""),
        "description": node.get("description", ""),
        "aliases":     aliases_str,
        "nodeType":    node_type_value,   # ← list goes in, ES keyword field stores multi-value
        "version":     _get_latest_version(node),
        "_raw":        raw_b64,
    }


def _dedupe(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep latest version of each named node."""
    cache: Dict[str, Dict[str, Any]] = {}
    for node in nodes:
        name = node.get("name", "")
        if not name:
            continue
        cached = cache.get(name)
        if not cached or _get_latest_version(node) > _get_latest_version(cached):
            cache[name] = node
    return list(cache.values())


# ══════════════════════════════════════════════════════════════════════════════
# NodeSearchEngine
# ══════════════════════════════════════════════════════════════════════════════

class NodeSearchEngine:
    """
    Elasticsearch-backed node search engine. NO in-memory fallback.
    If ES is unreachable on init, raises ElasticsearchUnavailableError.
    """

    def __init__(self, node_types: List[Dict[str, Any]]):
        # ── Normalize & dedupe (used ONLY to seed the index, then discarded) ──
        node_types = normalize_nodes(node_types)
        deduped = _dedupe(node_types)

        # ── Keep ONLY a name index — no full node dicts in memory ─────────────
        self._name_index: set = {n.get("name", "") for n in deduped if n.get("name")}
        self._all_names_cache: Optional[List[Dict[str, str]]] = None

        # ── Connect to Elasticsearch (hard dependency now) ─────────────────────
        es_url = Config.es_url
        es_user = Config.es_user
        es_pass = Config.es_pass

        print(f"🔌 Connecting to Elasticsearch at {es_url}")
        try:
            if es_user and es_pass:
                self._es = Elasticsearch(
                    es_url,
                    basic_auth=(es_user, es_pass),
                    verify_certs=False,
                    request_timeout=60,
                    retry_on_timeout=True,
                    max_retries=2,
                )
            else:
                self._es = Elasticsearch(
                    es_url,
                    request_timeout=60,
                    retry_on_timeout=True,
                    max_retries=2,
                )

            if not self._es.ping():
                raise ESConnectionError("Ping failed")

            print(f"✅ Elasticsearch connected: {es_url}")
            # self._ensure_index()
            self._index_nodes(deduped)

        except Exception as e:
            print(f"❌ Elasticsearch unavailable: {e}")
            raise ElasticsearchUnavailableError(detail=str(e))

        # ── Register self with workflow.py so it can fetch single nodes ───────
        register_node_types(self)

        print(
            f"✅ NodeSearchEngine ready | "
            f"{len(self._name_index)} node names indexed | backend=elasticsearch "
        )

    # ──────────────────────────────────────────────────────────────
    # Public interface
    # ──────────────────────────────────────────────────────────────
    @staticmethod
    def _get_type_list(node: Dict[str, Any]) -> List[str]:
        """Always returns nodeType as a lowercase list, regardless of legacy shape."""
        nt = node.get("nodeType", ["action"])
        if isinstance(nt, str):
            nt = [nt]
        return [str(t).lower() for t in nt]

    def search_by_name(self, query: str, limit: int = 10) -> List[NodeSearchResult]:
        """Full-text fuzzy search across name, displayName, aliases, description."""
        return self._es_search_by_name(query, limit)

    def search_by_node_type(self, node_type: str, limit: int = 30) -> List[NodeSearchResult]:
        """Return all nodes that include the given nodeType in their type list. ES-only."""
        t = node_type.lower().strip()
        return self._es_search_by_type(t, limit)

    def resolve_node_type(self, requested: str) -> Tuple[str, str]:
        """
        Map whatever the LLM says → real registered node name.

        Resolution order:
          1. Exact match (against name index)
          2. Case-insensitive exact
          3. ES search top hit
          4. Hard fallback → "HTTP REQUEST"
        """
        req = requested.strip()

        if req in self._name_index:
            return req, f"Exact match: {req}"

        req_lower = req.lower()
        for name in self._name_index:
            if name.lower() == req_lower:
                return name, f"Case-insensitive match: '{req}' → '{name}'"

        results = self.search_by_name(req, limit=1)
        if results:
            return results[0].name, (
                f"Search match: '{req}' → '{results[0].name}' (score={results[0].score:.2f})"
            )

        fallback = "HTTP REQUEST"
        return fallback, f"No match for '{req}', falling back to '{fallback}'"

    def get_node_raw(self, name: str) -> Dict[str, Any]:
        """Fetch the FULL raw node dict for one node, directly from ES."""
        try:
            doc = self._es.get(index=ES_INDEX, id=name)
            return self._decode_raw(doc["_source"].get("_raw", ""))
        except NotFoundError:
            return {}
        except Exception as e:
            print(f"❌ get_node_raw('{name}') failed: {e}")
            return {}

    def get_node_details(self, node_name: str, version: int = 1, role: Optional[str] = None) -> Optional[NodeDetails]:
        node = self.get_node_raw(node_name)
        if not node:
            results = self.search_by_name(node_name, limit=1)
            if results:
                node = self.get_node_raw(results[0].name)
        if not node:
            return None
        
        
        effective_role = role or _infer_output_type(node_name)
        return NodeDetails(
            name=node.get("name", ""),
            display_name=node.get("displayName", ""),
            description=node.get("description", ""),
            properties=get_properties_for_role(node_name, effective_role),
            inputs=[],
            outputs=[],
            version=_get_latest_version(node),
        )

    def get_all_node_names(self) -> List[Dict[str, str]]:
        """
        Compact listing for LLM system prompt — fetched from ES, then CACHED
        in memory (small footprint: just name/displayName/nodeType/description
        strings, not full node schemas) since the catalog rarely changes mid-session.
        """
        if self._all_names_cache is not None:
            return self._all_names_cache

        try:
            resp = self._es.search(
                index=ES_INDEX,
                body={"size": 1000, "query": {"match_all": {}}, "_source": True},
            )
            hits = resp["hits"]["hits"]
            result = []
            for h in hits:
                node = self._decode_raw(h["_source"].get("_raw", ""))
                result.append({
                    "name": node.get("name", ""),
                    "displayName": node.get("displayName", ""),
                    "nodeType": node.get("nodeType", ""),
                    "description": node.get("description", ""),
                    "aliases": ", ".join(node.get("codex", {}).get("alias", [])),
                })
            self._all_names_cache = result
            return result
        except Exception as e:
            print(f"❌ get_all_node_names ES fetch failed: {e}")
            return []

    def format_result(self, result: NodeSearchResult) -> str:
        return (
            f"\n\t<node>"
            f"\n\t\t<node_name>{result.name}</node_name>"
            f"\n\t\t<node_type>{result.node_type}</node_type>"
            f"\n\t\t<node_description>{result.description}</node_description>"
            f"\n\t</node>"
        )

    # ──────────────────────────────────────────────────────────────
    # Elasticsearch internals
    # ──────────────────────────────────────────────────────────────

    # def _ensure_index(self) -> None:
    #     try:
    #         if self._es.indices.exists(index=ES_INDEX):
    #             mapping = self._es.indices.get_mapping(index=ES_INDEX)
    #             props = mapping[ES_INDEX]["mappings"].get("properties", {})
    #             has_old_boost = "boost" in props.get("name", {})
    #             has_old_object = props.get("_raw", {}).get("type") == "object"

    #             if has_old_boost or has_old_object:
    #                 print(f"🔄 Old ES mapping detected — recreating index '{ES_INDEX}'")
    #                 self._es.indices.delete(index=ES_INDEX)
    #             else:
    #                 print(f"📦 ES index '{ES_INDEX}' exists with correct mapping")
    #                 return

    #         self._es.indices.create(index=ES_INDEX, body=INDEX_MAPPING)
    #         print(f"📦 ES index '{ES_INDEX}' created with correct mapping")

    #     except Exception as e:
    #         print(f"❌ Could not create ES index: {e}")
    #         raise

    def _index_nodes(self, nodes: List[Dict[str, Any]]) -> None:
        """
        FULL reindex: delete old index, recreate, bulk-insert only current nodes.
        This ensures stale nodes (removed from the source API) don't linger in ES
        with their old/missing icon data.
        """
        if not nodes:
            return

        from elasticsearch.helpers import bulk

        # ── 1. Delete existing index completely (drops ALL stale docs) ────────
        try:
            if self._es.indices.exists(index=ES_INDEX):
                self._es.indices.delete(index=ES_INDEX)
                print(f"🗑️  Deleted old index '{ES_INDEX}' before reindex")
        except Exception as e:
            print(f"⚠️  Could not delete old index: {e}")

        # ── 2. Recreate index with correct mapping ──────────────────────────────
        try:
            self._es.indices.create(index=ES_INDEX, body=INDEX_MAPPING)
            print(f"📦 Recreated index '{ES_INDEX}'")
        except Exception as e:
            print(f"❌ Could not recreate index: {e}")
            raise

        # ── 3. Bulk insert only current nodes ───────────────────────────────────
        actions = [
            {
                "_index": ES_INDEX,
                "_id": node.get("name", ""),
                "_source": _node_to_doc(node),
            }
            for node in nodes
            if node.get("name")
        ]

        try:
            success, errors = bulk(self._es, actions, raise_on_error=False)
            print(f"📥 ES indexed {success} nodes | errors: {len(errors) if errors else 0}")
            if errors:
                for err in errors[:3]:
                    print(f"   ⚠️  Index error: {err}")
        except Exception as e:
            print(f"❌ Bulk index failed: {e}")
            raise

    def _es_search_by_name(self, query: str, limit: int) -> List[NodeSearchResult]:
        try:
            t_start = time.perf_counter()
            body = {
                "size": limit,
                "query": {
                    "bool": {
                        "should": [
                            {
                                "multi_match": {
                                    "query": query,
                                    "fields": [
                                        "displayName^1.5",
                                        "name^1.3",
                                        "aliases^1.0",
                                        "description^0.7",
                                    ],
                                    "type": "best_fields",
                                    "fuzziness": "AUTO",
                                    "prefix_length": 1,
                                    "operator": "or",
                                }
                            },
                            {
                                "multi_match": {
                                    "query": query,
                                    "fields": [
                                        "displayName^2.0",
                                        "name^1.5",
                                        "aliases^1.0",
                                    ],
                                    "type": "phrase_prefix",
                                    "max_expansions": 20,
                                }
                            },
                        ],
                        "minimum_should_match": 1,
                    }
                },
                "_source": True,
            }

            resp = self._es.search(index=ES_INDEX, body=body)

            elapsed_ms = (time.perf_counter() - t_start) * 1000
            print(f"⏱️ ES search '{query}' → {elapsed_ms:.1f}ms | hits: {len(resp['hits']['hits'])}")

            hits = resp["hits"]["hits"]
            results = []
            for hit in hits:
                raw_node = self._decode_raw(hit["_source"].get("_raw", ""))
                score = hit["_score"] or 0.0
                results.append(self._to_result(raw_node, score))
            return results

        except Exception as e:
            print(f"❌ ES search failed: {e}")
            return []

    def _es_search_by_type(self, node_type: str, limit: int) -> List[NodeSearchResult]:
        """Filter by nodeType keyword. ES-only — no in-memory fallback."""
        try:
            body = {
                "size": limit,
                "query": {"term": {"nodeType": node_type}},
                "_source": True,
            }
            resp = self._es.search(index=ES_INDEX, body=body)
            hits = resp["hits"]["hits"]
            return [self._to_result(self._decode_raw(h["_source"].get("_raw", "")), 100.0) for h in hits]
        except Exception as e:
            print(f"⚠️  ES type filter failed: {e}")
            return []

    # ──────────────────────────────────────────────────────────────
    # Shared helpers
    # ──────────────────────────────────────────────────────────────

    def _decode_raw(self, raw_b64: str) -> Dict[str, Any]:
        import base64
        try:
            raw_bytes = base64.b64decode(raw_b64.encode("utf-8"))
            return json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            return {}

    def _to_result(self, node: Dict[str, Any], score: float) -> NodeSearchResult:
        type_list = self._get_type_list(node)
        return NodeSearchResult(
            name=node.get("name", ""),
            display_name=node.get("displayName", ""),
            description=node.get("description", "No description"),
            version=_get_latest_version(node),
            inputs=[],
            outputs=[],
            score=score,
            node_type=", ".join(type_list),   # display ke liye joined string, e.g. "action, trigger"
        )

    # ──────────────────────────────────────────────────────────────
    # Live update (new nodes added to DB without restart)
    # ──────────────────────────────────────────────────────────────

    def add_or_update_node(self, node: Dict[str, Any]) -> None:
        """Add or update a single node in ES. No restart needed."""
        node = normalize_node(node)
        name = node.get("name", "")
        if not name:
            return

        self._name_index.add(name)
        self._all_names_cache = None  # invalidate cache

        try:
            self._es.index(index=ES_INDEX, id=name, document=_node_to_doc(node))
            print(f"🔄 ES node updated: {name}")
        except Exception as e:
            print(f"❌ ES update failed for '{name}': {e}")

    def delete_node(self, node_name: str) -> None:
        """Remove a node from ES (e.g. deprecated integration)."""
        self._name_index.discard(node_name)
        self._all_names_cache = None  # invalidate cache

        try:
            self._es.delete(index=ES_INDEX, id=node_name, ignore=[404])
            print(f"🗑️  ES node deleted: {node_name}")
        except Exception as e:
            print(f"❌ ES delete failed for '{node_name}': {e}")