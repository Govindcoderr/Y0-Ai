
# tools/connect_nodes.py
from langchain_core.tools import tool
from typing import Annotated
from ..types.workflow import WorkflowConnection

def create_connect_nodes_tool(workflow,search_engine=None):

    def _is_trigger_node(node) -> bool:
        """Check via search_engine if this node type is a trigger."""
        if search_engine is None:
            return False
        node_data = search_engine.get_node_raw(node.type) or {}
        type_list = node_data.get("nodeType", [])
        if isinstance(type_list, str):
            type_list = [type_list]
        type_list = [str(t).lower() for t in type_list]
        return "trigger" in type_list and "action" not in type_list

    def _connect(source_node, target_node, connection_type: str) -> str:
        src_name = source_node.name
        src_type = (source_node.type or "").upper()
        is_branching = src_type in ("IF", "SWITCH")

        if _is_trigger_node(target_node):
            return (
                f"❌ Cannot connect '{source_node.name}' → '{target_node.name}'. "
                f"'{target_node.name}' is a TRIGGER node and must be the FIRST node "
                f"in the workflow with no incoming connections. "
                f"A trigger cannot appear in the middle of a flow."
            )

        if src_name not in workflow.connections:
            workflow.connections[src_name] = {}
        if connection_type not in workflow.connections[src_name]:
            workflow.connections[src_name][connection_type] = []

        branches = workflow.connections[src_name][connection_type]

        if is_branching:
            for bi, branch in enumerate(branches):
                for conn in branch:
                    if conn.node == target_node.name:
                        return (
                            f"⚠ Already connected '{src_name}' → '{target_node.name}' "
                            f"on branch {bi} (skipped duplicate)"
                        )

            # ── IF: hard cap at 2 branches ───────────────────────────────────
            if src_type == "IF" and len(branches) >= 2:
                return (
                    f"❌ '{src_name}' is an IF node and already has 2 branches "
                    f"(true + false). Cannot add a 3rd branch for '{target_node.name}'. "
                    f"Use a SWITCH node for 3+ outcomes."
                )

            # ── SWITCH: cap at declared condition count ──────────────────────
            if src_type == "SWITCH":
                conditions = source_node.parameters.get("conditions", {})
                cond_list = conditions.get("value", []) if isinstance(conditions, dict) else conditions
                max_branches = len(cond_list) if cond_list else 2
                if len(branches) >= max_branches:
                    return (
                        f"❌ '{src_name}' is a SWITCH node with {max_branches} condition(s) defined "
                        f"in parameters, and already has {len(branches)} branch(es) connected. "
                        f"Cannot add '{target_node.name}' — update the SWITCH conditions first "
                        f"if you need more branches."
                    )

            branch_index = len(branches)
            branches.append(
                [WorkflowConnection(node=target_node.name, type=connection_type, index=0)]
            )
            branch_label = "true" if branch_index == 0 else (
                "false" if branch_index == 1 else f"branch-{branch_index}"
            )
            if src_type == "SWITCH":
                branch_label = f"condition-{branch_index}"
            return (
                f"✓ Connected '{src_name}' → '{target_node.name}' "
                f"({connection_type}, {branch_label})"
            )

        else:
            if not branches:
                branches.append([])
            branch = branches[0]
            for conn in branch:
                if conn.node == target_node.name:
                    return (
                        f"⚠ Already connected '{src_name}' → '{target_node.name}' "
                        f"(skipped duplicate)"
                    )
            branch.append(
                WorkflowConnection(node=target_node.name, type=connection_type, index=0)
            )
            return f"✓ Connected '{src_name}' → '{target_node.name}' ({connection_type})"

    @tool
    def connect_nodes_by_name(
        source_node_name: Annotated[str, "Exact name of the source node"],
        target_node_name: Annotated[str, "Exact name of the target node"],
        connection_type: Annotated[str, "Connection type — almost always 'main'"] = "main",
    ) -> str:
        """Connect two nodes by their exact names.

        IF nodes: exactly 2 branches allowed (1st call = true, 2nd call = false).
        SWITCH nodes: branches capped at the number of conditions defined in parameters.
        """
        source = workflow.get_node_by_name(source_node_name)
        target = workflow.get_node_by_name(target_node_name)

        if not source:
            return f"❌ Source node '{source_node_name}' not found.\n   Available: {[n.name for n in workflow.nodes]}"
        if not target:
            return f"❌ Target node '{target_node_name}' not found.\n   Available: {[n.name for n in workflow.nodes]}"
        if source.id == target.id:
            return f"❌ Cannot connect a node to itself: '{source_node_name}'"

        return _connect(source, target, connection_type)

    @tool
    def connect_nodes_by_id(
        source_node_id: Annotated[str, "UUID of the source node"],
        target_node_id: Annotated[str, "UUID of the target node"],
        connection_type: Annotated[str, "Connection type — almost always 'main'"] = "main",
    ) -> str:
        """Connect two nodes by their UUIDs. Same branching rules as connect_nodes_by_name."""
        source = workflow.get_node_by_id(source_node_id) or workflow.get_node_by_name(source_node_id)
        target = workflow.get_node_by_id(target_node_id) or workflow.get_node_by_name(target_node_id)

        if not source:
            return f"❌ Source node '{source_node_id}' not found.\n   Available: {[n.name for n in workflow.nodes]}"
        if not target:
            return f"❌ Target node '{target_node_id}' not found.\n   Available: {[n.name for n in workflow.nodes]}"
        if source.id == target.id:
            return "❌ Cannot connect a node to itself."

        return _connect(source, target, connection_type)

    return connect_nodes_by_name, connect_nodes_by_id