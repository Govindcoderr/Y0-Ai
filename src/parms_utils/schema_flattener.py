# src/parms_help/schema_flattener.py
"""
Schema Flattener — Y0

Handles the real schema shapes seen in production:
  - Duplicate field names gated by displayOptions.show (HTTP REQUEST's "body" x4,
    GOOGLE SHEETS' "operation"/"document_id"/"sheet_id" repeated per resource/operation branch)
  - Nested repeating groups: "type": "array" fields carrying their own "fields": [...]
    (SCHEDULE TRIGGER's "rules")
  - Multi-level cascades: resource -> operation -> leaf fields (GOOGLE SHEETS)
"""
from __future__ import annotations
from typing import Any, Dict, List, Tuple


class FlatField:
    __slots__ = ("field", "condition")

    def __init__(self, field: Dict[str, Any], condition: Dict[str, List[Any]]):
        self.field = field
        self.condition = condition or {}

    @property
    def name(self) -> str:
        return self.field.get("name", "")

    def is_gate(self) -> bool:
        """Fields with no condition and options/boolean type — these decide branches."""
        return not self.condition and str(self.field.get("type", "")).lower() in ("options", "boolean")

    def is_group(self) -> bool:
        """Array-type field carrying its own nested 'fields' list (repeating group)."""
        return (
            str(self.field.get("type", "")).lower() == "array"
            and isinstance(self.field.get("fields"), list)
            and bool(self.field["fields"])
        )


def _condition_of(field: Dict[str, Any]) -> Dict[str, List[Any]]:
    return (field.get("displayOptions") or {}).get("show") or {}


def flatten_level(properties: List[Dict[str, Any]]) -> List[FlatField]:
    """Flatten ONE level of properties (does not recurse into groups)."""
    flat: List[FlatField] = []
    for field in properties:
        if not isinstance(field, dict) or not field.get("name"):
            continue
        flat.append(FlatField(field, _condition_of(field)))
    return flat


def condition_satisfied(condition: Dict[str, List[Any]], resolved: Dict[str, Any]) -> bool:
    """A field is active only if every sibling condition is already satisfied."""
    for sibling, allowed in condition.items():
        current = resolved.get(sibling)
        if current is None:
            return False
        if current not in allowed:
            return False
    return True


def dedupe_by_condition(fields: List[FlatField]) -> Dict[Tuple[str, Tuple], FlatField]:
    """
    Key by (name, sorted condition items) — this is what distinguishes
    HTTP REQUEST's four "body" variants or GOOGLE SHEETS' repeated
    "operation"/"document_id" fields from each other.
    """
    keyed: Dict[Tuple[str, Tuple], FlatField] = {}
    for f in fields:
        key = (f.name, tuple(sorted((k, tuple(v)) for k, v in f.condition.items())))
        keyed.setdefault(key, f)
    return keyed


def resolve_visible_fields(all_fields: List[FlatField], resolved: Dict[str, Any]) -> List[FlatField]:
    """Fields whose displayOptions.show condition is satisfied given values resolved so far."""
    return [f for f in all_fields if condition_satisfied(f.condition, resolved)]