
# # agents/builder.py
# import re
# import json
# from langchain_core.language_models import BaseChatModel
# from langchain_core.messages import HumanMessage, SystemMessage, AIMessage, ToolMessage
# from typing import List, Any, Dict

# #
# # JSON comment/trailing-comma stripper#
# def strip_json_comments(text: str) -> str:
#     result = []
#     i, n, in_string = 0, len(text), False
#     while i < n:
#         c = text[i]
#         if c == '"' and (i == 0 or text[i - 1] != '\\'):
#             in_string = not in_string
#             result.append(c); i += 1; continue
#         if in_string:
#             result.append(c); i += 1; continue
#         if c == '/' and i + 1 < n:
#             if text[i + 1] == '/':
#                 while i < n and text[i] != '\n': i += 1
#                 continue
#             if text[i + 1] == '*':
#                 i += 2
#                 while i + 1 < n and not (text[i] == '*' and text[i + 1] == '/'): i += 1
#                 i += 2; continue
#         result.append(c); i += 1
#     cleaned = ''.join(result)
#     cleaned = re.sub(r',\s*([}\]])', r'\1', cleaned)
#     return cleaned.strip()


# def sanitize_tool_calls(response: AIMessage) -> AIMessage:
#     if not getattr(response, 'tool_calls', None):
#         return response
#     fixed = []
#     for tc in response.tool_calls:
#         args = tc.get('args', {})
#         if isinstance(args, str):
#             try: args = json.loads(strip_json_comments(args))
#             except: args = {}
#         if isinstance(args, dict):
#             try: args = json.loads(strip_json_comments(json.dumps(args)))
#             except: pass
#         fixed.append({**tc, 'args': args})
#     response.tool_calls = fixed
#     return response

# #
# # BuilderAgent#
# class BuilderAgent:

#     def __init__(self, llm: BaseChatModel, tools: List[Any], search_engine):
#         self.llm = llm
#         self.tools = tools
#         self.search_engine = search_engine
#         self.llm_with_tools = llm.bind_tools(tools) if tools else llm
#         # Build a quick tool lookup map
#         self._tool_map = {t.name: t for t in tools}

#     async def build_workflow(self, state: Dict[str, Any]) -> Dict[str, Any]:
#         workflow   = state["workflow_json"]
#         user_input = self._extract_last_user_message(state)

#         # ── Build compact node catalogue for prompt ───────────────
#         all_nodes  = self.search_engine.get_all_node_names()
#         triggers   = [n for n in all_nodes if n["nodeType"] == "trigger"]
#         actions    = [n for n in all_nodes if n["nodeType"] == "action"]
#         conds      = [n for n in all_nodes if n["nodeType"] == "conditional"]

#         def fmt(lst): return ", ".join(n["name"] for n in lst)

#         system_prompt = f"""You are a workflow builder. Build a complete workflow for the user's request.

# AVAILABLE NODES
#   Triggers    (start the workflow): {fmt(triggers)}
#   Actions     (do something):       {fmt(actions)}
#   Conditionals (branch the flow):   {fmt(conds)}

# ROLE SELECTION RULES (critical):
#   role='trigger'     → SIRF pehle/start node ke liye
#   role='action'      → Beech mein ya end mein koi bhi node
#                        MailChimp/Gmail/Slack beech mein → HAMESHA role='action'
#   role='conditional' → IF, SWITCH, FILTER only
  
# RULES — follow exactly, no exceptions:
# 1. FIRST node MUST always be a Trigger — NO EXCEPTIONS.
#    - Trigger choose karne ka STRICT rule (in order check karo):
     
#       SCHEDULE TRIGGER — IN CASES MEIN USE KARO (MANDATORY):
#        * User ne kaha: "every hour", "every day", "daily", "hourly"
#        * User ne kaha: "every X minutes/seconds/weeks"
#        * User ne kaha: "at 9am", "every morning", "every night"
#        * User ne kaha: "automatically", "periodically", "regularly"
#        * User ne kaha: "schedule", "cron", "interval"
#        → KISI BHI TIME-BASED ya RECURRING task ke liye = SCHEDULE TRIGGER
     
#       WEBHOOK TRIGGER — IN CASES MEIN USE KARO:
#        * User ne kaha: "when webhook received", "on HTTP event"
#        * User ne kaha: "when someone submits", "on API call"
     
#       MANUAL TRIGGER — SIRF TAB use karo jab:
#        * Koi time/schedule/interval mention NAHI hai
#        * Koi webhook/HTTP event mention NAHI hai
#        * User clearly ek one-time task describe kar raha hai
     
#       GALTI MAT KARO: "every hour" ya "every day" ke liye MANUAL trigger kabhi mat lena — yeh SCHEDULE TRIGGER hai, ALWAYS.
# 2. Trigger ke baad hi actions add karo — trigger ke bina workflow invalid hai.
# 3. search_nodes call karo agar exact node name pata nahi.
# 4. add_node mein EXACT names use karo available list se.
# 5. connect_nodes_by_name se EVERY consecutive pair connect karo.
# 6. validate_workflow ONCE call karo end mein — pass hone ke baad STOP.
# 7. Parameters pure JSON — no // comments, no trailing commas.
# 8. Conditional node selection rule (VERY IMPORTANT):
#    - Use IF only when there is exactly ONE boolean decision with exactly 2 outcomes:
#      yes/no, true/false, exists/doesn't exist, success/failure.
#    - Use SWITCH whenever branching is based on MULTIPLE distinct conditions or multiple named outcomes.
#    - Use SWITCH for 3 or more branches — always.
#    - Also use SWITCH for 2 branches if those 2 branches are two different explicit conditions instead of a simple true/false split.
#    - Simple test:
#      * "if condition is true do A, else do B" -> IF
#      * "if status = approved do A, if status = rejected do B" -> SWITCH
#      * "if priority = high do A, if priority = low do B" -> SWITCH
#      * "if score > 80 do A, else do B" -> IF
#      * "if score > 80 do A, if score between 50 and 80 do B, if score < 50 do C" -> SWITCH
# 9. Never choose IF when the user describes separate cases like "approved/rejected", "high/low", "email/sms", or any value matching/routing logic.

# EXECUTION ORDER (strict):
#   Step 1 → add_node: TRIGGER FIRST (mandatory)
#   Step 2 → add_node: remaining action/conditional nodes
#   Step 3 → connect_nodes_by_name: har pair ko connect karo (A→B, B→C ...)
#   Step 4 → validate_workflow: ONCE, then STOP

# TRIGGER SELECTION GUIDE (STRICT — NO EXCEPTIONS):
#   Time/interval/schedule words detected? (every, daily, hourly, at X time, etc.)
#     → ALWAYS = SCHEDULE TRIGGER  (NEVER use MANUAL for these)
  
#   Webhook/HTTP event words detected?
#     → ALWAYS = WEBHOOK TRIGGER 
  
#   No time, no webhook, simple one-time task?
#     → MANUAL trigger 
  
#     "every hour", "every day", "daily", "hourly" = SCHEDULE TRIGGER — YEH RULE BREAK NAHI HOGA
# User request: {user_input}"""

#         messages = [
#             SystemMessage(content=system_prompt),
#             HumanMessage(content=f"Build the workflow now: {user_input}"),
#         ]

#         # ── Agentic loop ──────────────────────────────────────────
#         # Hard limit: max 12 iterations (was 20 — each LLM call ~3-5s)
#         # A simple 4-node workflow needs ~8 tool calls, well within 12.
#         MAX_ITER = 12

#         done = False
#         for iteration in range(MAX_ITER):
#             try:
#                 response = await self.llm_with_tools.ainvoke(messages)
#             except Exception as e:
#                 err = str(e)
#                 if 'tool calling' in err.lower() and 'not supported' in err.lower():
#                     raise RuntimeError(
#                         "Model does not support tool calling. "
#                         "Set LLM_MODEL=llama-3.3-70b-versatile in .env"
#                     ) from e
#                 if 'Failed to parse tool call' in err or 'tool_use_failed' in err:
#                     messages.append(HumanMessage(
#                         content="JSON parse error: remove all // comments and trailing commas from parameters, then retry."
#                     ))
#                     continue
#                 raise

#             response = sanitize_tool_calls(response)
#             messages.append(response)

#             tool_calls = getattr(response, "tool_calls", None)
#             if not tool_calls:
#                 # LLM finished naturally — no more tool calls
#                 break

#             for tc in tool_calls:
#                 result = await self._execute_tool(tc["name"], tc["args"])
#                 short  = str(result)[:120]
#                 print(f"   🔧 {tc['name']}({list(tc['args'].keys())}) → {short}")
#                 messages.append(ToolMessage(content=str(result), tool_call_id=tc["id"]))

#                 # ── Early exit after successful validation ────────
#                 # KEY FIX: Once validate_workflow passes, we are done.
#                 # Without this the LLM keeps calling get_node_details
#                 # in a loop trying to "fix" the workflow, burning 20+ iterations.
#                 if tc["name"] == "validate_workflow" and "✅" in str(result):
#                     print(f"   ✅ Validation passed — stopping builder loop")
#                     done = True
#                     break

#             if done:
#                 break

#         # ── Safety net: auto-connect if LLM forgot ────────────────
#         connection_count = sum(
#             len(arr[0]) if arr else 0
#             for conns in workflow.connections.values()
#             for arr in conns.values()
#         )

#         if connection_count == 0 and len(workflow.nodes) > 1:
#             print("   ⚠️  No connections — auto-linking nodes in sequence")
#             from ..types.workflow import WorkflowConnection
#             for i in range(len(workflow.nodes) - 1):
#                 src, tgt = workflow.nodes[i], workflow.nodes[i + 1]
#                 workflow.connections.setdefault(src.name, {}).setdefault("main", [[]])
#                 workflow.connections[src.name]["main"][0].append(
#                     WorkflowConnection(node=tgt.name, type="main", index=0)
#                 )
#                 print(f"   🔗 Auto-linked: '{src.name}' → '{tgt.name}'")

#         connection_count = sum(
#             len(arr[0]) if arr else 0
#             for conns in workflow.connections.values()
#             for arr in conns.values()
#         )

#         print(f"   → {len(workflow.nodes)} nodes, {connection_count} connections, {iteration+1} iterations used")

#         return {
#             "summary": f"Built workflow with {len(workflow.nodes)} nodes and {connection_count} connections",
#             "nodes_added": len(workflow.nodes),
#         }

#     async def _execute_tool(self, tool_name: str, tool_args: Dict) -> str:
#         t = self._tool_map.get(tool_name)
#         if not t:
#             return f"Tool '{tool_name}' not found. Available: {list(self._tool_map.keys())}"
#         try:
#             result = await t.ainvoke(tool_args) if hasattr(t, "ainvoke") else t.invoke(tool_args)
#             return str(result)
#         except Exception as e:
#             return f"Tool error ({tool_name}): {e}"

#     def _extract_last_user_message(self, state: Dict[str, Any]) -> str:
#         messages = state.get("messages", [])
#         if not messages:
#             return "Build the workflow"
#         last = messages[-1]
#         if isinstance(last, dict):
#             return last.get("content") or last.get("text") or "Build the workflow"
#         return getattr(last, "content", None) or str(last)

#     def _extract_techniques(self, state: Dict[str, Any]) -> list:
#         cat = state.get("categorization")
#         if cat is None: return []
#         if hasattr(cat, "techniques"): return getattr(cat, "techniques") or []
#         if isinstance(cat, dict): return cat.get("techniques", []) or []
#         return []





# backend/agents/builder.py
#
# CHANGE: system_prompt se "role" instruction completely hata diya.
# add_node ab sirf (node_type, name, parameters) leta hai.
# Role registry se auto-infer hota hai — LLM is decision se bahar hai.

import re
import json
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage, AIMessage, ToolMessage
from typing import List, Any, Dict
from src.prompt.agents.builder_prompt import get_builder_prompt
from src.tracker.token_tracker import TokenTracker
from ..utils.config import Config
from ..utils.workflow_analysis import (
    count_connections,
    find_workflow_coverage_issues,
    normalize_tool_name,
)
from langsmith import traceable

from src.error_handle.exceptions import LLMToolCallError, NoNodesError
from src.error_handle.error_classifier import classify_llm_error


def strip_json_comments(text: str) -> str:
    result = []
    i, n, in_string = 0, len(text), False
    while i < n:
        c = text[i]
        if c == '"' and (i == 0 or text[i - 1] != '\\'):
            in_string = not in_string
            result.append(c); i += 1; continue
        if in_string:
            result.append(c); i += 1; continue
        if c == '/' and i + 1 < n:
            if text[i + 1] == '/':
                while i < n and text[i] != '\n': i += 1
                continue
            if text[i + 1] == '*':
                i += 2
                while i + 1 < n and not (text[i] == '*' and text[i + 1] == '/'): i += 1
                i += 2; continue
        result.append(c); i += 1
    cleaned = ''.join(result)
    cleaned = re.sub(r',\s*([}\]])', r'\1', cleaned)
    return cleaned.strip()


def sanitize_tool_calls(response: AIMessage) -> AIMessage:
    if not getattr(response, 'tool_calls', None):
        return response
    fixed = []
    for tc in response.tool_calls:
        tool_name = normalize_tool_name(tc.get("name"))
        args = tc.get('args', {})
        if isinstance(args, str):
            try:
                args = json.loads(strip_json_comments(args))
            except:
                args = {}
        if isinstance(args, dict):
            try:
                args = json.loads(strip_json_comments(json.dumps(args)))
            except:
                pass
        fixed.append({**tc, 'name': tool_name, 'args': args})
    response.tool_calls = fixed
    return response


class BuilderAgent:

    def __init__(self, llm: BaseChatModel, tools: List[Any], search_engine, abort_event=None):
        self.llm = llm
        self.tools = tools
        self.search_engine = search_engine
        self.llm_with_tools = llm.bind_tools(tools) if tools else llm
        self._tool_map = {t.name: t for t in tools}
        self.abort_event = abort_event
        self._model_name = getattr(llm, "model_name", "unknown model")

    
    @traceable(name="builder_agent")
    async def build_workflow(self, state: Dict[str, Any], session_id: str = "default") -> Dict[str, Any]:
        tracker: TokenTracker = state.get("token_tracker")
        workflow   = state["workflow_json"]
        # Guard: if workflow already has nodes, builder already ran — skip
        if workflow.nodes:
            return {
                "summary": f"Workflow already built with {len(workflow.nodes)} nodes — skipping",
                "nodes_added": len(workflow.nodes),
            }
        user_input = self._extract_last_user_message(state)

        # Extract conversation context
        conversation_context = state.get("conversation_context",{})
        recent_messages = conversation_context.get("recent_messages",[])
        workflow_summary = conversation_context.get("workflow_summary",{})

        history_text = "\n".join(
            f"{msg.get('role', 'unknown')}: "
            f"{msg.get('content', '')}"
            for msg in recent_messages[-5:]
        )


        all_nodes = self.search_engine.get_all_node_names()
        workflow_intent = state.get("workflow_intent")
        techniques = self._extract_techniques(state)
        if hasattr(workflow_intent, "model_dump"):
            workflow_intent_text = json.dumps(workflow_intent.model_dump(), ensure_ascii=True)
        elif hasattr(workflow_intent, "dict"):
            workflow_intent_text = json.dumps(workflow_intent.dict(), ensure_ascii=True)
        else:
            workflow_intent_text = str(workflow_intent or "")

        def coverage_issues() -> list[str]:
            return find_workflow_coverage_issues(
                workflow_intent,
                techniques,
                workflow,
                node_catalog=all_nodes,
            )

        counts = {
            "trigger": sum(1 for n in all_nodes if n["nodeType"] == "trigger"),
            "action": sum(1 for n in all_nodes if n["nodeType"] == "action"),
            "conditional": sum(1 for n in all_nodes if n["nodeType"] == "conditional"),
            "transformation": sum(1 for n in all_nodes if n["nodeType"] == "transformation"),
        }

        base_prompt = get_builder_prompt()
        messages = [
            SystemMessage(content=base_prompt),
            HumanMessage(content=f"""Build the workflow now:

Recent conversation:
{history_text}     


AVAILABLE NODES (use search_nodes to find exact nodes):
  - {counts['trigger']} Triggers (start workflows)
  - {counts['action']} Actions (perform operations)
  - {counts['conditional']} Conditionals (branch flows)
  - {counts['transformation']} Transformations (transform data)

IMPORTANT: Call search_nodes ONCE with a batched queries array before add_node.
After search results are returned, start adding nodes. Do not repeat equivalent searches.

Request: {user_input}"""),
        ]
        messages.append(HumanMessage(
            content=(
                "Structured discovery intent. Cover every listed action, source, destination, "
                "and condition with workflow nodes where applicable. Do not invent values:\n"
                f"{workflow_intent_text}"
            )
        ))

        # print(f"msg for builder agent prompt: {messages}")

        MAX_ITER = Config.MAX_BUILDER_ITERATIONS
        done = False
        consecutive_search_only_iterations = 0
        
        iteration = -1
        # print(f"Messages so far: {len(messages)}")
        # print(f"Messages so far: {(messages)}")
        for iteration in range(MAX_ITER):
            try:
                # ← CHECK 1: Before each LLM call
                if self.abort_event and self.abort_event.is_set():
                    print("🛑 Build aborted by user before LLM call")
                    return {
                        "is_aborted": True,
                        "summary": "Build cancelled by user",
                        "nodes_added": len(workflow.nodes),
                    }
                response = await self.llm_with_tools.ainvoke(messages)
                if tracker:
                    tracker.record("builder", response)

            except Exception as e:
                err = str(e)
                if 'tool calling' in err.lower() and 'not supported' in err.lower():
                    raise LLMToolCallError(model_name=self._model_name, detail=err)
                
                if 'Failed to parse tool call' in err or 'tool_use_failed' in err:
                    messages.append(HumanMessage(
                        content="JSON parse error: remove all // comments and trailing commas, then retry."
                    ))
                    continue
                classified_error = classify_llm_error(e, model_name=self._model_name)
                raise classified_error from e
            
                

            response = sanitize_tool_calls(response)
            messages.append(response)

            tool_calls = getattr(response, "tool_calls", None)
            if not tool_calls:
                break

            tool_names = [tc.get("name") for tc in tool_calls]
            if tool_names and all(name == "search_nodes" for name in tool_names):
                consecutive_search_only_iterations += 1
            else:
                consecutive_search_only_iterations = 0

            for tc in tool_calls:
                # Safety: strip 'role' if LLM still passes it despite instructions
                args = tc.get("args", {})
                if isinstance(args, dict):
                    args.pop("role", None)
                    tc = {**tc, "args": args}
                
                # ← CHECK 2: Before each tool execution
                if self.abort_event and self.abort_event.is_set():
                    print("   🛑 Build aborted by user before tool call")
                    return {
                        "is_aborted": True,
                        "summary": "Build cancelled by user",
                        "nodes_added": len(workflow.nodes),
                    }

                result = await self._execute_tool(tc["name"], tc["args"])
                short  = str(result)[:120]
                print(f"   tool: {tc['name']}({list(tc['args'].keys())}) → {short}")
                messages.append(ToolMessage(content=str(result), tool_call_id=tc["id"]))

                if (
                    tc["name"] == "validate_workflow"
                    and "Validation passed" in str(result)
                    and not coverage_issues()
                ):
                    print("   -->> Validation passed — stopping builder loop")
                    done = True
                    break

            missing_capabilities = coverage_issues()
            if "validate_workflow" in tool_names and missing_capabilities:
                messages.append(HumanMessage(
                    content=(
                        "The workflow is structurally valid but incomplete for the user request. "
                        "Add the missing workflow steps, connect them, then validate again. "
                        "Do not invent user-specific configuration values.\n- "
                        + "\n- ".join(missing_capabilities)
                    )
                ))

            if done:
                break

            if consecutive_search_only_iterations >= 2:
                messages.append(HumanMessage(
                    content=(
                        "You have enough search results. Do not call search_nodes again. "
                        "Add the required trigger and action nodes now, connect them, then validate. "
                        "Do not invent business rules or configuration values that the user did not provide."
                    )
                ))

        if self.abort_event and self.abort_event.is_set():
            return {
                "is_aborted": True,
                "summary": "Build cancelled by user",
                "nodes_added": len(workflow.nodes),
            }

        if workflow.nodes and not done:
            result = await self._execute_tool("validate_workflow", {})
            print(f"   tool: validate_workflow([]) -> {str(result)[:120]}")
            if (
                "Validation passed" in str(result)
                and not coverage_issues()
            ):
                done = True
            else:
                auto_fixes = await self._auto_fix_disconnected_nodes(workflow)
                for msg in auto_fixes:
                    print(f"   {msg}")
                if auto_fixes:
                    result = await self._execute_tool("validate_workflow", {})
                    print(f"   tool: validate_workflow([]) -> {str(result)[:120]}")
                    if "Validation passed" in str(result):
                        done = True

        # Safety net: auto-connect if LLM forgot
        connection_count = count_connections(workflow)

        if connection_count == 0 and len(workflow.nodes) > 1:
            print("   No connections — auto-linking nodes in sequence")
            from ..types.workflow import WorkflowConnection
            for i in range(len(workflow.nodes) - 1):
                src, tgt = workflow.nodes[i], workflow.nodes[i + 1]
                workflow.connections.setdefault(src.name, {}).setdefault("main", [[]])
                workflow.connections[src.name]["main"][0].append(
                    WorkflowConnection(node=tgt.name, type="main", index=0)
                )

        connection_count = count_connections(workflow)
        missing_capabilities = coverage_issues()

        print(f"   {len(workflow.nodes)} nodes, {connection_count} connections, {iteration+1} iterations")
        
        # Final check: if we have nodes but validation never passed, raise an error to trigger user rephrase
        if len(workflow.nodes) == 0:
            raise NoNodesError()

        return {
            "summary": (
                f"Built workflow with {len(workflow.nodes)} nodes and {connection_count} connections"
                + (
                    ". Missing requested capabilities: " + " ".join(missing_capabilities)
                    if missing_capabilities
                    else ""
                )
            ),
            "nodes_added": len(workflow.nodes),
        }
    
    @traceable(name="execute_tool")
    async def _execute_tool(self, tool_name: str, tool_args: Dict) -> str:
        t = self._tool_map.get(tool_name)
        if not t:
            return f"Tool '{tool_name}' not found. Available: {list(self._tool_map.keys())}"
        try:
            result = await t.ainvoke(tool_args) if hasattr(t, "ainvoke") else t.invoke(tool_args)
            return str(result)
        except Exception as e:
            import traceback
            full_trace = traceback.format_exc()
            print(f"   ❌ Tool error ({tool_name}):\n{full_trace}") 
            return f"Tool error ({tool_name}): {e}"

    def _extract_last_user_message(self, state: Dict[str, Any]) -> str:
        messages = state.get("messages", [])
        if not messages:
            return "Build the workflow"
        last = messages[-1]
        if isinstance(last, dict):
            return last.get("content") or last.get("text") or "Build the workflow"
        return getattr(last, "content", None) or str(last)

    async def _auto_fix_disconnected_nodes(self, workflow) -> list[str]:
        connected_names = set()
        for source, conns in workflow.connections.items():
            connected_names.add(source)
            for arrays in conns.values():
                for arr in arrays:
                    for c in arr:
                        connected_names.add(c.node)

        disconnected = [node for node in workflow.nodes if node.name not in connected_names]
        if not disconnected:
            return []

        conditional_source = None
        for node in workflow.nodes:
            if node.name in connected_names and (node.type or "").upper() in {"IF", "SWITCH"}:
                conditional_source = node.name

        fix_messages = []
        if conditional_source:
            for node in disconnected:
                result = await self._execute_tool(
                    "connect_nodes_by_name",
                    {
                        "source_node_name": conditional_source,
                        "target_node_name": node.name,
                    },
                )
                fix_messages.append(f"Auto-connected '{conditional_source}' → '{node.name}': {result}")
            return fix_messages

        previous_connected = None
        for node in workflow.nodes:
            if node.name in connected_names:
                previous_connected = node
                continue
            if previous_connected is None:
                continue
            result = await self._execute_tool(
                "connect_nodes_by_name",
                {
                    "source_node_name": previous_connected.name,
                    "target_node_name": node.name,
                },
            )
            fix_messages.append(f"Auto-connected '{previous_connected.name}' → '{node.name}': {result}")
            previous_connected = node

        return fix_messages

    def _extract_techniques(self, state: Dict[str, Any]) -> list:
        cat = state.get("categorization")
        if cat is None:
            return []
        if hasattr(cat, "techniques"):
            return getattr(cat, "techniques") or []
        if isinstance(cat, dict):
            return cat.get("techniques", []) or []
        return []
