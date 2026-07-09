# backend/agents/configurator.py
"""
Configurator Agent — Y0 Schema-Driven Parameter Configuration Engine

Does NOT rebuild the workflow — Builder already created nodes + connections.
Sole responsibility: populate node parameters using the node's real role-based
schema, resolved through the staged pipeline in param_resolver.resolve_schema:

  gate resolution -> branch filtering -> nested groups -> rule/pattern/llm
  -> {"mode":"fixed","value":...} wrapping -> execution_setting attachment.

Credential / authentication / baseSelector fields are NEVER auto-filled —
always reported as pending user setup.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from langchain_core.language_models import BaseChatModel
from langsmith import traceable

from src.chains.configuration_intent import extract_configuration_intent
from src.parms_utils.param_resolver import (
    resolve_schema,
    collect_intent_field_names,
)
from src.tracker.token_tracker import TokenTracker
from src.utils.workflow_analysis import find_setup_issues, is_placeholder_value
from src.types.workflow import get_properties_for_role, _infer_output_type


def _has_real_value(node_params: Dict[str, Any], field_name: str) -> bool:
    if field_name not in node_params:
        return False
    value = node_params[field_name]
    if isinstance(value, dict) and "value" in value:
        value = value["value"]
    if value in (None, "", {}, []):
        return False
    if is_placeholder_value(value):
        return False
    return True


class ConfiguratorAgent:
    """Schema-driven parameter resolution engine for workflow nodes."""

    def __init__(self, llm: BaseChatModel, tools: List[Any], search_engine=None):
        self.llm = llm
        self.tools = tools
        self._tool_map = {t.name: t for t in tools}
        self.search_engine = search_engine

    @traceable(name="configurator_agent")
    async def configure_workflow(self, state: Dict[str, Any]) -> Dict[str, Any]:
        workflow = state["workflow_json"]
        token_tracker: Optional[TokenTracker] = state.get("token_tracker")
        user_prompt = self._extract_last_user_message(state)

        if not workflow.nodes:
            return {"summary": "No nodes to configure", "nodes_configured": 0, "nodes_pending_setup": 0}

        if self.search_engine is None:
            return self._report_only(workflow)

        nodes_configured = 0
        credential_setup: List[str] = []

        # ── Step 1: classify each node's schema (no resolution yet) ─────────
        node_properties: Dict[str, List[Dict[str, Any]]] = {}
        node_specs_for_intent: List[Dict[str, Any]] = []
        code_type_nodes: set = set()

        for node in workflow.nodes:
            role = node.role or _infer_output_type(node.type)
            properties = get_properties_for_role(node.type, role)
            print(f"⚡  Node '{node.name}' ({node.type}) role '{role}' has {len(properties)} properties")
            print("testing ")
            node_properties[node.name] = properties

            if not properties:
                if self._needs_generated_content(node):
                    code_type_nodes.add(node.name)
                continue


            pattern_needed, llm_needed = collect_intent_field_names(properties)
            pattern_needed = [n for n in pattern_needed if not _has_real_value(node.parameters, n)]
            llm_needed = [n for n in llm_needed if not _has_real_value(node.parameters, n)]
            if pattern_needed or llm_needed:
                node_specs_for_intent.append({
                    "name": node.name,
                    "type": node.type,
                    "pattern_fields": pattern_needed,
                    "llm_fields": llm_needed,
                })

        # ── Step 2: ONE structured intent extraction call for the whole workflow
        configuration_intent: Dict[str, Dict[str, Any]] = {}
        try:
            configuration_intent = await extract_configuration_intent(
                self.llm, user_prompt, node_specs_for_intent, token_tracker=token_tracker,
            )
            if not isinstance(configuration_intent, dict):
                print(f"⚠️  Configuration intent extraction returned non-dict: {configuration_intent} — continuing with rule-engine defaults only")
                configuration_intent = {}
        except Exception as e:
            print(f"⚠️  Configuration intent extraction failed: {e} — continuing with rule-engine defaults only")
            configuration_intent = {}

        # ── Step 3: resolve + apply — one update_parameters call per node ───
        for node in workflow.nodes:
            properties = node_properties.get(node.name, [])
            node_intent = configuration_intent.get(node.name, {}) if isinstance(configuration_intent, dict) else {}

            if not properties:
                if node.name in code_type_nodes:
                    generated = await self._generate_freeform_node_content(node, user_prompt, token_tracker)
                    if generated:
                        result = await self._execute_tool(
                            "update_parameters", {"node_name": node.name, "parameters": generated},
                        )
                        if not str(result).startswith("❌"):
                            nodes_configured += 1
                continue

            updates, pending_creds = resolve_schema(properties, node.parameters, node_intent)

            for field in pending_creds:
                label = field.get("displayName") or field.get("name") or "field"
                credential_setup.append(
                    f"'{node.name}' ({node.type}) needs {label} credentials configured."
                )

            if updates:
                result = await self._execute_tool(
                    "update_parameters", {"node_name": node.name, "parameters": updates},
                )
                if not str(result).startswith("❌"):
                    nodes_configured += 1

        # ── Step 4: validate ─────────────────────────────────────────────────
        await self._execute_tool("validate_workflow", {})

        # ── Step 5: report anything genuinely needing the user ──────────────
        setup_issues = find_setup_issues(workflow)
        pending = list(dict.fromkeys(credential_setup + setup_issues))

        if nodes_configured == 0 and not pending:
            return {
                "summary": "All nodes are already configured",
                "nodes_configured": 0,
                "nodes_pending_setup": 0,
            }

        lines = [f"Configured {nodes_configured} node(s)."]
        if pending:
            lines.append("User setup still required:")
            lines.extend(f"- {issue}" for issue in pending)

        return {
            "summary": "\n".join(lines),
            "nodes_configured": nodes_configured,
            "nodes_pending_setup": len(pending),
        }

    def _report_only(self, workflow) -> Dict[str, Any]:
        setup_issues = find_setup_issues(workflow)
        if not setup_issues:
            return {"summary": "All nodes are already configured", "nodes_configured": 0, "nodes_pending_setup": 0}
        lines = ["Workflow draft created. User setup is still required before execution."]
        lines.extend(f"- {issue}" for issue in setup_issues)
        return {"summary": "\n".join(lines), "nodes_configured": 0, "nodes_pending_setup": len(setup_issues)}

    async def _execute_tool(self, tool_name: str, tool_args: Dict) -> str:
        tool_impl = self._tool_map.get(tool_name)
        if not tool_impl:
            return f"Tool '{tool_name}' not found. Available: {list(self._tool_map.keys())}"
        try:
            result = await tool_impl.ainvoke(tool_args) if hasattr(tool_impl, "ainvoke") else tool_impl.invoke(tool_args)
            return str(result)
        except Exception as e:
            return f"Tool error ({tool_name}): {e}"

    def _extract_last_user_message(self, state: Dict[str, Any]) -> str:
        messages = state.get("messages", [])
        for msg in reversed(messages):
            if isinstance(msg, dict):
                if msg.get("role") == "user":
                    return msg.get("content", "")
            else:
                if getattr(msg, "type", "") == "human":
                    return getattr(msg, "content", "")
        return ""

    def _needs_generated_content(self, node) -> bool:
        return (node.type or "").upper() in {"CODE"} or bool(node.parameters.get("_needs_code"))

    async def _generate_freeform_node_content(self, node, user_prompt, token_tracker) -> Dict[str, Any]:
        from langchain_core.prompts import ChatPromptTemplate
        prompt = ChatPromptTemplate.from_messages([
            ("system", (
                "Generate the parameters for a single 'CODE' workflow node named "
                f"'{node.name}'. Respond with ONLY valid JSON: "
                '{"language": "javascript", "code": "<code>"}. '
                "Write code that only does what the user explicitly asked for "
                "this step — do not invent unrelated logic or external calls."
            )),
            ("human", user_prompt),
        ])
        try:
            chain = prompt | self.llm
            result = await chain.ainvoke({})
            if token_tracker:
                token_tracker.record("configurator_code_gen", result)
            import json, re
            text = re.sub(r"```(?:json)?", "", result.content).replace("```", "").strip()
            match = re.search(r"\{.*\}", text, re.DOTALL)
            return json.loads(match.group()) if match else {}
        except Exception:
            return {}