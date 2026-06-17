import json
import re
from typing import Any, Dict, List

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langsmith import traceable

from src.prompt.agents.modify_builder_prompt import get_modify_builder_prompt
from src.tracker.token_tracker import TokenTracker
from src.utils.workflow_analysis import count_connections, normalize_tool_name ,find_workflow_coverage_issues

from ..utils.config import Config


def strip_json_comments(text: str) -> str:
    result = []
    i, n, in_string = 0, len(text), False
    while i < n:
        c = text[i]
        if c == '"' and (i == 0 or text[i - 1] != "\\"):
            in_string = not in_string
            result.append(c)
            i += 1
            continue
        if in_string:
            result.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n:
            if text[i + 1] == "/":
                while i < n and text[i] != "\n":
                    i += 1
                continue
            if text[i + 1] == "*":
                i += 2
                while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                    i += 1
                i += 2
                continue
        result.append(c)
        i += 1
    cleaned = "".join(result)
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    return cleaned.strip()


def sanitize_tool_calls(response: AIMessage) -> AIMessage:
    if not getattr(response, "tool_calls", None):
        return response
    fixed = []
    for tc in response.tool_calls:
        tool_name = normalize_tool_name(tc.get("name"))
        args = tc.get("args", {})
        if isinstance(args, str):
            try:
                args = json.loads(strip_json_comments(args))
            except Exception:
                args = {}
        if isinstance(args, dict):
            try:
                args = json.loads(strip_json_comments(json.dumps(args)))
            except Exception:
                pass
        fixed.append({**tc, "name": tool_name, "args": args})
    response.tool_calls = fixed
    return response


class ModifyWorkflowAgent:
    def __init__(self, llm: BaseChatModel, tools: List[Any], search_engine, abort_event=None):
        self.llm = llm
        self.tools = tools
        self.search_engine = search_engine
        self.llm_with_tools = llm.bind_tools(tools) if tools else llm
        self._tool_map = {t.name: t for t in tools}
        self.abort_event = abort_event

    @traceable(name="modify_agent")
    async def modify_workflow(self, state: Dict[str, Any], session_id: str = "Default") -> Dict[str, Any]:
        tracker: TokenTracker = state.get("token_tracker")
        workflow = state["workflow_json"]
        # Guard: if workflow already has no nodes, builder already ran — skip
        if not workflow.nodes:
            # Print a summary here so callers can see the empty-workflow state
            current_workflow_summary = self.build_workflow_summary(workflow)
            print(f"current workflow has {current_workflow_summary} ")
            return {
                "summary": f"Workflow has {len(workflow.nodes)} nodes — skipping",
                "nodes_added": len(workflow.nodes),
            }
        user_input = self._extract_last_user_message(state)
        print(f"User input for modification: {user_input}")

        # Extract conversation context
        conversation_context = state.get("conversation_context",{})
        recent_messages = conversation_context.get("recent_messages",[])
        workflow_summary = conversation_context.get("workflow_summary",{})

        history_text = "\n".join(
            f"{msg.get('role', 'unknown')}: "
            f"{msg.get('content', '')}"
            for msg in recent_messages[-5:]
        )


        is_modification = bool(workflow.nodes) and state.get("greeter_intent") == "WORKFLOW_MODIFY"

        all_nodes = self.search_engine.get_all_node_names()
        
        counts = {
            "trigger": sum(1 for n in all_nodes if n["nodeType"] == "trigger"),
            "action": sum(1 for n in all_nodes if n["nodeType"] == "action"),
            "conditional": sum(1 for n in all_nodes if n["nodeType"] == "conditional"),
            "transformation": sum(1 for n in all_nodes if n["nodeType"] == "transformation"),
        }

        current_workflow_summary = self.build_workflow_summary(workflow)
        
        print(f"current workflow has {current_workflow_summary} ")

        base_prompt = get_modify_builder_prompt()
        messages = [
            SystemMessage(content=base_prompt),
            HumanMessage(content=f"""MODE: {"MODIFY_EXISTING_WORKFLOW" if is_modification else "BUILD_NEW_WORKFLOW"}
                         
Recent conversation:
{history_text}     


AVAILABLE NODES (use search_nodes to find exact nodes):
  - {counts['trigger']} Triggers (start workflows)
  - {counts['action']} Actions (perform operations)
  - {counts['conditional']} Conditionals (branch flows)
  - {counts['transformation']} Transformations (transform data)

IMPORTANT: Call search_nodes BEFORE add_node or update_parameters.

current workflow state: 
{current_workflow_summary}


USER REQUEST:
{user_input}"""),
        ]
        # print(f"msg for modify agent prompt: {messages}")


        MAX_ITER = Config.MAX_MODIFIER_ITERATIONS
        done = False

        iteration = -1
        for iteration in range(MAX_ITER):
            try:
                # ← CHECK 1: Before each LLM call
                if self.abort_event and self.abort_event.is_set():
                    print("🛑 Modify aborted by user before LLM call")
                    return {
                        "is_aborted": True,
                        "summary": "Modify cancelled by user",
                        "nodes_added": len(workflow.nodes),
                    }

                response = await self.llm_with_tools.ainvoke(messages)
                if tracker:
                    tracker.record("modify_builder", response)

            except Exception as e:
                err = str(e)
                if 'tool calling' in err.lower() and 'not supported' in err.lower():
                    raise RuntimeError(
                        "LLM attempted to call a tool but failed. This may be due to malformed tool calls or an issue with the LLM's tool calling capability."
                    ) from e
                if 'Failed to parse tool call' in err or 'tool_use_failed' in err:
                    messages.append(HumanMessage(
                        content="JSON parse error: remove all // comments and trailing commas, then retry."
                    ))
                    continue
                raise

            response = sanitize_tool_calls(response)
            messages.append(response)

            tool_calls = getattr(response, "tool_calls", None)
            if not tool_calls:
                break

            for tc in tool_calls:
                args = tc.get("args", {})
                if isinstance(args, dict):
                    args.pop("role", None)
                    tc = {**tc, "args": args}

                # ← CHECK 2: Before each tool execution
                if self.abort_event and self.abort_event.is_set():
                    print("   🛑 Modify aborted by user before tool call")
                    return {
                        "is_aborted": True,
                        "summary": "Modify cancelled by user",
                        "nodes_added": len(workflow.nodes),
                    }

                result = await self._execute_tool(tc["name"], tc["args"])
                short = str(result)[:120]
                print(f"   tool: {tc['name']}({list(tc['args'].keys())}) → {short}")
                messages.append(ToolMessage(content=str(result), tool_call_id=tc["id"]))

                if tc["name"] == "validate_workflow" and (
                    "-->>>" in str(result) or "-->>" in str(result) or "Validation passed" in str(result)
                ):
                    print("   -->> Validation passed — stopping modifier loop")
                    done = True
                    break


            if done:
                print("✅ Done signal received — stopping modifier loop")
                break   

        if self.abort_event and self.abort_event.is_set():
            return {
                "is_aborted": True,
                "summary": "Modify cancelled by user",
                "nodes_added": len(workflow.nodes),
            }

        connection_count = count_connections(workflow)
        print(f"   {len(workflow.nodes)} nodes, {connection_count} connections, {iteration + 1} iterations")

        summary = (
            f"Modified workflow with {len(workflow.nodes)} nodes and {connection_count} connections"
            if is_modification
            else f"Built workflow with {len(workflow.nodes)} nodes and {connection_count} connections"
        )
        return {"summary": summary, "nodes_added": len(workflow.nodes)}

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

        if not messages:
            return "Build the workflow"

        print(f"Extracting last user message from {len(messages)} messages")

        # last max 5 messages (safe, no crash)
        recent_messages = messages[-5:]

        # latest se reverse search
        for msg in reversed(recent_messages):
            if isinstance(msg, dict):
                role = msg.get("role", "").lower()

                if role in ("user", "human"):
                    return (
                        msg.get("content")
                        or msg.get("text")
                        or "Build the workflow"
                    )

            else:
                msg_type = getattr(msg, "type", "").lower()

                if msg_type == "human":
                    return getattr(msg, "content", "Build the workflow")

        return "Build the workflow"
    
    def build_workflow_summary(self, workflow) -> str:
        if not workflow.nodes:
            return "CURRENT WORKFLOW: Empty"

        workflow_dict = workflow.to_dict()

        node_lines = []
        connection_lines = []

        # -----------------------
        # ALL NODES
        # -----------------------
        for i, node in enumerate(workflow.nodes, start=1):

            # lightweight param preview
            important_params = {}

            if isinstance(node.parameters, dict):
                for key, value in node.parameters.items():

                    # avoid huge text/json
                    if isinstance(value, (dict, list)):
                        important_params[key] = "[complex]"
                    else:
                        text = str(value)

                        if len(text) > 80:
                            text = text[:80] + "..."

                        important_params[key] = text

            node_lines.append(
                f"{i}. {node.name} [{node.type}] "
                f"params={important_params}"
            )

        # -----------------------
        # ALL CONNECTIONS
        # -----------------------
        connections = workflow_dict.get("connections", {})

        for source_node, connection_data in connections.items():

            for connection_type, targets in connection_data.items():

                for branch_index, branch in enumerate(targets):

                    for target in branch:

                        target_name = target.get("node")

                        connection_lines.append(
                            f"{source_node} --({connection_type})--> {target_name}"
                        )

        # FINAL SUMMARY
        summary = f"""
        CURRENT WORKFLOW
        TOTAL NODES: {len(workflow.nodes)}
        NODES:
        {chr(10).join(node_lines)}
        TOTAL CONNECTIONS: {len(connection_lines)}
        CONNECTION GRAPH:
        {chr(10).join(connection_lines)}
        """

        return summary.strip()
