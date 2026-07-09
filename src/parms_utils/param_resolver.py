# src/parms_help/param_resolver.py
"""
Parameter Resolver Engine — Y0 (staged, intent-first, always-wrap)

Fixes applied vs previous version:

  BUG 1 — Credential scan now respects branch gating. A field like HTTP
  REQUEST's "bearer_auth" is only flagged as pending-credential setup if its
  displayOptions.show condition is ACTUALLY satisfied by resolved values
  (e.g. only if authentication == "genericCredentialType" AND
  genericauthtype == "bearerauth"). If authentication resolves to "none",
  neither bearer_auth nor basicauth is ever flagged.

  BUG 2 — Every visible top-level field is now wrapped in the output,
  even if it was already set (e.g. seeded by add_node with a raw unwrapped
  value). Previously, already-set fields were skipped entirely and never
  re-emitted, leaving them unwrapped while sibling fields got wrapped —
  causing mixed formats on the same node.

  BUG 3 — Gate fields (options/select type) now check node_intent FIRST,
  before falling back to schema default / first option. Previously ALL
  options-type fields were force-classified as "rule" and NEVER consulted
  intent, so user-stated choices (e.g. "9am", "post a message", "create a
  sheet named X") never reached fields like trigger_at_hour, SLACK's
  operation, or GOOGLE SHEETS' operation — every node of the same type
  ended up with identical, request-blind defaults.
"""
from __future__ import annotations
from typing import Any, Dict, List, Optional, Tuple

from .schema_flattener import FlatField, flatten_level, dedupe_by_condition, resolve_visible_fields, condition_satisfied

_SKIP_TYPES = {"authentication", "credentials", "baseselector", "notice"}

_PATTERN_FIELD_KEYWORDS: Dict[str, List[str]] = {
    "email":   ["email", "to", "recipient", "cc", "bcc", "toemail"],
    "url":     ["url", "endpoint", "webhook", "file_url"],
    "channel": ["channel"],
    "phone":   ["phone", "mobile", "chatid", "chat_id"],
    "sheet":   ["sheet", "spreadsheet"],
    "table":   ["table", "collection", "database", "index"],
    "path":    ["path", "route"],
    "format":  ["from_format", "to_format", "format"],
}

_LLM_FIELD_KEYWORDS = [
    "message", "body", "text", "prompt", "content", "description",
    "summary", "template", "caption", "notes", "reply", "subjectline", "subject",
    "code", "script",
]

_BOOL_TRUE = {"true", "1", "yes"}
_BOOL_FALSE = {"false", "0", "no"}

EXECUTION_SETTING_DEFAULT: Dict[str, Any] = {
    "always_output_data": False,
    "execute_once": False,
    "retry_on_fail": False,
    "wait_between_tries": 1000,
    "max_retries": 2,
    "on_error": "stop_workflow",
    "notes": "",
    "display_note_in_flow": False,
}


def classify_field(field: Dict[str, Any]) -> str:
    """Classify one schema field into 'skip' | 'group' | 'gate' | 'pattern' | 'llm'."""
    ftype = str(field.get("type", "")).lower()
    name = str(field.get("name", "")).lower()

    if ftype == "array" and isinstance(field.get("fields"), list) and field["fields"]:
        return "group"

    if ftype in _SKIP_TYPES:
        return "skip"

    if ftype in ("json", "fixedcollection"):
        return "llm" if any(kw in name for kw in _LLM_FIELD_KEYWORDS) else "pattern"

    # 'gate' covers options/select/boolean/number — these decide branches
    # AND are the fields that most need user intent before falling back
    # to a schema default (BUG 3 fix: these used to be force-"rule").
    if ftype in ("boolean", "number", "integer", "options", "select"):
        return "gate"

    for keywords in _PATTERN_FIELD_KEYWORDS.values():
        if any(kw in name for kw in keywords):
            return "pattern"

    if any(kw in name for kw in _LLM_FIELD_KEYWORDS):
        return "llm"

    if ftype in ("string", "") and (field.get("default") not in (None, "") or field.get("required")):
        return "pattern"

    return "skip"


def _schema_fallback_value(field: Dict[str, Any]) -> Optional[Any]:
    """Schema-default fallback for gate fields — used ONLY when intent has nothing to say."""
    ftype = str(field.get("type", "")).lower()
    default = field.get("default")

    if ftype == "boolean":
        if isinstance(default, bool):
            return default
        if isinstance(default, str):
            if default.lower() in _BOOL_TRUE:
                return True
            if default.lower() in _BOOL_FALSE:
                return False
        return False if default in (None, "") else default

    if ftype in ("number", "integer"):
        return default if default not in (None, "") else None

    if ftype in ("options", "select"):
        options = field.get("options") or []
        if default not in (None, ""):
            return default
        if options:
            first = options[0]
            return first.get("value", first) if isinstance(first, dict) else first
        return None

    if default not in (None, ""):
        return default
    return None


def _match_option_value(field: Dict[str, Any], candidate: Any) -> Optional[Any]:
    """
    If node_intent gave a value for a gate/options field, validate it against
    the field's actual option set (matching by value OR by option display
    name, case-insensitively) so a loosely-phrased intent value ("Post
    Message", "post_message", "send message") still resolves to the correct
    canonical option value instead of being silently dropped.
    """
    if candidate in (None, ""):
        return None

    options = field.get("options") or []
    if not options:
        # No enumerated options (e.g. plain string/number field) — trust intent as-is.
        return candidate

    cand_str = str(candidate).strip().lower()
    for opt in options:
        if not isinstance(opt, dict):
            continue
        value = str(opt.get("value", "")).strip()
        label = str(opt.get("name", "")).strip()
        if cand_str == value.lower() or cand_str == label.lower():
            return opt.get("value", value)
        # loose contains-match as a second pass (e.g. "post a message" ~ "message")
        if cand_str in label.lower() or label.lower() in cand_str:
            return opt.get("value", value)
    return None


def resolve_gate_value(field: Dict[str, Any], node_intent: Dict[str, Any]) -> Optional[Any]:
    """Gate fields: try intent FIRST, then schema default/first-option fallback."""
    name = field.get("name", "")
    lname = name.lower()

    candidate = node_intent.get(name)
    if candidate in (None, ""):
        candidate = node_intent.get(lname)

    if candidate not in (None, ""):
        matched = _match_option_value(field, candidate)
        if matched is not None:
            return matched

    return _schema_fallback_value(field)


def resolve_pattern_value(field: Dict[str, Any], node_intent: Dict[str, Any]) -> Optional[Any]:
    if not node_intent:
        return None
    name = field.get("name", "")
    lname = name.lower()
    if name in node_intent:
        return node_intent[name]
    if lname in node_intent:
        return node_intent[lname]
    for category, keywords in _PATTERN_FIELD_KEYWORDS.items():
        if any(kw in lname for kw in keywords) and category in node_intent:
            return node_intent[category]
    return None


def _resolve_layer(
    properties: List[Dict[str, Any]],
    node_intent: Dict[str, Any],
    seed: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """
    Resolve ONE schema level. Returns (values, llm_pending_fields) where
    `values` contains EVERY field that became visible and was successfully
    resolved — including ones seeded from existing_params — so the caller
    can wrap ALL of them consistently (BUG 2 fix).
    """
    all_fields = flatten_level(properties)
    deduped = list(dedupe_by_condition(all_fields).values())

    # `resolved` drives branch-visibility decisions (condition_satisfied).
    # `values` is what actually gets returned/emitted — kept separate so a
    # pre-seeded value still participates in gating AND still gets emitted.
    resolved: Dict[str, Any] = dict(seed or {})
    values: Dict[str, Any] = {}
    llm_pending: List[Dict[str, Any]] = []

    remaining = list(deduped)
    for _ in range(6):
        visible = resolve_visible_fields(remaining, resolved)
        if not visible:
            break
        newly_resolved_any = False

        for flat in visible:
            field = flat.field
            name = field["name"]
            bucket = classify_field(field)

            if bucket == "skip":
                remaining = [f for f in remaining if f is not flat]
                continue

            if bucket == "group":
                nested_intent = node_intent.get(name, {}) if isinstance(node_intent.get(name), dict) else node_intent
                existing_row_seed = {}
                existing = resolved.get(name)
                if isinstance(existing, list) and existing and isinstance(existing[0], dict):
                    existing_row_seed = existing[0]
                row_values, row_llm_pending = _resolve_layer(field["fields"], nested_intent, seed=existing_row_seed)
                for llm_field in row_llm_pending:
                    lname = llm_field["name"]
                    val = node_intent.get(lname)
                    if val not in (None, ""):
                        row_values[lname] = val
                resolved[name] = [row_values]
                values[name] = [row_values]
                newly_resolved_any = True
                remaining = [f for f in remaining if f is not flat]
                continue

            if bucket == "gate":
                # Already have a value (from seed or an earlier pass)? Keep it
                # for gating purposes, but STILL emit it in `values` (BUG 2).
                if name in resolved and resolved[name] not in (None, ""):
                    values[name] = resolved[name]
                    remaining = [f for f in remaining if f is not flat]
                    continue
                value = resolve_gate_value(field, node_intent)  # BUG 3: intent-first
                if value is not None:
                    resolved[name] = value
                    values[name] = value
                    newly_resolved_any = True
                remaining = [f for f in remaining if f is not flat]
                continue

            if bucket == "pattern":
                if name in resolved and resolved[name] not in (None, ""):
                    values[name] = resolved[name]
                    remaining = [f for f in remaining if f is not flat]
                    continue
                value = resolve_pattern_value(field, node_intent)
                if value not in (None, ""):
                    resolved[name] = value
                    values[name] = value
                    newly_resolved_any = True
                remaining = [f for f in remaining if f is not flat]
                continue

            if bucket == "llm":
                if name in resolved and resolved[name] not in (None, ""):
                    values[name] = resolved[name]
                    remaining = [f for f in remaining if f is not flat]
                    continue
                llm_pending.append(field)
                remaining = [f for f in remaining if f is not flat]

        if not newly_resolved_any and not any(f.is_gate() for f in visible):
            break

    return values, llm_pending


def _wrap_top_level(value: Any) -> Any:
    return {"mode": "fixed", "value": value}


def collect_intent_field_names(properties: List[Dict[str, Any]], depth: int = 0, max_depth: int = 1) -> Tuple[List[str], List[str]]:
    """
    Scan schema (top-level + one level into nested groups) for fields that
    should be asked about in the intent-extraction call: gate fields (so
    user choices like "9am"/"post message" reach them — BUG 3), pattern
    fields, and llm fields.
    """
    gate_and_pattern_names: List[str] = []
    llm_names: List[str] = []
    for field in properties:
        if not isinstance(field, dict) or not field.get("name"):
            continue
        bucket = classify_field(field)
        if bucket in ("gate", "pattern"):
            gate_and_pattern_names.append(field["name"])
        elif bucket == "llm":
            llm_names.append(field["name"])
        elif bucket == "group" and depth < max_depth:
            nested_gp, nested_llm = collect_intent_field_names(field["fields"], depth + 1, max_depth)
            gate_and_pattern_names.extend(nested_gp)
            llm_names.extend(nested_llm)
    return gate_and_pattern_names, llm_names


def find_pending_credentials(
    properties: List[Dict[str, Any]],
    resolved_top_level: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Return credential/authentication fields that are ACTUALLY visible given
    the resolved gate values — never flags a field sitting in an inactive
    branch (BUG 1 fix). `resolved_top_level` should be the raw (unwrapped)
    gate values already decided for this node (e.g. {"authentication": "none"}).
    """
    all_fields = flatten_level(properties)
    deduped = list(dedupe_by_condition(all_fields).values())
    pending = []
    for flat in deduped:
        field = flat.field
        ftype = str(field.get("type", "")).lower()
        if ftype not in ("authentication", "credentials"):
            continue
        if condition_satisfied(flat.condition, resolved_top_level):
            pending.append(field)
    return pending


def resolve_schema(
    properties: List[Dict[str, Any]],
    existing_params: Dict[str, Any],
    node_intent: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """
    Full node parameter resolution — single entry point per node.

    Returns (updates, pending_credential_fields):
      - updates: complete top-level parameter dict, EVERY value wrapped in
        {"mode": "fixed", "value": ...}, execution_setting attached.
      - pending_credential_fields: only credential fields on branches that
        are ACTUALLY active given the resolved values — safe to report to
        the user without false positives.
    """
    seed: Dict[str, Any] = {}
    for k, v in (existing_params or {}).items():
        if isinstance(v, dict) and "value" in v and "mode" in v:
            seed[k] = v["value"]
        else:
            seed[k] = v

    raw_values, _llm_pending_unused = _resolve_layer(properties, node_intent, seed=seed)

    updates: Dict[str, Any] = {}
    for name, value in raw_values.items():
        updates[name] = _wrap_top_level(value)

    if "execution_setting" not in existing_params and "execution_setting" not in updates:
        updates["execution_setting"] = dict(EXECUTION_SETTING_DEFAULT)

    # Credential check uses the RAW resolved top-level values (unwrapped),
    # since displayOptions.show conditions reference raw values, not the
    # {"mode","value"} wrapper.
    pending_credentials = find_pending_credentials(properties, raw_values)

    return updates, pending_credentials