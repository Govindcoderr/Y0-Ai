# # tools/connect_nodes.py
# from langchain_core.tools import tool
# from typing import Annotated
# from ..types.workflow import WorkflowConnection, SimpleWorkflow


# def create_connect_nodes_tool(workflow: SimpleWorkflow):
#     """
#     Create the connect_nodes tool bound to a specific workflow instance.
#     """

#     @tool
#     def connect_nodes(
#         source_node_id: Annotated[str, "ID of the source node"],
#         target_node_id: Annotated[str, "ID of the target node"],
#         connection_type: Annotated[str, "Connection type (usually 'main')"] = "main",
#     ) -> str:
#         """Connect two nodes in the workflow.

#         Parameters:
#         - source_node_id: UUID of the node that produces output
#         - target_node_id: UUID of the node that receives input
#         - connection_type: Type of connection (usually 'main')
#         """
#         source_node = workflow.get_node_by_id(source_node_id)
#         target_node = workflow.get_node_by_id(target_node_id)

#         if not source_node:
#             # Try finding by name as fallback
#             source_node = workflow.get_node_by_name(source_node_id)
#         if not target_node:
#             target_node = workflow.get_node_by_name(target_node_id)

#         if not source_node:
#             return f"Error: Source node '{source_node_id}' not found"
#         if not target_node:
#             return f"Error: Target node '{target_node_id}' not found"

#         if source_node.name not in workflow.connections:
#             workflow.connections[source_node.name] = {}

#         if connection_type not in workflow.connections[source_node.name]:
#             workflow.connections[source_node.name][connection_type] = [[]]

#         connection = WorkflowConnection(
#             node=target_node.name,
#             type=connection_type,
#             index=0,
#         )

#         workflow.connections[source_node.name][connection_type][0].append(connection)

#         return f"Connected '{source_node.name}' → '{target_node.name}' ({connection_type})"

#     return connect_nodes


# # tools/connect_nodes.py
# from langchain_core.tools import tool
# from typing import Annotated
# from ..types.workflow import WorkflowConnection


# def create_connect_nodes_tool(workflow):
#     """
#     Create connection tools bound to a specific workflow instance.
#     Returns TWO tools: connect by ID and connect by name.
#     """

#     @tool
#     def connect_nodes_by_name(
#         source_node_name: Annotated[str, "Exact name of the source node (the one sending data)"],
#         target_node_name: Annotated[str, "Exact name of the target node (the one receiving data)"],
#         connection_type: Annotated[str, "Connection type, almost always 'main'"] = "main",
#     ) -> str:
#         """Connect two nodes by their names. Use this after add_node to link nodes together.

#         IMPORTANT: Call this for every consecutive pair of nodes to build the workflow chain.
#         Example: if you added NodeA, NodeB, NodeC - call this twice:
#           connect_nodes_by_name("NodeA", "NodeB")
#           connect_nodes_by_name("NodeB", "NodeC")
#         """
#         source_node = workflow.get_node_by_name(source_node_name)
#         target_node = workflow.get_node_by_name(target_node_name)

#         if not source_node:
#             available = [n.name for n in workflow.nodes]
#             return f"Error: Source node '{source_node_name}' not found. Available nodes: {available}"
#         if not target_node:
#             available = [n.name for n in workflow.nodes]
#             return f"Error: Target node '{target_node_name}' not found. Available nodes: {available}"

#         if source_node.name not in workflow.connections:
#             workflow.connections[source_node.name] = {}

#         if connection_type not in workflow.connections[source_node.name]:
#             workflow.connections[source_node.name][connection_type] = [[]]

#         connection = WorkflowConnection(
#             node=target_node.name,
#             type=connection_type,
#             index=0,
#         )
#         workflow.connections[source_node.name][connection_type][0].append(connection)

#         return f"✓ Connected '{source_node.name}' → '{target_node.name}' ({connection_type})"

#     @tool
#     def connect_nodes_by_id(
#         source_node_id: Annotated[str, "UUID of the source node (from add_node response)"],
#         target_node_id: Annotated[str, "UUID of the target node (from add_node response)"],
#         connection_type: Annotated[str, "Connection type, almost always 'main'"] = "main",
#     ) -> str:
#         """Connect two nodes by their UUIDs returned from add_node."""
#         source_node = workflow.get_node_by_id(source_node_id)
#         target_node = workflow.get_node_by_id(target_node_id)

#         if not source_node:
#             source_node = workflow.get_node_by_name(source_node_id)
#         if not target_node:
#             target_node = workflow.get_node_by_name(target_node_id)

#         if not source_node:
#             available = [n.name for n in workflow.nodes]
#             return f"Error: Source node '{source_node_id}' not found. Available nodes: {available}"
#         if not target_node:
#             available = [n.name for n in workflow.nodes]
#             return f"Error: Target node '{target_node_id}' not found. Available nodes: {available}"

#         if source_node.name not in workflow.connections:
#             workflow.connections[source_node.name] = {}

#         if connection_type not in workflow.connections[source_node.name]:
#             workflow.connections[source_node.name][connection_type] = [[]]

#         connection = WorkflowConnection(
#             node=target_node.name,
#             type=connection_type,
#             index=0,
#         )
#         workflow.connections[source_node.name][connection_type][0].append(connection)

#         return f"✓ Connected '{source_node.name}' → '{target_node.name}' ({connection_type})"

#     return connect_nodes_by_name, connect_nodes_by_id 









# # tools/connect_nodes.py
# from langchain_core.tools import tool
# from typing import Annotated
# from ..types.workflow import WorkflowConnection


# def create_connect_nodes_tool(workflow):

#     def _connect(source_node, target_node, connection_type: str) -> str:
#         """
#         Core connection logic shared by both tools.

#         Branch assignment rules:
#         - For IF / SWITCH nodes: each NEW target gets its own branch slot
#           (first call → branch 0, second call → branch 1, etc.)
#         - For all other nodes: all targets share branch 0 (standard chain)
#         - Duplicate connections (same source → same target on same branch) are rejected
#         """
#         src_name = source_node.name
#         src_type = (source_node.type or "").upper()
#         is_conditional = src_type in ("IF", "SWITCH")

#         # Initialise connection map for this source
#         if src_name not in workflow.connections:
#             workflow.connections[src_name] = {}
#         if connection_type not in workflow.connections[src_name]:
#             workflow.connections[src_name][connection_type] = []

#         branches = workflow.connections[src_name][connection_type]

#         if is_conditional:
#             # Each call to connect from a conditional node = new branch
#             # Check if target already exists in any branch (duplicate guard)
#             for branch in branches:
#                 for conn in branch:
#                     if conn.node == target_node.name:
#                         return (
#                             f"⚠ Already connected '{src_name}' → '{target_node.name}' "
#                             f"(skipped duplicate)"
#                         )
#             # Add a new branch slot for this target
#             branch_index = len(branches)
#             branches.append([WorkflowConnection(node=target_node.name, type=connection_type, index=0)])
#         else:
#             # Standard node: single branch 0, append target
#             if not branches:
#                 branches.append([])
#             branch = branches[0]
#             # Duplicate guard
#             for conn in branch:
#                 if conn.node == target_node.name:
#                     return (
#                         f"⚠ Already connected '{src_name}' → '{target_node.name}' "
#                         f"(skipped duplicate)"
#                     )
#             branch.append(WorkflowConnection(node=target_node.name, type=connection_type, index=0))
#             branch_index = 0

#         return (
#             f"✓ Connected '{src_name}' → '{target_node.name}' "
#             f"({connection_type}, branch {branch_index})"
#         )

#     @tool
#     def connect_nodes_by_name(
#         source_node_name: Annotated[str, "Exact name of the source node (the one sending data)"],
#         target_node_name: Annotated[str, "Exact name of the target node (the one receiving data)"],
#         connection_type: Annotated[str, "Connection type, almost always 'main'"] = "main",
#     ) -> str:
#         """Connect two nodes by their names. Use this after add_node to link nodes together.

#         IMPORTANT: Call this for each required edge in the workflow.
#         Example: if you added NodeA, NodeB, NodeC in a chain, call this twice:
#         For IF nodes: first call = true branch, second call = false branch.
#         For SWITCH nodes: Nth call = branch N (matches condition order).
#         For all other nodes: connects in a straight chain.

#         IMPORTANT: Call this for every consecutive pair of nodes to build the workflow chain.
#         Example: if you added NodeA, NodeB, NodeC - call this twice:
#           connect_nodes_by_name("NodeA", "NodeB")
#           connect_nodes_by_name("NodeB", "NodeC")
#         For fan-out, call it once per downstream target from the same source.
#         """
#         source_node = workflow.get_node_by_name(source_node_name)
#         target_node = workflow.get_node_by_name(target_node_name)

#         if not source_node:
#             available = [n.name for n in workflow.nodes]
#             return f"Error: Source node '{source_node_name}' not found. Available nodes: {available}"
#         if not target_node:
#             available = [n.name for n in workflow.nodes]
#             return f"Error: Target node '{target_node_name}' not found. Available nodes: {available}"

#         return _connect(source_node, target_node, connection_type)

#     @tool
#     def connect_nodes_by_id(
#         source_node_id: Annotated[str, "UUID of the source node (from add_node response)"],
#         target_node_id: Annotated[str, "UUID of the target node (from add_node response)"],
#         connection_type: Annotated[str, "Connection type, almost always 'main'"] = "main",
#     ) -> str:
#         """Connect two nodes by their UUIDs returned from add_node."""
#         source_node = workflow.get_node_by_id(source_node_id) or workflow.get_node_by_name(source_node_id)
#         target_node = workflow.get_node_by_id(target_node_id) or workflow.get_node_by_name(target_node_id)

#         if not source_node:
#             available = [n.name for n in workflow.nodes]
#             return f"Error: Source node '{source_node_id}' not found. Available nodes: {available}"
#         if not target_node:
#             available = [n.name for n in workflow.nodes]
#             return f"Error: Target node '{target_node_id}' not found. Available nodes: {available}"

#         return _connect(source_node, target_node, connection_type)

#     return connect_nodes_by_name, connect_nodes_by_id





# tools/connect_nodes.py
from langchain_core.tools import tool
from typing import Annotated
from ..types.workflow import WorkflowConnection


def create_connect_nodes_tool(workflow):
    """
    Returns two tools: connect_nodes_by_name and connect_nodes_by_id.

    Branch assignment rules (shared by both tools):
      - IF / SWITCH source nodes: each call creates a NEW branch slot.
        First call  → branch 0 (true / condition 0)
        Second call → branch 1 (false / condition 1)
        Nth call    → branch N-1
      - All other source nodes: all targets share branch 0 (linear chain).
      - Duplicate connections (same source → same target) are rejected.
    """

    def _connect(source_node, target_node, connection_type: str) -> str:
        src_name = source_node.name
        src_type = (source_node.type or "").upper()
        is_branching = src_type in ("IF", "SWITCH")

        # Initialise connection map
        if src_name not in workflow.connections:
            workflow.connections[src_name] = {}
        if connection_type not in workflow.connections[src_name]:
            workflow.connections[src_name][connection_type] = []

        branches = workflow.connections[src_name][connection_type]

        if is_branching:
            # ── IF / SWITCH: new branch per call ──────────────────────────────
            # Duplicate guard: target already in any branch?
            for bi, branch in enumerate(branches):
                for conn in branch:
                    if conn.node == target_node.name:
                        return (
                            f"⚠ Already connected '{src_name}' → '{target_node.name}' "
                            f"on branch {bi} (skipped duplicate)"
                        )
            # Assign next branch slot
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
            # ── Standard node: all targets on branch 0 ─────────────────────────
            if not branches:
                branches.append([])
            branch = branches[0]

            # Duplicate guard
            for conn in branch:
                if conn.node == target_node.name:
                    return (
                        f"⚠ Already connected '{src_name}' → '{target_node.name}' "
                        f"(skipped duplicate)"
                    )

            branch.append(
                WorkflowConnection(node=target_node.name, type=connection_type, index=0)
            )
            return (
                f"✓ Connected '{src_name}' → '{target_node.name}' ({connection_type})"
            )

    @tool
    def connect_nodes_by_name(
        source_node_name: Annotated[
            str, "Exact name of the source node (the one sending data)"
        ],
        target_node_name: Annotated[
            str, "Exact name of the target node (the one receiving data)"
        ],
        connection_type: Annotated[
            str, "Connection type — almost always 'main'"
        ] = "main",
    ) -> str:
        """Connect two nodes by their exact names.

        Call ONCE per edge. For branching nodes:
          IF   : 1st call = true branch, 2nd call = false branch
          SWITCH: Nth call = branch N-1 (matches condition array order)

        Examples:
          connect_nodes_by_name("Schedule Trigger", "Fetch Data")
          connect_nodes_by_name("Check Status", "Send Success Email")   ← true
          connect_nodes_by_name("Check Status", "Send Failure Alert")   ← false

        For fan-out (one source → multiple targets), call once per target:
          connect_nodes_by_name("HTTP Response", "Save to DB")
          connect_nodes_by_name("HTTP Response", "Notify Slack")
        """
        source = workflow.get_node_by_name(source_node_name)
        target = workflow.get_node_by_name(target_node_name)

        if not source:
            available = [n.name for n in workflow.nodes]
            return (
                f"❌ Source node '{source_node_name}' not found.\n"
                f"   Available: {available}"
            )
        if not target:
            available = [n.name for n in workflow.nodes]
            return (
                f"❌ Target node '{target_node_name}' not found.\n"
                f"   Available: {available}"
            )
        if source.id == target.id:
            return f"❌ Cannot connect a node to itself: '{source_node_name}'"

        return _connect(source, target, connection_type)

    @tool
    def connect_nodes_by_id(
        source_node_id: Annotated[
            str, "UUID of the source node (from add_node response)"
        ],
        target_node_id: Annotated[
            str, "UUID of the target node (from add_node response)"
        ],
        connection_type: Annotated[
            str, "Connection type — almost always 'main'"
        ] = "main",
    ) -> str:
        """Connect two nodes by their UUIDs returned from add_node.

        Use this as an alternative to connect_nodes_by_name when you have the IDs handy.
        Same branching rules apply as connect_nodes_by_name.
        """
        source = (
            workflow.get_node_by_id(source_node_id)
            or workflow.get_node_by_name(source_node_id)
        )
        target = (
            workflow.get_node_by_id(target_node_id)
            or workflow.get_node_by_name(target_node_id)
        )

        if not source:
            available = [n.name for n in workflow.nodes]
            return (
                f"❌ Source node '{source_node_id}' not found.\n"
                f"   Available: {available}"
            )
        if not target:
            available = [n.name for n in workflow.nodes]
            return (
                f"❌ Target node '{target_node_id}' not found.\n"
                f"   Available: {available}"
            )
        if source.id == target.id:
            return f"❌ Cannot connect a node to itself."

        return _connect(source, target, connection_type)

    return connect_nodes_by_name, connect_nodes_by_id