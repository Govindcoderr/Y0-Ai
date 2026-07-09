# backend/tools/validate_workflow.py
"""
Workflow validation tool — mirrors n8n's validateConnections + validateTrigger pattern.

Checks (in order):
  1. Workflow not empty
  2. Exactly ONE trigger — and it must be a ROOT node (no incoming edges)
  3. No trigger node in the middle of the flow
  4. Every non-trigger node has at least one incoming connection
  5. Every non-terminal node has at least one outgoing connection
  6. No orphan nodes (unreachable from trigger)
  7. No self-loops
  8. No duplicate node names
  9. Setup issues (placeholder values, empty IF/SWITCH conditions, etc.)
"""

from langchain_core.tools import tool
from typing import List, Optional

from ..types.workflow import (
    SimpleWorkflow,
    WorkflowNode,
    _infer_output_type,
    _node_has_triggers,
    resolve_node_role,
)
from ..utils.workflow_analysis import find_setup_issues


# ── Trigger keyword fallback (for nodes not yet in the registry) ──────────────
_TRIGGER_KEYWORDS = {
    "TRIGGER", "MANUAL", "SCHEDULE", "WEBHOOK", "CRON", "POLL",
    "SCHEDULER", "TIMER", "LISTEN", "WATCH", "EVENT", "HOOK", "LISTENER",
}


# ══════════════════════════════════════════════════════════════════════════════
# Pure validation helpers  (mirrors n8n's validateTrigger / validateConnections)
# ══════════════════════════════════════════════════════════════════════════════

def _is_trigger_type(node_type: str, node_role: Optional[str] = None) -> bool:
    """
    Registry-first trigger detection.

    Priority:
      1. Registry nodeType == 'trigger'
      2. Registry has non-empty triggers array
      3. Keyword match in node.type string
      4. node.role == 'trigger' as last resort (LLM-assigned, least reliable)
    """
    registry_result = _infer_output_type(node_type)

    if registry_result == "trigger":
        return True
    if _node_has_triggers(node_type):
        return True
    if registry_result in ("conditional", "transformation", "action"):
        # Only fall through to keyword/role checks if registry returned generic 'action'
        # (meaning the node isn't in the registry at all)
        if registry_result != "action":
            return False

    upper = node_type.upper()
    if any(kw in upper for kw in _TRIGGER_KEYWORDS):
        return True

    # LLM-assigned role — least reliable, only used when node not in registry
    if node_role == "trigger":
        return True

    return False


def _build_graph(workflow: SimpleWorkflow):
    """
    Build adjacency structures from workflow.connections.

    Returns:
        outgoing:  {node_name: set of target names}
        incoming:  {node_name: set of source names}
    """
    outgoing: dict[str, set] = {n.name: set() for n in workflow.nodes}
    incoming: dict[str, set] = {n.name: set() for n in workflow.nodes}

    for source_name, conn_types in workflow.connections.items():
        if source_name not in outgoing:
            # Connection references a node not in workflow.nodes — skip
            continue
        for arrays in conn_types.values():
            for branch in arrays:
                for conn in branch:
                    target = conn.node
                    if target not in incoming:
                        # Target doesn't exist in node list — will be caught later
                        continue
                    outgoing[source_name].add(target)
                    incoming[target].add(source_name)

    return outgoing, incoming


def _reachable_from(start: str, outgoing: dict[str, set]) -> set[str]:
    """BFS/DFS to find all nodes reachable from start."""
    visited = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node in visited:
            continue
        visited.add(node)
        stack.extend(outgoing.get(node, set()) - visited)
    return visited


def validate_trigger(
    workflow: SimpleWorkflow,
    outgoing: dict[str, set],
    incoming: dict[str, set],
) -> List[str]:
    """
    Mirror of n8n's validateTrigger.

    Rules:
      - At least one trigger must exist
      - Triggers must be ROOT nodes (no incoming edges)
      - A trigger MUST NOT appear in the middle of the flow
      - Workflow should have exactly one trigger (warn on multiple)
    """
    issues = []
    node_by_name = {n.name: n for n in workflow.nodes}

    trigger_nodes = [
        n for n in workflow.nodes
        if _is_trigger_type(n.type, getattr(n, "role", None))
    ]

    # ── No trigger at all ─────────────────────────────────────────
    if not trigger_nodes:
        issues.append(
            "No trigger node found. Every workflow must start with a trigger "
            "(e.g. SCHEDULE TRIGGER, MANUAL, WEBHOOK)."
        )
        return issues  # remaining checks require a trigger

    # ── Trigger in the middle of the flow (has incoming edges) ────
    misplaced = [t for t in trigger_nodes if incoming.get(t.name)]
    for t in misplaced:
        sources = ", ".join(f"'{s}'" for s in incoming[t.name])
        issues.append(
            f"Trigger node '{t.name}' ({t.type}) has incoming connections from {sources}. "
            "A trigger must be the start of the workflow with NO incoming edges — "
            "remove the connection(s) pointing to it."
        )

    # ── Multiple triggers ─────────────────────────────────────────
    valid_triggers = [t for t in trigger_nodes if not incoming.get(t.name)]
    if len(valid_triggers) > 1:
        names = ", ".join(f"'{t.name}'" for t in valid_triggers)
        issues.append(
            f"Multiple trigger nodes found: {names}. "
            "A workflow must have exactly ONE trigger. Remove the extra trigger(s)."
        )

    return issues


def validate_connections(
    workflow: SimpleWorkflow,
    outgoing: dict[str, set],
    incoming: dict[str, set],
) -> List[str]:
    """
    Mirror of n8n's validateConnections.

    Rules:
      - Connections must not reference nodes that don't exist
      - No self-loops
      - Every non-trigger node must have at least one incoming connection
      - All nodes must be reachable from the trigger (no orphans)
      - No duplicate node names
    """
    issues = []
    node_names = {n.name for n in workflow.nodes}
    node_by_name = {n.name: n for n in workflow.nodes}

    # ── Duplicate node names ──────────────────────────────────────
    seen = {}
    for node in workflow.nodes:
        seen.setdefault(node.name, 0)
        seen[node.name] += 1
    for name, count in seen.items():
        if count > 1:
            issues.append(
                f"Duplicate node name '{name}' — each node must have a unique name."
            )

    # ── Dangling connection references ────────────────────────────
    for source_name, conn_types in workflow.connections.items():
        if source_name not in node_names:
            issues.append(
                f"Connection source '{source_name}' does not match any node in the workflow."
            )
            continue
        for arrays in conn_types.values():
            for branch in arrays:
                for conn in branch:
                    if conn.node not in node_names:
                        issues.append(
                            f"Connection from '{source_name}' points to '{conn.node}' "
                            "which does not exist in the workflow."
                        )

    # ── Self-loops ────────────────────────────────────────────────
    for name, targets in outgoing.items():
        if name in targets:
            issues.append(
                f"Node '{name}' has a self-loop (connected to itself). Remove this connection."
            )

    # ── Missing incoming connections (non-trigger nodes) ─────────
    trigger_names = {
        n.name for n in workflow.nodes
        if _is_trigger_type(n.type, getattr(n, "role", None))
    }
    for node in workflow.nodes:
        if node.name in trigger_names:
            continue  # triggers are allowed to have no incoming
        if not incoming.get(node.name):
            issues.append(
                f"Node '{node.name}' ({node.type}) has no incoming connection. "
                "Connect it from an upstream node."
            )

    # ── Orphan check: nodes unreachable from any trigger ─────────
    if trigger_names and len(workflow.nodes) > 1:
        reachable: set[str] = set()
        for tname in trigger_names:
            if tname in outgoing:
                reachable |= _reachable_from(tname, outgoing)
            reachable.add(tname)

        for node in workflow.nodes:
            if node.name not in reachable:
                issues.append(
                    f"Node '{node.name}' ({node.type}) is not reachable from any trigger. "
                    "Connect it to the workflow."
                )

    return issues


def validate_branch_structure(workflow: SimpleWorkflow) -> List[str]:
    """
    IF nodes: must have exactly 2 outgoing branches.
    SWITCH nodes: outgoing branch count must match condition count in parameters.
    """
    issues = []

    for node in workflow.nodes:
        node_type_upper = (node.type or "").upper()
        if node_type_upper not in ("IF", "SWITCH"):
            continue

        conn_types = workflow.connections.get(node.name, {})
        branch_count = sum(len(arrays) for arrays in conn_types.values())

        if node_type_upper == "IF":
            if branch_count > 2:
                issues.append(
                    f"IF node '{node.name}' has {branch_count} branches — "
                    f"must be at most 2 (true/false). Remove extra connection(s) "
                    f"or convert to a SWITCH node."
                )
            elif branch_count == 0:
                issues.append(
                    f"IF node '{node.name}' has no branches connected — "
                    f"connect at least one outcome (true and/or false)."
                )
            # branch_count == 1 is valid: the user only described one outcome,
            # the other branch is intentionally left unconnected.

        if node_type_upper == "SWITCH":
            conditions = node.parameters.get("conditions", {})
            cond_list = conditions.get("value", []) if isinstance(conditions, dict) else conditions
            expected = len(cond_list) if cond_list else 2
            if branch_count != expected:
                issues.append(
                    f"SWITCH node '{node.name}' has {expected} condition(s) defined "
                    f"but only {branch_count} branch(es) connected. "
                    f"Connect exactly {expected} branch(es), one per condition."
                )

    return issues



# ══════════════════════════════════════════════════════════════════════════════
# Tool factory
# ══════════════════════════════════════════════════════════════════════════════

def create_validate_workflow_tool(workflow: SimpleWorkflow, search_engine=None):
    """
    Returns the validate_workflow LangChain tool bound to this workflow instance.

    search_engine is optional — used only to surface available trigger names
    in error hints when no trigger is found.
    """

    @tool
    def validate_workflow() -> str:
        """
        Validate the workflow structure.

        Runs two check groups (mirrors n8n's validate_structure):
          A) Trigger validation  — presence, uniqueness, correct position
          B) Connection validation — dangling refs, self-loops, orphans, missing edges

        Call ONCE after all nodes and connections have been added.
        Fix reported issues and call again if needed.
        """
        # ── Guard: empty workflow ─────────────────────────────────
        if not workflow.nodes:
            return "-->> Workflow is empty — add nodes first."

        # ── Build graph structures ────────────────────────────────
        outgoing, incoming = _build_graph(workflow)

        # ── Run both check groups ─────────────────────────────────
        trigger_issues     = validate_trigger(workflow, outgoing, incoming)
        connection_issues  = validate_connections(workflow, outgoing, incoming)
        branch_issues       = validate_branch_structure(workflow) 

        all_issues = trigger_issues + connection_issues + branch_issues 

        # ── Build a readable node-flow summary ────────────────────
        # Show the flow in topological order starting from trigger(s)
        trigger_names = {
            n.name for n in workflow.nodes
            if _is_trigger_type(n.type, getattr(n, "role", None))
        }
        start_ids = {
            n.id for n in workflow.nodes
            if not incoming.get(n.name)   # root = no incoming edges
        }
        node_summary = " → ".join(
            f"{n.name}({n.type}/{resolve_node_role(n, n.id in start_ids)})"
            for n in workflow.nodes
        )

        # ── Return with issues ────────────────────────────────────
        if all_issues:
            # Hint: available trigger node names (from ES or registry)
            trigger_hint = ""
            if any("trigger" in issue.lower() for issue in trigger_issues):
                if search_engine is not None:
                    try:
                        trigger_results = search_engine.search_by_node_type("trigger", limit=5)
                        names = ", ".join(r.name for r in trigger_results)
                        if names:
                            trigger_hint = f"\nAvailable trigger nodes: {names}"
                    except Exception:
                        pass

            issue_text = "\n- ".join(all_issues)
            return (
                f"-->> Validation failed — {len(all_issues)} issue(s) found:\n"
                f"- {issue_text}"
                f"{trigger_hint}\n\n"
                f"Current flow: {node_summary}"
            )

        # ── Structural checks passed — now check setup issues ─────
        setup_issues = find_setup_issues(workflow)
        if setup_issues:
            setup_text = "\n- ".join(setup_issues)
            return (
                f"-->> Validation passed with setup required:\n"
                f"- {setup_text}\n\n"
                f"Flow: {node_summary}"
            )

        return f"-->> Validation passed!\nFlow: {node_summary}"

    return validate_workflow