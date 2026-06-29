# from langchain_core.tools import tool
# from typing import Annotated


# def create_remove_node_tool(workflow):
#     @tool
#     def remove_node(
#         node_name: Annotated[str, "Exact node name to remove. You may also pass the node ID."],
#         reconnect: Annotated[bool, "Reconnect upstream nodes to downstream nodes after removal."] = True,
#     ) -> str:
#         """Remove a node from the workflow and optionally reconnect the remaining graph."""
#         node = workflow.get_node_by_name(node_name) or workflow.get_node_by_id(node_name)
#         if not node:
#             available = [n.name for n in workflow.nodes]
#             return f"Node '{node_name}' not found. Available nodes: {available}"

#         outgoing = workflow.connections.pop(node.name, {})
#         outgoing_targets = []
#         for connection_type, conn_arrays in outgoing.items():
#             for branch_index, conn_array in enumerate(conn_arrays):
#                 outgoing_targets.append((connection_type, branch_index, list(conn_array)))

#         incoming_refs = []
#         for source_name, conn_types in list(workflow.connections.items()):
#             for connection_type, conn_arrays in list(conn_types.items()):
#                 for branch_index, conn_array in enumerate(conn_arrays):
#                     kept = []
#                     removed_here = False
#                     for conn in conn_array:
#                         if conn.node == node.name:
#                             removed_here = True
#                         else:
#                             kept.append(conn)
#                     if removed_here:
#                         incoming_refs.append(source_name)
#                         workflow.connections[source_name][connection_type][branch_index] = kept

#         workflow.nodes = [existing for existing in workflow.nodes if existing.id != node.id]

#         if reconnect:
#             for source_name in incoming_refs:
#                 for connection_type, branch_index, targets in outgoing_targets:
#                     workflow.connections.setdefault(source_name, {})
#                     workflow.connections[source_name].setdefault(connection_type, [])
#                     while len(workflow.connections[source_name][connection_type]) <= branch_index:
#                         workflow.connections[source_name][connection_type].append([])

#                     existing_targets = {
#                         conn.node for conn in workflow.connections[source_name][connection_type][branch_index]
#                     }
#                     for conn in targets:
#                         if conn.node == source_name or conn.node in existing_targets:
#                             continue
#                         workflow.connections[source_name][connection_type][branch_index].append(conn)

#         for source_name in list(workflow.connections.keys()):
#             cleaned_types = {}
#             for connection_type, conn_arrays in workflow.connections[source_name].items():
#                 if any(conn_arrays):
#                     cleaned_types[connection_type] = conn_arrays
#             if cleaned_types:
#                 workflow.connections[source_name] = cleaned_types
#             else:
#                 workflow.connections.pop(source_name, None)

#         return f"Removed node '{node.name}' ({node.type}). Reconnect applied: {reconnect}"

#     return remove_node
 





from langchain_core.tools import tool
from typing import Annotated


def create_remove_node_tool(workflow):

    @tool
    def remove_node(
        node_name: Annotated[str, "Exact node name to remove. You may also pass the node ID."],
        reconnect: Annotated[bool, "Reconnect upstream nodes to downstream nodes after removal."] = True,
    ) -> str:
        """
        Remove a node from the workflow and optionally reconnect the remaining graph.

        When reconnect=True (default), upstream nodes are automatically wired to the
        removed node's downstream targets, preserving flow continuity.

        After removal, check validate_workflow to confirm the flow is still valid.
        """
        node = workflow.get_node_by_name(node_name) or workflow.get_node_by_id(node_name)
        if not node:
            available = [n.name for n in workflow.nodes]
            return (
                f"❌ Node '{node_name}' not found.\n"
                f"   Available nodes: {available}"
            )

        # ── 1. Capture outgoing connections before removing ───────────────────
        # outgoing_targets: list of (connection_type, branch_index, [WorkflowConnection])
        outgoing = workflow.connections.pop(node.name, {})
        outgoing_targets = []
        for connection_type, conn_arrays in outgoing.items():
            for branch_index, conn_array in enumerate(conn_arrays):
                if conn_array:  # only keep non-empty branches
                    outgoing_targets.append((connection_type, branch_index, list(conn_array)))

        # ── 2. Remove all references to this node from incoming connections ───
        incoming_sources = []  # sources that pointed to the removed node
        for source_name, conn_types in list(workflow.connections.items()):
            for connection_type, conn_arrays in list(conn_types.items()):
                for branch_index, conn_array in enumerate(conn_arrays):
                    new_array = [c for c in conn_array if c.node != node.name]
                    if len(new_array) != len(conn_array):
                        # This source had an edge to the removed node
                        if source_name not in incoming_sources:
                            incoming_sources.append(source_name)
                        workflow.connections[source_name][connection_type][branch_index] = new_array

        # ── 3. Remove the node itself ──────────────────────────────────────────
        workflow.nodes = [n for n in workflow.nodes if n.id != node.id]

        # ── 4. Reconnect: upstream sources → removed node's downstream targets ─
        reconnect_log = []
        if reconnect and incoming_sources and outgoing_targets:
            from ..types.workflow import WorkflowConnection
            for source_name in incoming_sources:
                for connection_type, _branch_index, targets in outgoing_targets:
                    workflow.connections.setdefault(source_name, {})
                    workflow.connections[source_name].setdefault(connection_type, [[]])
                    branch = workflow.connections[source_name][connection_type][0]
                    existing_targets = {c.node for c in branch}
                    for conn in targets:
                        # Skip self-loops and duplicates
                        if conn.node == source_name or conn.node in existing_targets:
                            continue
                        branch.append(
                            WorkflowConnection(node=conn.node, type=connection_type, index=0)
                        )
                        existing_targets.add(conn.node)
                        reconnect_log.append(f"'{source_name}' → '{conn.node}'")

        # ── 5. Clean up empty connection structures ───────────────────────────
        for source_name in list(workflow.connections.keys()):
            cleaned_types = {}
            for connection_type, conn_arrays in workflow.connections[source_name].items():
                # Keep only branches that have at least one connection
                non_empty = [arr for arr in conn_arrays if arr]
                if non_empty:
                    cleaned_types[connection_type] = non_empty
            if cleaned_types:
                workflow.connections[source_name] = cleaned_types
            else:
                del workflow.connections[source_name]

        # ── 6. Build response ─────────────────────────────────────────────────
        lines = [f"✓ Removed node '{node.name}' ({node.type})"]
        if reconnect_log:
            lines.append("  Auto-reconnected:")
            for r in reconnect_log:
                lines.append(f"    {r}")
        elif reconnect and incoming_sources and not outgoing_targets:
            lines.append("  No downstream targets to reconnect to (node was terminal).")
        elif not reconnect:
            lines.append("  Reconnect skipped (reconnect=False). You may need to re-wire manually.")

        remaining = [n.name for n in workflow.nodes]
        lines.append(f"  Remaining nodes: {remaining}")
        return "\n".join(lines)

    return remove_node