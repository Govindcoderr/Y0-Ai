from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable


_PLACEHOLDER_RE = re.compile(
    r"(\{\{\s*path\s*\}\}|YOUR_|API\.EXAMPLE\.COM|<__PLACEHOLDER_VALUE__)",
    re.IGNORECASE,
)
_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?$"
)
_TOOL_NAME_SUFFIX_RE = re.compile(r"<\|.*$")


def clean_model_response(text: str) -> str:
    """
    Return only the user-facing part of model output.

    Some reasoning/chat endpoints can include internal channel text before the
    final answer, e.g. "analysis...assistantfinal...". Keep the last final
    answer marker when present and leave ordinary responses unchanged.
    """
    cleaned = (text or "").strip()
    lowered = cleaned.lower()

    for marker in (
        "assistantfinal",
        "assistant final",
        "final_answer",
        "<|final|>",
        "final:",
    ):
        idx = lowered.rfind(marker)
        if idx >= 0:
            cleaned = cleaned[idx + len(marker):].strip()
            break

    return cleaned


def count_connections(workflow) -> int:
    return sum(
        len(branch)
        for connection_types in workflow.connections.values()
        for branches in connection_types.values()
        for branch in branches
    )


def normalize_tool_name(name: Any) -> str:
    return _TOOL_NAME_SUFFIX_RE.sub("", str(name or "")).strip()


def find_workflow_coverage_issues(intent: Any, techniques: Iterable[Any], workflow, node_catalog=()) -> list[str]:
    catalog_by_name = {
        str(node.get("name", "")): node
        for node in node_catalog
        if isinstance(node, dict)
    }
    roles = set()
    for node in workflow.nodes:
        role = getattr(node, "role", None)
        if not role:
            role = catalog_by_name.get(getattr(node, "type", ""), {}).get("nodeType")
        if role:
            roles.add(str(role).lower())

    technique_names = {
        str(getattr(technique, "value", technique)).lower()
        for technique in techniques or []
    }
    conditions = getattr(intent, "conditions", []) if intent is not None else []
    data_sources = getattr(intent, "data_sources", []) if intent is not None else []

    issues: list[str] = []
    if conditions or "triage" in technique_names:
        if "conditional" not in roles:
            issues.append(
                "The request includes conditions or routing, but the workflow has no conditional-role node."
            )

    if data_sources and not workflow.nodes:
        issues.append("The request includes an input source, but the workflow has no trigger.")

    return issues


def iter_parameter_values(value: Any, path: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}" if path else str(key)
            yield from iter_parameter_values(child, child_path)
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            yield from iter_parameter_values(child, f"{path}[{index}]")
        return
    yield path, value


def is_placeholder_value(value: Any) -> bool:
    return isinstance(value, str) and bool(_PLACEHOLDER_RE.search(value))


def is_iso_datetime(value: Any) -> bool:
    return isinstance(value, str) and bool(_ISO_DATETIME_RE.match(value.strip()))


def parse_iso_datetime(value: Any) -> datetime | None:
    if not is_iso_datetime(value):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def find_setup_issues(workflow) -> list[str]:
    issues: list[str] = []
    now = datetime.now(timezone.utc)

    for node in workflow.nodes:
        node_label = f"'{node.name}' ({node.type})"
        parameters = node.parameters or {}

        for path, value in iter_parameter_values(parameters):
            if is_placeholder_value(value):
                issues.append(f"{node_label} contains unresolved placeholder '{path}'.")

        node_type = (node.type or "").upper()
        if node_type in {"IF", "SWITCH"}:
            conditions = parameters.get("conditions", {})
            rows = conditions.get("value", []) if isinstance(conditions, dict) else conditions
            if not rows:
                issues.append(f"{node_label} needs at least one routing condition.")
            for index, row in enumerate(rows or []):
                if not isinstance(row, dict):
                    issues.append(f"{node_label} condition {index + 1} is invalid.")
                    continue
                if not row.get("value1") or not row.get("operator"):
                    issues.append(f"{node_label} condition {index + 1} is incomplete.")
                if str(row.get("value1", "")).strip().lower() in {
                    "{{$json.qualified}}",
                    "{{$json.isqualified}}",
                    "{{$json.qualification_status}}",
                }:
                    issues.append(
                        f"{node_label} needs a mapped qualification field or an upstream qualification step."
                    )

        if "CALENDAR" in node_type:
            start = parse_iso_datetime(parameters.get("start_time"))
            end = parse_iso_datetime(parameters.get("end_time"))
            after = parse_iso_datetime(parameters.get("after"))
            before = parse_iso_datetime(parameters.get("before"))

            if start and end and start >= end:
                issues.append(f"{node_label} needs an end time after its start time.")
            if after and before and after >= before:
                issues.append(f"{node_label} needs an availability window with 'before' after 'after'.")
            if any(value and value < now for value in (start, end, after, before)):
                issues.append(f"{node_label} contains a past fixed date and needs runtime scheduling values.")
            if str(parameters.get("operation", "")).lower() == "availability":
                issues.append(f"{node_label} checks availability but still needs a meeting-booking step.")

        if "EMAIL" in node_type:
            if not any(parameters.get(key) for key in ("to", "recipient", "recipients", "toEmail")):
                issues.append(f"{node_label} needs a recipient mapping.")
            if not any(parameters.get(key) for key in ("subject", "subjectLine")):
                issues.append(f"{node_label} needs an email subject.")
            if not any(parameters.get(key) for key in ("body", "message", "html", "text")):
                issues.append(f"{node_label} needs an email body.")

    return list(dict.fromkeys(issues))


def is_schema_example_default(key: str, value: Any) -> bool:
    if is_placeholder_value(value) or is_iso_datetime(value):
        return True
    if key == "form_fields" and isinstance(value, str) and len(value) > 250:
        return True
    return False


def sanitize_generated_parameters(node_type: str, parameters: dict[str, Any] | None) -> dict[str, Any]:
    sanitized = dict(parameters or {})

    for key, value in list(sanitized.items()):
        if is_schema_example_default(key, value):
            sanitized.pop(key)

    if "CALENDAR" in (node_type or "").upper():
        now = datetime.now(timezone.utc)
        for key in ("start_time", "end_time", "after", "before"):
            parsed = parse_iso_datetime(sanitized.get(key))
            if parsed and parsed < now:
                sanitized.pop(key)

        if sanitized.get("start_time") == sanitized.get("end_time"):
            sanitized.pop("start_time", None)
            sanitized.pop("end_time", None)
        if sanitized.get("after") == sanitized.get("before"):
            sanitized.pop("after", None)
            sanitized.pop("before", None)

    return sanitized
