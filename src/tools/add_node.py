

# # tools/add_node.py
# # NOTE: LangGraph tools cannot directly mutate state.
# # The builder agent calls these tools and applies results back to state.
# # We pass the workflow object directly via closure.
# from langchain_core.tools import tool
# from typing import Annotated, Dict, Any, Optional
# from ..types.workflow import WorkflowNode, SimpleWorkflow
# import uuid


# def create_add_node_tool(workflow: SimpleWorkflow):
#     """
#     Create the add_node tool bound to a specific workflow instance.
#     The workflow object is mutated in place so state always reflects changes.
#     """

#     @tool
#     def add_node(
#         node_type: Annotated[str, "The node type name (e.g. 'workflow.httpRequest')"],
#         name: Annotated[str, "Descriptive name for the node"],
#         parameters: Annotated[Optional[Dict[str, Any]], "Node parameters"] = None,
#     ) -> str:
#         """Add a new node to the workflow.

#         Parameters:
#         - node_type: Full node type name (e.g., 'workflow.httpRequest')
#         - name: Descriptive name that explains what the node does
#         - parameters: Optional initial parameters
#         """
#         node_id = str(uuid.uuid4())

#         x_pos = 250 + len(workflow.nodes) * 280
#         y_pos = 300

#         new_node = WorkflowNode(
#             id=node_id,
#             name=name,
#             type=node_type,
#             type_version=1,
#             position=(x_pos, y_pos),
#             parameters=parameters or {},
#         )

#         workflow.add_node(new_node)

#         return f"Successfully added node '{name}' ({node_type}) with ID {node_id}"

#     return add_node



# # tools/add_node.py
# from langchain_core.tools import tool
# from typing import Annotated, Dict, Any, Optional
# from ..types.workflow import WorkflowNode, SimpleWorkflow
# import uuid


# def create_add_node_tool(workflow: SimpleWorkflow, search_engine=None):
#     """
#     Create the add_node tool bound to a specific workflow instance.

#     Args:
#         workflow: SimpleWorkflow instance to mutate in-place
#         search_engine: NodeSearchEngine used to auto-resolve unknown node types
#     """

#     @tool
#     def add_node(
#         node_type: Annotated[
#             str,
#             "The node type name. Must be from the available node list. "
#             "Call resolve_node_type first if unsure."
#         ],
#         name: Annotated[str, "Descriptive human-readable name for this node"],
#         parameters: Annotated[
#             Optional[Dict[str, Any]],
#             "Initial node parameters as a dict"
#         ] = None,
#     ) -> str:
#         """Add a new node to the workflow.

#         IMPORTANT: Only use node_type values that exist in the available node list.
#         If unsure, call resolve_node_type first to get the correct type.

#         Returns the node's UUID — save it if you want to use connect_nodes_by_id.
#         """
#         # Auto-resolve the node type if search_engine is available
#         resolved_type = node_type
#         resolution_note = ""
#         if search_engine is not None:
#             actual, explanation = search_engine.resolve_node_type(node_type)
#             if actual != node_type:
#                 resolution_note = f" [auto-resolved from '{node_type}': {explanation}]"
#             resolved_type = actual

#         node_id = str(uuid.uuid4())
#         x_pos = 250 + len(workflow.nodes) * 280
#         y_pos = 300

#         new_node = WorkflowNode(
#             id=node_id,
#             name=name,
#             type=resolved_type,
#             type_version=1,
#             position=(x_pos, y_pos),
#             parameters=parameters or {},
#         )

#         workflow.add_node(new_node)

#         return (
#             f"Successfully added node '{name}' "
#             f"(type={resolved_type}) "
#             f"with ID {node_id}"
#             f"{resolution_note}"
#         )

#     return add_node




# # tools/add_node.py
# from langchain_core.tools import tool
# from typing import Annotated, Dict, Any
# from ..types.workflow import WorkflowNode, SimpleWorkflow
# from ..engines.node_search_engine import NodeSearchEngine
# import uuid


# def create_add_node_tool(workflow: SimpleWorkflow, search_engine: NodeSearchEngine):

#     @tool
#     def add_node(
#         node_type: Annotated[str, "The node VALUE name from search results e.g. 'HTTP REQUEST', 'TELEGRAM', 'IF'"],
#         name:      Annotated[str, "Descriptive label for this node e.g. 'Fetch Weather Data'"],
#         role:       Annotated[str, "Node ka role: 'trigger' | 'action' | 'conditional'"], 
#         parameters: Annotated[Dict[str, Any], "Node parameters as key-value pairs"] = None,
#     ) -> str:
#         """
#         Add a node to the workflow.

#         IMPORTANT:
#         - node_type must be an EXACT value from search_nodes results (e.g. 'HTTP REQUEST', 'TELEGRAM')
#         - name is a human-readable label describing what THIS node does
#         - Always call search_nodes first to confirm the correct node_type

#         Node type categories:
#           Triggers:     MANUAL, SCHEDULE, WEBHOOK
#           Actions:      HTTP REQUEST, TELEGRAM, SLACK, WHATSAPP, SEND EMAIL, OPENAI, ...
#           Conditionals: IF, SWITCH, FILTER

#         Branching guide:
#         - Use IF only for one simple boolean split: true/false, yes/no, pass/fail.
#         - Use SWITCH for 3 or more branches.
#         - Use SWITCH also for 2 branches when both branches are explicit separate conditions
#           such as approved/rejected, high/low, email/sms, status/value based routing.
#         """
#         # Auto-resolve if LLM passes something other than exact name
#         resolved_type, reason = search_engine.resolve_node_type(node_type)

#         node_id = str(uuid.uuid4())
#         x_pos   = 250 + len(workflow.nodes) * 280
#         y_pos   = 300

#         # Merge provided parameters with node defaults from search engine
#         node_defaults = {}
#         details = search_engine.get_node_details(resolved_type)
#         if details and details.properties:
#             # properties in node_types.json are the default parameter dict (not a list here)
#             pass

#         new_node = WorkflowNode(
#             id=node_id,
#             name=name,
#             type=resolved_type,
#             type_version=1,
#             position=(x_pos, y_pos),
#             parameters=parameters or {},
#             role=role,   # ← ADD THIS
#         )

#         workflow.add_node(new_node)

#         note = ""
#         if resolved_type != node_type:
#             note = f" (auto-resolved from '{node_type}' via {reason})"

#         return (
#             f"✅ Added node '{name}'"
#             f"\n   type  = {resolved_type}{note}"
#             f"\n   id    = {node_id}"
#             f"\n   total nodes = {len(workflow.nodes)}"
#         )

#     return add_node



# backend/tools/add_node.py
#
# Role is fully registry-driven via _infer_output_type().
# LLM only provides: node_type, name, parameters.

from langchain_core.tools import tool
from typing import Annotated, Dict, Any
from ..types.workflow import (
    WorkflowNode,
    SimpleWorkflow,
    _infer_output_type,
    _node_has_actions,
)
from ..engines.node_search_engine import NodeSearchEngine
from ..utils.workflow_analysis import sanitize_generated_parameters
import uuid


def create_add_node_tool(workflow: SimpleWorkflow, search_engine: NodeSearchEngine):

    @tool
    def add_node(
        node_type: Annotated[
            str,
            "EXACT node type name from search_nodes results, e.g. 'HTTP REQUEST', 'TELEGRAM', 'IF'",
        ],
        name: Annotated[
            str,
            "Descriptive label for this node, e.g. 'Fetch Weather Data'. Must be unique in the workflow.",
        ],
        parameters: Annotated[
            Dict[str, Any],
            "Initial node parameters as key-value pairs. Pass {} if none needed.",
        ] = None,
    ) -> str:
        """
        Add a node to the workflow.

        Rules:
        - node_type MUST be an exact value from search_nodes results.
        - name must be unique within the workflow.
        - Always call search_nodes first to confirm the correct node_type.
        - Do NOT pass a 'role' field — it is auto-detected from the catalog.
        - After adding, call connect_nodes_by_name to wire the node into the flow.

        Node type categories (auto-detected):
          Triggers:     MANUAL, SCHEDULE TRIGGER, WEBHOOK, ...
          Actions:      HTTP REQUEST, TELEGRAM, SLACK, GMAIL, OPENAI, ...
          Conditionals: IF, SWITCH, FILTER
        """
        # ── Guard: duplicate name check ────────────────────────────────────────
        existing_names = [n.name for n in workflow.nodes]
        if name in existing_names:
            return (
                f"❌ A node named '{name}' already exists in the workflow.\n"
                f"   Use a different name, or call update_parameters to modify it.\n"
                f"   Existing nodes: {existing_names}"
            )

        # ── 1. Resolve node_type (fuzzy fallback if needed) ────────────────────
        resolved_type, reason = search_engine.resolve_node_type(node_type)

        # ── 2. Infer role from registry ────────────────────────────────────────
        # Hybrid nodes (can trigger OR act) should act as actions when downstream.
        inferred_role = _infer_output_type(resolved_type)
        
        if workflow.nodes and inferred_role == "trigger" and not _node_has_actions(resolved_type):
            return (
                f"❌ '{name}' ({resolved_type}) is a TRIGGER-only node, but the workflow "
                f"already has {len(workflow.nodes)} node(s). A trigger must be the FIRST "
                f"node in the workflow. If you need this trigger, it must be added before "
                f"any other nodes, or removed and re-added at the start."
            )


        if workflow.nodes and inferred_role == "trigger" and _node_has_actions(resolved_type):
            inferred_role = "action"

        from ..types.workflow import get_properties_for_role
        relevant_properties = get_properties_for_role(resolved_type, inferred_role)

        schema_defaults: Dict[str, Any] = {}
        for field in relevant_properties:
            if not isinstance(field, dict) or not field.get("name"):
                continue
            if (field.get("displayOptions") or {}).get("show"):
                continue  # gated field — defer to Configurator
            if str(field.get("type", "")).lower() in ("authentication", "credentials"):
                continue  # never auto-fill credentials

            default = field.get("default")
            if default in (None, ""):
                continue

            ftype = str(field.get("type", "")).lower()
            if ftype == "boolean" and isinstance(default, str):
                default = default.lower() in ("true", "1", "yes")

            # First occurrence wins if the same name repeats across branches
            schema_defaults.setdefault(field["name"], default)

        # User-supplied parameters always win over schema defaults
        merged_parameters = {**schema_defaults, **(parameters or {})}

        # ── 3. Calculate canvas position ───────────────────────────────────────
        # Spread nodes horizontally; branch vertically for non-linear flows.
        node_count = len(workflow.nodes)
        x_pos = 250 + node_count * 280
        # Give triggers a fixed Y, conditionals a slight offset, actions center
        if inferred_role == "trigger":
            y_pos = 300
        elif inferred_role in ("conditional", "transformation"):
            y_pos = 300
        else:
            # Spread actions slightly if many nodes already placed
            y_pos = 300 + (node_count % 3) * 0  # keep flat for now; layout computed at output time

        # ── 4. Build and append node ───────────────────────────────────────────
        node_id = str(uuid.uuid4())
        new_node = WorkflowNode(
            id=node_id,
            name=name,
            type=resolved_type,
            type_version=1,
            position=(x_pos, y_pos),
            parameters=sanitize_generated_parameters(resolved_type, merged_parameters),
            role=inferred_role,
        )
        workflow.add_node(new_node)

        # ── 5. Build response ──────────────────────────────────────────────────
        resolution_note = ""
        if resolved_type != node_type:
            resolution_note = f"\n   resolved from '{node_type}' via {reason}"

        return (
            f"✓ Added node '{name}'"
            f"\n   type  = {resolved_type}{resolution_note}"
            f"\n   role  = {inferred_role}  (auto-detected)"
            f"\n   id    = {node_id}"
            f"\n   total nodes = {len(workflow.nodes)}"
            f"\n   → Now call connect_nodes_by_name to wire this node into the flow."
        )

    return add_node
