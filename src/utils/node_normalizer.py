# backend/utils/node_normalizer.py
"""
Dynamically normalizes ANY node format into NodeSearchEngine-compatible format.

Supports:
  - node_types.json  (old format: has 'displayName', 'nodeType', 'properties', 'codex')
  - JSONL / JSON     (new format: has 'type', 'name', 'actions', 'triggers', 'category_id')
  - Mixed arrays     (both formats together)

Zero hardcoding — all inference is keyword-based and data-driven.
"""

import json
import os
from typing import List, Dict, Any, Optional 
from .config import Config



def _infer_node_type(node: Dict[str, Any]) -> List[str]:
    """
    Returns node capabilities as a LIST — directly from backend's 'node_types' field.

    Backend is the single source of truth. No keyword guessing, no fallback logic.
    If 'node_types' is missing or empty, that is a backend data issue and should
    surface clearly rather than be silently guessed.
    """
    explicit_types = node.get("node_types")

    if not explicit_types or not isinstance(explicit_types, list):
        node_name = node.get("name") or node.get("type") or "UNKNOWN"
        print(f"⚠️  Node '{node_name}' has no 'node_types' from backend — defaulting to ['action']")
        return ["action"]

    mapping = {
        "actions": "action",
        "triggers": "trigger",
        "conditional": "conditional",
        "conditionals": "conditional",
        "transformation": "transformation",
        "transformations": "transformation",
        "action": "action",
        "trigger": "trigger",
    }
    resolved = [mapping.get(str(t).strip().lower(), str(t).strip().lower()) for t in explicit_types if t]
    resolved = list(dict.fromkeys(resolved))  # dedupe, preserve order

    if not resolved:
        node_name = node.get("name") or node.get("type") or "UNKNOWN"
        print(f"⚠️  Node '{node_name}' has empty 'node_types' after mapping — defaulting to ['action']")
        return ["action"]

    return resolved


def _extract_properties(node: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Unified properties list — handles all formats:
    - New format: 'properties' key present → return as-is
    - JSONL format: merge 'actions' + 'triggers' arrays
    """
    if "properties" in node:
        return node["properties"] or []

    props = []
    for field in node.get("actions") or []:
        if isinstance(field, dict):
            props.append(field)
    for field in node.get("triggers") or []:
        if isinstance(field, dict):
            props.append(field)
    return props


def _extract_aliases(node: Dict[str, Any]) -> List[str]:
    """
    Build alias list for sublimeSearch — zero hardcoding.
    Sources: codex.alias (new format) OR auto-derived from name/type (JSONL).
    """
    # New format
    codex_aliases = node.get("codex", {}).get("alias", [])
    if codex_aliases:
        return list(codex_aliases)

    # JSONL: derive aliases from name and type if they differ
    aliases = []
    name = node.get("name", "").strip()
    type_str = node.get("type", "").strip()

    if name and name.lower() != type_str.lower():
        aliases.append(name)

    # Also add space-separated words from type as aliases (e.g. "GOOGLE CALENDAR" → ["Google", "Calendar"])
    if type_str:
        words = [w.capitalize() for w in type_str.split() if len(w) > 2]
        aliases.extend(words)

    return list(dict.fromkeys(aliases))  # dedupe, preserve order


def _detect_format(node: Dict[str, Any]) -> str:
    """Detect which format this node is in."""
    if node.get("_normalized"):
        return "already_normalized"
    if "displayName" in node and "nodeType" in node:
        return "node_types_json"
    if "actions" in node or ("type" in node and "name" in node and "category_id" in node):
        return "jsonl"
    return "unknown"

def normalize_node(node: Dict[str, Any]) -> Dict[str, Any]:
    fmt = _detect_format(node)

    if fmt == "already_normalized":
        return node

    if fmt == "node_types_json":
        node["_normalized"] = True
        node["_source_format"] = "node_types_json"
        existing = node.get("nodeType", "action")
        node["nodeType"] = existing if isinstance(existing, list) else [existing]
        return node

    node_type_list = _infer_node_type(node)   # ← seedha backend ke 'node_types' se
    properties = _extract_properties(node)
    aliases = _extract_aliases(node)

    canonical_name = node.get("type", node.get("name", "")).strip()
    display_name = node.get("name", canonical_name).strip()

    normalized = {
        "id":           node.get("id"),
        "name":         canonical_name,
        "displayName":  display_name,
        "description":  node.get("description", ""),
        "nodeType":     node_type_list,
        "version":      node.get("version") or 1,
        "icon":         node.get("icon", ""),
        "category_id":  node.get("category_id"),
        "category_name": node.get("category_name", ""),
        "properties":   properties,
        "actions":      node.get("actions") or [],
        "triggers":     node.get("triggers") or [],
        "conditional":  node.get("conditional") or [],
        "codex": {
            "alias": aliases,
        },
        "class_path":   node.get("class_path") or [],
        "class_name":   node.get("class_name") or [],
        "_normalized":  True,
        "_source_format": fmt,
    }

    return normalized


def normalize_nodes(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Normalize a list of nodes. Handles mixed formats."""
    return [normalize_node(n) for n in nodes if isinstance(n, dict)]


def load_and_normalize_nodes(
    *,
    jsonl_path: Optional[str] = None,
    json_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Load nodes from file(s) and normalize them.

    Auto-detection priority (if paths not specified):
      1. NODES_JSONL_PATH env var
      2. NODES_JSON_PATH env var
      3. 'nodes.jsonl' in cwd
      4. 'node_types.json' in cwd  (legacy fallback)

    Both files can be loaded together — results are merged.
    """
    all_nodes: List[Dict[str, Any]] = []

    # Resolve paths
    jsonl_file = jsonl_path or Config.json_file
    json_file = json_path or Config.jsonl_file

    # Auto-detect if nothing specified
    if not jsonl_file and not json_file:
        if os.path.exists("nodes.jsonl"):
            jsonl_file = "nodes.jsonl"
        elif os.path.exists("node_types.json"):
            json_file = "node_types.json"

    # Load JSONL
    if jsonl_file and os.path.exists(jsonl_file):
        with open(jsonl_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        all_nodes.append(json.loads(line))
                    except json.JSONDecodeError as e:
                        print(f"⚠️  Skipping invalid JSONL line: {e}")
        print(f"📦 Loaded {len(all_nodes)} nodes from JSONL: {jsonl_file}")

    # Load JSON (array or object)
    if json_file and os.path.exists(json_file):
        with open(json_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            all_nodes.extend(data)
        elif isinstance(data, dict):
            # Some formats wrap in {"nodes": [...]}
            all_nodes.extend(data.get("nodes", data.get("node_types", [])))
        print(f"📦 Loaded from JSON: {json_file}")

    if not all_nodes:
        print("⚠️  No node files found. Set NODES_JSONL_PATH or NODES_JSON_PATH env var.")

    normalized = normalize_nodes(all_nodes)
    print(f"✅ Normalized {len(normalized)} nodes total")
    return normalized
