# backend/types/workflow.py
from collections import deque
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, field
from ..utils.config import Config
from ..utils.workflow_analysis import is_schema_example_default

# ── Ab poora registry memory mein nahi — ES search engine ka reference rakhte hain ──
_SEARCH_ENGINE = None


def register_node_types(search_engine) -> None:
    """
    search_engine (NodeSearchEngine instance) ko global store karo.
    Har node ka data ab yahi engine ES se fetch karega — koi local copy nahi.
    """
    global _SEARCH_ENGINE
    _SEARCH_ENGINE = search_engine



def _get_node_data(node_type: str) -> Dict[str, Any]:
    """Single node ka raw data ES se fetch karo — pehle ye _NODE_REGISTRY.get() karta tha."""
    if _SEARCH_ENGINE is None:
        return {}
    return _SEARCH_ENGINE.get_node_raw(node_type)


def _node_has_actions(node_type: str) -> bool:
    """Check karo ki node ke nodeType list mein 'action' hai, ya raw 'actions' array populated hai."""
    node_data = _get_node_data(node_type) or {}
    type_list = node_data.get("nodeType", [])
    if isinstance(type_list, str):
        type_list = [type_list]
    type_list = [str(t).lower() for t in type_list]
    return "action" in type_list or bool(node_data.get("actions"))


def _node_has_triggers(node_type: str) -> bool:
    """Check karo ki node ke nodeType list mein 'trigger' hai, ya raw 'triggers' array populated hai."""
    node_data = _get_node_data(node_type) or {}
    type_list = node_data.get("nodeType", [])
    if isinstance(type_list, str):
        type_list = [type_list]
    type_list = [str(t).lower() for t in type_list]
    return "trigger" in type_list or bool(node_data.get("triggers"))


def _node_has_conditionals(node_type: str) -> bool:
    """Check karo ki node ke nodeType list mein 'conditional' hai, ya raw 'conditional' array populated hai."""
    node_data = _get_node_data(node_type) or {}
    type_list = node_data.get("nodeType", [])
    if isinstance(type_list, str):
        type_list = [type_list]
    type_list = [str(t).lower() for t in type_list]
    return "conditional" in type_list or bool(node_data.get("conditional"))


def _node_has_transformations(node_type: str) -> bool:
    """Check karo ki node ke nodeType list mein 'transformation' hai, ya raw 'transformation' array populated hai."""
    node_data = _get_node_data(node_type) or {}
    type_list = node_data.get("nodeType", [])
    if isinstance(type_list, str):
        type_list = [type_list]
    type_list = [str(t).lower() for t in type_list]
    return "transformation" in type_list or bool(node_data.get("transformation"))



def _infer_output_type(node_type: str) -> str:
    """
    Decide the EXECUTION role for a node when it's NOT the start node.
    A node can have multiple capabilities (e.g. ["action", "trigger"]) from ES,
    but resolves to exactly ONE role here based on priority.

    Priority: conditional > transformation > action > trigger
    """
    node_data = _get_node_data(node_type)
    if not node_data:
        return "action"

    type_list = node_data.get("nodeType", ["action"])
    if isinstance(type_list, str):
        type_list = [type_list]
    type_list = [str(t).lower() for t in type_list]

    if "conditional" in type_list:
        return "conditional"
    if "transformation" in type_list:
        return "transformation"
    if "action" in type_list:
        return "action"
    if "trigger" in type_list:
        return "trigger"

    return "action"


def resolve_node_role(node: "WorkflowNode", is_start_node: bool) -> str:
    registry_type = _infer_output_type(node.type)

    # Non-start nodes can NEVER be a trigger regardless of registry.
    # Position in the workflow always wins.
    if not is_start_node:
        if registry_type == "conditional" or node.role == "conditional":
            return "conditional"
        if registry_type == "transformation" or node.role == "transformation":
            return "transformation"
        return "action"

    # ── Start node ────────────────────────────────────────────────
    # If the node has ANY trigger capability, treat it as a trigger
    # when placed first. This covers hybrid nodes like GMAIL, SLACK,
    # MICROSOFT TEAMS etc. that have both actions[] and triggers[].
    if _node_has_triggers(node.type):
        return "trigger"

    # Pure action/conditional/transformation start nodes keep their type.
    if registry_type in ("trigger", "action", "conditional", "transformation"):
        return registry_type

    # LLM-assigned role as last resort.
    if node.role in ("trigger", "action", "conditional", "transformation"):
        return node.role

    return "action"


def _infer_operation(node_type: str, out_type: str) -> str:
    node_data = _get_node_data(node_type)
    if node_data:
        all_fields = (
            node_data.get("actions", []) +
            node_data.get("triggers", []) +
            node_data.get("conditional", []) +
            node_data.get("transformation", []) +
            node_data.get("properties", [])
        )
        for f in all_fields:
            if isinstance(f, dict) and f.get("name") == "operation":
                default_val = f.get("default", "")
                if default_val:
                    return str(default_val)
    return "1" if out_type == "trigger" else "3"


def _extract_defaults(node_type: str) -> Dict[str, Any]:
    node_data       = _get_node_data(node_type)
    normalized_type = (node_type or "").upper()

    if normalized_type == "SWITCH":
        return {
            "mode": {"mode": "fixed", "value": "rules"},
            "conditions": {
                "mode": "fixed",
                "value": [{"value1": None, "operator": None, "value2": None}]
            },
            "rename_output": False,
            "convert_types": False
        }

    if normalized_type == "IF":
        return {
            "conditions": {
                "mode": "rules",
                "value": [
                    {
                        "value1": None,
                        "operator": "exits",
                        "Value2": None,
                        "operation": "and"
                    }
                ],
            },
        }

    if not node_data:
        return {}

    all_fields = (
        node_data.get("actions", []) +
        node_data.get("triggers", []) +
        node_data.get("conditional", []) +
        node_data.get("transformation", []) +
        node_data.get("properties", [])
    )

    defaults = {}
    for f in all_fields:
        if not isinstance(f, dict):
            continue
        name = f.get("name", "").strip()
        if not name:
            continue
        if f.get("type") in ("authentication", "baseSelector"):
            continue
        # Skip any field gated behind a sibling condition — only the
        # Configurator (which resolves branches in dependency order) is
        # allowed to populate these.
        if (f.get("displayOptions") or {}).get("show"):
            continue
        # Skip nested repeating groups here too — Configurator's
        # resolve_schema() handles these recursively and correctly.
        if f.get("type") == "array" and isinstance(f.get("fields"), list) and f["fields"]:
            continue
        default_val = f.get("default")
        if default_val is None or default_val == "":
            continue
        if is_schema_example_default(name, default_val):
            continue
        if isinstance(default_val, str):
            if default_val.lower() == "true":
                default_val = True
            elif default_val.lower() == "false":
                default_val = False
        defaults[name] = default_val

    return defaults


# ── SWITCH output-count helper ────────────────────────────────────

def _count_switch_outputs(parameters: Dict[str, Any]) -> int:
    """
    Derive the number of output branches from SWITCH parameters.

    Priority:
      1. expression mode → number_of_outputs field
      2. rules mode      → length of conditions array
      3. fallback        → 2
    """
    mode = parameters.get("mode", "rules")
    # conditions is now a dict with a "value" list
    conditions = parameters.get("conditions", {})
    if isinstance(conditions, dict):
        conditions = conditions.get("value", [])

    if mode == "expression":
        return max(2, int(parameters.get("number_of_outputs", 2)))

    if isinstance(conditions, list) and conditions:
        return max(2, len(conditions))

    return 2


def _build_switch_geometry(
    node_id:      str,
    output_count: int,
    is_trigger:   bool,
) -> Tuple[Dict[str, int], Dict[str, Any]]:
    """Build SWITCH node geometry with one source handle per output branch."""
    spacing  = 32
    height   = max(80, 40 + output_count * spacing)
    center_y = height / 2 - 3
    start_y  = center_y - (output_count - 1) * spacing / 2

    source_handles = [
        {
            "id":       f"{i}",
            "type":     "source",
            "nodeId":   node_id,
            "position": "right",
            "x":        256.171875,
            "y":        max(8.0, start_y + i * spacing),
            "width":    6,
            "height":   6,
        }
        for i in range(output_count)
    ]

    target_handles = None if is_trigger else [
        {
            "id":       "in",
            "type":     "target",
            "nodeId":   node_id,
            "position": "left",
            "x":        -2.1614990234375,
            "y":        center_y,
            "width":    6,
            "height":   6,
        }
    ]

    return {"width": 260, "height": height}, {"source": source_handles, "target": target_handles}


# ── Geometry dispatcher ───────────────────────────────────────────

def _build_node_geometry(
    node_id:        str,
    node_type:      str,
    out_type:       str,
    source_handles: Optional[List[str]] = None,
    parameters:     Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, int], Dict[str, Any]]:
    is_trigger      = (out_type == "trigger")
    normalized_type = (node_type or "").upper()

    # ── IF ────────────────────────────────────────────────────────
    if normalized_type == "IF":
        dimensions    = {"width": 260, "height": 80}
        handle_bounds = {
            "source": [
                {
                    "id": "true", "type": "source", "nodeId": node_id,
                    "position": "right", "x": 256.171875, "y": 17.513015747070312,
                    "width": 6, "height": 6,
                },
                {
                    "id": "false", "type": "source", "nodeId": node_id,
                    "position": "right", "x": 256.1771240234375, "y": 56.80000305175781,
                    "width": 6, "height": 6,
                },
            ],
            "target": None if is_trigger else [
                {
                    "id": "in", "type": "target", "nodeId": node_id,
                    "position": "left", "x": -2.1614990234375, "y": 37.00520324707031,
                    "width": 6, "height": 6,
                }
            ],
        }
        return dimensions, handle_bounds

    # ── SWITCH ────────────────────────────────────────────────────
    if normalized_type == "SWITCH":
        output_count = _count_switch_outputs(parameters or {})
        # If the caller already knows the handles list, use whichever is bigger
        if source_handles:
            output_count = max(output_count, len(source_handles))
        return _build_switch_geometry(node_id, output_count, is_trigger)

    # ── Standard action / trigger ─────────────────────────────────
    dimensions    = {"width": 320, "height": 66}
    handle_bounds = {
        "source": [
            {
                "id": "out", "type": "source", "nodeId": node_id,
                "position": "right", "x": 316.20001220703125, "y": 30.050018310546875,
                "width": 6, "height": 6,
            }
        ],
        "target": None if is_trigger else [
            {
                "id": "in", "type": "target", "nodeId": node_id,
                "position": "left", "x": -2.199981689453125, "y": 30.050018310546875,
                "width": 6, "height": 6,
            }
        ],
    }
    return dimensions, handle_bounds



ROLE_TO_ARRAY_KEY = {
    "trigger": "triggers",
    "action": "actions",
    "conditional": "conditional",
    "transformation": "transformation",
}

def get_properties_for_role(node_type: str, role: str) -> List[Dict[str, Any]]:
    """
    Return ONLY the fields relevant to the node's CURRENT role in the workflow.

    Hybrid nodes (e.g. GMAIL: has both actions + triggers) show different
    fields depending on whether they're playing trigger or action in this
    specific workflow position — resolve_node_role() already decides that
    per-instance, so properties must be selected the same way, not merged.
    """
    node_data = _get_node_data(node_type)
    array_key = ROLE_TO_ARRAY_KEY.get(role, "actions")
    fields = node_data.get(array_key) or []

    # Fallback: if the resolved role's array is empty but another array has
    # fields (mis-tagged catalog entry), don't return nothing — try actions
    # first (most common), then any non-empty array, rather than silently
    # giving zero properties to the LLM/resolver.
    if not fields:
        for fallback_key in ("actions", "triggers", "transformation", "conditional"):
            fallback_fields = node_data.get(fallback_key) or []
            if fallback_fields:
                return fallback_fields
    return fields


# ═══════════════════════════════════════════════════════════════════
# WorkflowNode
# ═══════════════════════════════════════════════════════════════════

@dataclass
class WorkflowNode:
    id:           str
    name:         str
    type:         str
    type_version: int
    position:     Tuple[int, int]
    parameters:   Dict[str, Any] = field(default_factory=dict)
    role:         Optional[str]  = None   # "trigger" | "action" | "conditional" | None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id":          self.id,
            "name":        self.name,
            "type":        self.type,
            "typeVersion": self.type_version,
            "position":    list(self.position),
            "parameters":  self.parameters,
        }

    def to_output_dict(
        self,
        source_handles:    Optional[List[str]]       = None,
        position_override: Optional[Tuple[int, int]] = None,
        is_start_node:     bool                      = False,
    ) -> Dict[str, Any]:
        out_type = resolve_node_role(self, is_start_node)
        # Build params first so geometry can read SWITCH condition count
        params   = self._build_output_parameters(_infer_operation(self.type, out_type))

        node_data     = _get_node_data(self.type)
        icon_url      = node_data.get("icon")
        description   = node_data.get("description", self.name)
        action_id     = str(node_data.get("id", ""))
        resource_val  = params.get("resource", None)
        operation_val = params.get("operation", None)
        x, y          = position_override or self.position

        # Pass params so SWITCH geometry uses actual conditions count
        dimensions, handle_bounds = _build_node_geometry(
            node_id=self.id,
            node_type=self.type,
            out_type=out_type,
            source_handles=source_handles,
            parameters=params,
        )

        node_type_actions = (
            "trigger"     if out_type == "trigger"     else
            "conditional" if out_type == "conditional" else
            "transformation" if out_type == "transformation" else 
            "action"
        )

        return {
            "id":               self.id,
            "type":             self.type,
            "dimensions":       dimensions,
            "computedPosition": {"x": x, "y": y, "z": 0},
            "handleBounds":     handle_bounds,
            "selectable":       False,
            "selected":         False,
            "dragging":         False,
            "resizing":         False,
            "initialized":      False,
            "isParent":         False,
            "position":         {"x": x, "y": y},
            "data": {
                "icon":         icon_url,
                "color":        "#E6E7EC",
                "label":        self.name,
                "value":        params,
                "actionId":     action_id,
                "operation":    operation_val,
                "description":  description,
                "resourceName": resource_val,
            },
            "events":          {},
            "parameters":      params,
            "nodeTypeActions": node_type_actions,
        }

    def _build_output_parameters(self, operation: str) -> Dict[str, Any]:
        base = _extract_defaults(self.type)   # skeleton (incl. SWITCH mode/conditions)
        base.update(self.parameters)           # LLM values override skeleton
        base.setdefault("operation", operation)
        return base


# ═══════════════════════════════════════════════════════════════════
# WorkflowEdge
# ═══════════════════════════════════════════════════════════════════

@dataclass
class WorkflowEdge:
    from_node_id:  str
    to_node_id:    str
    source_handle: str            = "out"
    target_handle: str            = "in"


    def to_output_dict(self) -> Dict[str, Any]:
        edge = {
            "id":           f"e-{self.from_node_id}-{self.to_node_id}",
            "type":         "action",
            "source":       self.from_node_id,
            "target":       self.to_node_id,
            "sourceHandle": self.source_handle,
            "targetHandle": self.target_handle,
        }
        return edge




# ═══════════════════════════════════════════════════════════════════
# WorkflowConnection
# ═══════════════════════════════════════════════════════════════════

@dataclass
class WorkflowConnection:
    node:  str
    type:  str
    index: int

    def to_dict(self) -> Dict[str, Any]:
        return {"node": self.node, "type": self.type, "index": self.index}


# ═══════════════════════════════════════════════════════════════════
# SimpleWorkflow
# ═══════════════════════════════════════════════════════════════════

@dataclass
class SimpleWorkflow:
    name:        str
    nodes:       List[WorkflowNode] = field(default_factory=list)
    connections: Dict[str, Dict[str, List[List[WorkflowConnection]]]] = field(default_factory=dict)

    def add_node(self, node: WorkflowNode) -> None:
        self.nodes.append(node)

    def get_node_by_id(self, node_id: str) -> Optional[WorkflowNode]:
        return next((n for n in self.nodes if n.id == node_id), None)

    def get_node_by_name(self, name: str) -> Optional[WorkflowNode]:
        return next((n for n in self.nodes if n.name == name), None)

    def _find_start_node_ids(self) -> set:
        all_targets = set()
        for conn_types in self.connections.values():
            for arrays in conn_types.values():
                for arr in arrays:
                    for conn in arr:
                        all_targets.add(conn.node)
        start_ids = {node.id for node in self.nodes if node.name not in all_targets}
        if not start_ids and self.nodes:
            start_ids.add(self.nodes[0].id)
        return start_ids

    # ── Public output ─────────────────────────────────────────────

    def to_output_dict(self) -> Dict[str, Any]:
        start_ids           = self._find_start_node_ids()
        node_source_handles = self._collect_source_handles()
        node_positions      = self._compute_canvas_positions()
        node_outputs        = [
            n.to_output_dict(
                source_handles=node_source_handles.get(n.name),
                position_override=node_positions.get(n.id),
                is_start_node=(n.id in start_ids),
            )
            for n in self.nodes
        ]
        return {
            "id":       1,
            "name":     self.name,
            "nodes":    node_outputs,
            "edges":    self._build_edges({node["id"]: node for node in node_outputs}),
            "viewport": {"x": 0, "y": 0, "zoom": 1},
            "publish":  0,
        }

    # ── Canvas layout ─────────────────────────────────────────────

    def _compute_canvas_positions(self) -> Dict[str, Tuple[int, int]]:
        if not self.nodes:
            return {}

        start_x, start_y   = 80, 240
        horizontal_gap      = 430
        vertical_gap        = 170

        node_by_name = {node.name: node for node in self.nodes}
        node_order   = {node.id: i for i, node in enumerate(self.nodes)}
        children_by_id: Dict[str, List[Tuple[int, str]]] = {n.id: [] for n in self.nodes}
        indegree:        Dict[str, int]                   = {n.id: 0 for n in self.nodes}

        for src_name, conn_types in self.connections.items():
            src_node = node_by_name.get(src_name)
            if not src_node:
                continue
            for _, conn_arrays in conn_types.items():
                for bi, conn_array in enumerate(conn_arrays):
                    for ci, conn in enumerate(conn_array):
                        tgt = node_by_name.get(conn.node)
                        if not tgt:
                            continue
                        eff_branch = ci if len(conn_arrays) == 1 else bi
                        children_by_id[src_node.id].append((eff_branch, tgt.id))
                        indegree[tgt.id] += 1

        root_ids     = [n.id for n in self.nodes if indegree[n.id] == 0] or [self.nodes[0].id]
        roots_sorted = sorted(root_ids, key=lambda nid: node_order[nid])

        depth_by_id: Dict[str, int] = {}
        q = deque((rid, 0) for rid in roots_sorted)
        while q:
            nid, d = q.popleft()
            if d <= depth_by_id.get(nid, -1):
                continue
            depth_by_id[nid] = d
            for _, cid in children_by_id.get(nid, []):
                q.append((cid, d + 1))

        lane_by_id: Dict[str, float] = {rid: float(i * 2) for i, rid in enumerate(roots_sorted)}
        lq = deque(roots_sorted)
        visited: set = set()
        while lq:
            nid = lq.popleft()
            if nid in visited:
                continue
            visited.add(nid)
            base  = lane_by_id.get(nid, 0.0)
            outs  = sorted(children_by_id.get(nid, []), key=lambda x: (x[0], node_order.get(x[1], 10**9)))
            if not outs:
                continue
            center = (len(outs) - 1) / 2
            for ci, (_, cid) in enumerate(outs):
                prop = base + (ci - center) * 1.5
                cur  = lane_by_id.get(cid)
                lane_by_id[cid] = prop if cur is None else (cur + prop) / 2
                lq.append(cid)

        fallback_depth = max(depth_by_id.values(), default=0) + 1
        return {
            n.id: (
                int(start_x + depth_by_id.get(n.id, fallback_depth + i) * horizontal_gap),
                int(start_y + lane_by_id.get(n.id, float(i)) * vertical_gap),
            )
            for i, n in enumerate(self.nodes)
        }

    # ── Handle discovery ──────────────────────────────────────────

    def _collect_source_handles(self) -> Dict[str, List[str]]:
        handles_by_node: Dict[str, List[str]] = {}
        for src_name, conn_types in self.connections.items():
            src_node      = self.get_node_by_name(src_name)
            src_node_type = src_node.type if src_node else ""
            ordered: List[str] = []
            for connection_type, conn_arrays in conn_types.items():
                effective_branch = 0
                for conn_array in conn_arrays:
                    for _ in conn_array:
                        hid = self._connection_to_source_handle(src_node_type, connection_type, effective_branch)
                        if hid not in ordered:
                            ordered.append(hid)
                        effective_branch += 1
            if ordered:
                handles_by_node[src_name] = ordered
        return handles_by_node

    @staticmethod
    def _connection_to_source_handle(
        node_type:       str,
        connection_type: str,
        branch_index:    int,
    ) -> str:
        normalized_type = (node_type or "").strip().upper()
        normalized      = (connection_type or "").strip()

        # Named handle already provided by LLM (e.g. "true", "false", "output-0")
        if normalized not in ("", "main", "out"):
            return normalized

        if normalized_type == "IF":
            return "true" if branch_index == 0 else "false"

        if normalized_type == "SWITCH":
            return f"{branch_index}"

        return "out"

    # ── Edge building ─────────────────────────────────────────────

    @staticmethod
    def _resolve_handle_center(
        node_output: Dict[str, Any],
        handle_kind: str,
        handle_id:   str,
    ) -> Tuple[Optional[float], Optional[float]]:
        handles = (node_output.get("handleBounds") or {}).get(handle_kind) or []
        handle  = next((h for h in handles if h.get("id") == handle_id), None)
        if not handle:
            return None, None
        pos = node_output.get("position", {}) or {}
        x   = float(pos.get("x", 0)) + float(handle.get("x", 0)) + float(handle.get("width",  0)) / 2
        y   = float(pos.get("y", 0)) + float(handle.get("y", 0)) + float(handle.get("height", 0)) / 2
        return x, y
        
    def _build_edges(
        self,
        node_outputs_by_id: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        name_to_id = {n.name: n.id for n in self.nodes}
        edges, seen = [], set()

        for src_name, conn_types in self.connections.items():
            src_id = name_to_id.get(src_name)
            if not src_id:
                continue
            src_node      = self.get_node_by_name(src_name)
            src_node_type = src_node.type if src_node else ""

            for connection_type, conn_arrays in conn_types.items():
                # Single counter — increments once per connection regardless of
                # whether the LLM packed targets into one array or separate arrays.
                effective_branch = 0
                for conn_array in conn_arrays:
                    for conn in conn_array:
                        source_handle = self._connection_to_source_handle(
                            src_node_type, connection_type, effective_branch
                        )
                        effective_branch += 1

                        tgt_id = name_to_id.get(conn.node)
                        if not tgt_id:
                            continue
                        key = (src_id, tgt_id, source_handle)
                        if key in seen:
                            continue
                        seen.add(key)

                        edges.append(
                            WorkflowEdge(
                                src_id, tgt_id,
                                source_handle=source_handle,
                                target_handle="in"
                            ).to_output_dict()
                        )
        return edges

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name":  self.name,
            "nodes": [n.to_dict() for n in self.nodes],
            "connections": {
                node_name: {
                    ct: [[c.to_dict() for c in arr] for arr in arrays]
                    for ct, arrays in conns.items()
                }
                for node_name, conns in self.connections.items()
            },
        }
    
    @classmethod
    def from_output_dict(cls, data: Optional[Dict[str, Any]]) -> "SimpleWorkflow":
        if not isinstance(data, dict):
            return cls(name="New Workflow")

        raw_nodes = data.get("nodes") or []
        raw_edges = data.get("edges") or []

        nodes: List[WorkflowNode] = []
        id_to_name: Dict[str, str] = {}
        id_to_type: Dict[str, str] = {}

        for raw_node in raw_nodes:
            if not isinstance(raw_node, dict):
                continue

            node_id = str(raw_node.get("id") or "")
            node_type = str(raw_node.get("type") or "")
            data_block = raw_node.get("data") or {}
            label = (
                data_block.get("label")
                or raw_node.get("name")
                or node_type
                or f"Node {len(nodes) + 1}"
            )
            position = raw_node.get("position") or raw_node.get("computedPosition") or {}
            x = float(position.get("x", 0) or 0)
            y = float(position.get("y", 0) or 0)
            parameters = raw_node.get("parameters")
            if not isinstance(parameters, dict):
                value_block = data_block.get("value")
                parameters = value_block if isinstance(value_block, dict) else {}

            node = WorkflowNode(
                id=node_id,
                name=str(label),
                type=node_type,
                type_version=int(raw_node.get("typeVersion", 1) or 1),
                position=(x, y),
                parameters=parameters,
                role=raw_node.get("nodeTypeActions"),
            )
            nodes.append(node)
            if node_id:
                id_to_name[node_id] = node.name
                id_to_type[node_id] = node.type

        workflow = cls(name=str(data.get("name") or "Workflow"), nodes=nodes, connections={})

        for raw_edge in raw_edges:
            if not isinstance(raw_edge, dict):
                continue

            source_id = str(raw_edge.get("source") or "")
            target_id = str(raw_edge.get("target") or "")
            source_name = id_to_name.get(source_id)
            target_name = id_to_name.get(target_id)
            if not source_name or not target_name:
                continue

            source_handle = str(raw_edge.get("sourceHandle") or "out")
            source_type = id_to_type.get(source_id, "")
            connection_type, branch_index = cls._source_handle_to_connection(source_type, source_handle)

            workflow.connections.setdefault(source_name, {})
            workflow.connections[source_name].setdefault(connection_type, [])
            while len(workflow.connections[source_name][connection_type]) <= branch_index:
                workflow.connections[source_name][connection_type].append([])

            workflow.connections[source_name][connection_type][branch_index].append(
                WorkflowConnection(node=target_name, type=connection_type, index=0)
            )

        return workflow

    @staticmethod
    def _source_handle_to_connection(node_type: str, source_handle: str) -> Tuple[str, int]:
        normalized_type = (node_type or "").strip().upper()
        handle = (source_handle or "out").strip()

        if normalized_type == "IF":
            return ("main", 1) if handle == "false" else ("main", 0)

        if normalized_type == "SWITCH":
            try:
                return "main", max(0, int(handle))
            except ValueError:
                return "main", 0

        if handle in ("", "out", "main"):
            return "main", 0

        return handle, 0
 
