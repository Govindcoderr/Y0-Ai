
# backend/tools/update_parameters.py
"""
update_parameters tool — merges new parameter values into an existing node.

LLM calls this when node-specific values need changing without rebuilding the node.
"""

from langchain_core.tools import tool
from typing import Annotated, Dict, Any
from ..types.workflow import SimpleWorkflow
from ..utils.workflow_analysis import sanitize_generated_parameters


def _deep_merge(base: Dict[str, Any], overlay: Dict[str, Any]) -> Dict[str, Any]:
    """
    Recursively merge overlay into base.

    - Dicts are merged key-by-key (nested dicts merged recursively).
    - Non-dict values in overlay replace base values entirely.
    - Keys present only in base are preserved.
    """
    result = dict(base)
    for key, value in overlay.items():
        if (
            key in result
            and isinstance(result[key], dict)
            and isinstance(value, dict)
        ):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def create_update_parameters_tool(workflow: SimpleWorkflow):

    @tool
    def update_parameters(
        node_name: Annotated[
            str,
            "Exact name of the node to update (as used in add_node). "
            "You may also pass the node ID.",
        ],
        parameters: Annotated[
            Dict[str, Any],
            "Parameters to update. Only pass keys that need to change — "
            "existing keys are preserved. Nested dicts are merged recursively.",
        ],
    ) -> str:
        """
        Update parameters of an existing node in the workflow.

        Use this to change node-specific values such as:
          - URL, method, headers (HTTP REQUEST)
          - chatId, message (TELEGRAM)
          - subject, body, to (email nodes)
          - schedule interval/time (SCHEDULE TRIGGER)
          - conditions (IF / SWITCH)

        Parameters are DEEP MERGED with existing values:
          - Top-level keys you provide override existing keys
          - Nested dict keys are merged recursively (not replaced wholesale)
          - Keys you do NOT provide are left untouched

        Examples:
          update_parameters("Send Alert", {"chatId": "123", "message": "Hello!"})
          update_parameters("Schedule Trigger", {
            "rule": {"interval": [{"field": "hours", "hoursInterval": 2}]}
          })
          update_parameters("Check Status", {
            "conditions": {"value": [{"value1": "{{$json.status}}", "operator": "equal", "value2": "active"}]}
          })
        """
        # ── Find node by name, then by ID as fallback ──────────────────────────
        node = workflow.get_node_by_name(node_name)
        if not node:
            node = workflow.get_node_by_id(node_name)
        if not node:
            available = [(n.name, n.id[:8]) for n in workflow.nodes]
            return (
                f"❌ Node '{node_name}' not found.\n"
                f"   Available nodes (name, id prefix): {available}"
            )

        # ── Sanitize incoming parameters ───────────────────────────────────────
        sanitized = sanitize_generated_parameters(node.type, parameters)

        # ── Deep merge into existing parameters ───────────────────────────────
        before = dict(node.parameters)
        node.parameters = _deep_merge(node.parameters, sanitized)

        # ── Report what changed ────────────────────────────────────────────────
        changed_keys = list(sanitized.keys())
        added_keys = [k for k in changed_keys if k not in before]
        updated_keys = [k for k in changed_keys if k in before]

        lines = [f"✓ Updated '{node.name}' ({node.type})"]
        if updated_keys:
            lines.append(f"   Modified keys : {updated_keys}")
        if added_keys:
            lines.append(f"   Added keys    : {added_keys}")
        lines.append(f"   Parameters now: {node.parameters}")
        return "\n".join(lines)

    return update_parameters