
# submain.py
"""
Key fixes applied:
1. Tools are now bound to the workflow INSTANCE (not state dict) so mutations persist
2. Tools are recreated each request so they bind to the fresh workflow object
3. WorkflowState no longer tries to serialize dataclasses through LangGraph checkpointer
4. Supervisor uses deterministic routing instead of LLM (avoids infinite loops)
5. Messages in state are handled as dicts consistently
6. coordination_log uses a custom merge reducer (not add_messages)
7. `next_agent` is stored in state and read by the conditional edge lambda
"""

import asyncio

from langgraph.graph import StateGraph, END
from langsmith import traceable
from src.agents.greeter import GreeterAgent
from llm_provider import get_llm, get_llm_no_tools
from typing import Dict, Any, Optional
from src.state.workflow_state import WorkflowState, create_initial_state
from src.engines.node_search_engine import NodeSearchEngine
from src.agents.supervisor import SupervisorAgent
from src.agents.discovery import DiscoveryAgent
from src.agents.builder import BuilderAgent
from src.agents.configurator import ConfiguratorAgent
from src.tools.search_nodes import create_search_nodes_tool
from src.tools.get_node_details import create_get_node_details_tool
from src.tools.add_node import create_add_node_tool
from src.tools.connect_nodes import create_connect_nodes_tool
from src.tools.update_parameters import create_update_parameters_tool
from src.tools.validate_workflow import create_validate_workflow_tool
from src.tools.resolve_node_type import create_resolve_node_type_tool
from src.types.coordination import CoordinationLogEntry, create_builder_metadata, create_modifier_metadata
from src.types.workflow import SimpleWorkflow
from datetime import datetime
import json
from src.agents.responder import ResponderAgent
from src.tools.remove_node import create_remove_node_tool 
from src.agents.modifier_builder import ModifyWorkflowAgent
from src.utils.workflow_analysis import count_connections
from src.tracker.stream_tracker import emit, emit_done, StepStatus
from src.tracker.token_tracker import TokenTracker
from src.error_handle.exceptions import YZeroError, NoNodesError
from src.error_handle.error_classifier import classify_llm_error ,error_user_message



class WorkflowBuilderOrchestrator:
    """Main orchestrator for workflow building"""

    def __init__(self, api_key: str, node_types: list):
        self.llm = get_llm()              # tool-calling capable (for builder/configurator)
        self.llm_fast = get_llm_no_tools()   # plain LLM (for discovery/supervisor)
        self.node_types = node_types

        # Initialize search engine (stateless - can be shared)
        self.search_engine = NodeSearchEngine(node_types)
        print(f"✅ Node search engine initialized with {len(node_types)} node types")

        # Agents that don't depend on per-request workflow state
        self.greeter = GreeterAgent(self.llm_fast)  
        self.supervisor = SupervisorAgent(self.llm_fast)
        self.discovery = DiscoveryAgent(self.llm_fast)
        self.responder_agent = ResponderAgent(self.llm_fast)

        # Build graph (builder/configurator tools are recreated per request)
        self.graph = self._build_graph()
        print("✅ LangGraph workflow graph compiled successfully")

    def _create_request_tools(self, workflow: SimpleWorkflow):
        """
        Create tools bound to a specific workflow instance.
        Must be called per-request since tools mutate the workflow object.

        Builder tools: search, inspect, add nodes, connect nodes
        Configurator tools: update parameters, validate
        """
        # connect_nodes returns a tuple of (by_name_tool, by_id_tool)
        connect_by_name, connect_by_id = create_connect_nodes_tool(workflow)

        # validate_workflow is shared - builder uses it to verify, configurator uses it too
        validate_tool = create_validate_workflow_tool(workflow)

        builder_tools = [
            create_search_nodes_tool(self.search_engine),        # search to find exact node names
            create_add_node_tool(workflow, self.search_engine),  # auto-resolves unknown types
            connect_by_name,   # primary - LLM uses node names
            connect_by_id,     # fallback - LLM uses UUIDs from add_node response
            validate_tool,     # call ONCE at the end
        ]

        # _create_request_tools mein configurator_tools update karo:
        configurator_tools = [
            create_update_parameters_tool(workflow),   # ← sirf workflow pass karo, llm aur search_engine nahi
            validate_tool,
        ]

        modifier_tools = [
            create_search_nodes_tool(self.search_engine),        # search to find exact node names
            create_add_node_tool(workflow, self.search_engine),  # auto-resolves unknown types
            create_update_parameters_tool(workflow),   # ← sirf workflow pass karo, llm aur search_engine nahi
            create_remove_node_tool(workflow),     # new tool for removing nodes
            connect_by_name,                     # primary - LLM uses node names
            connect_by_id,                # fallback - LLM uses UUIDs from add_node response
            validate_tool,                # call ONCE at the end
            
        ]


        return builder_tools, configurator_tools, modifier_tools

    def _build_graph(self):
        """Build the LangGraph state graph"""

        graph = StateGraph(WorkflowState)

        graph.add_node("greeter", self._greeter_node)      
        graph.add_node("supervisor", self._supervisor_node)
        graph.add_node("discovery", self._discovery_node)
        graph.add_node("builder", self._builder_node)
        graph.add_node("modifier", self._modifier_node)   
        graph.add_node("configurator", self._configurator_node)
        graph.add_node("responder", self._responder_node)
        graph.add_node("aborted", self._aborted_node)

        graph.set_entry_point("greeter")

        # ── Greeter routing .....────
        # If should_proceed=True → go to supervisor (normal workflow pipeline)
        # If should_proceed=False → END (greeter already responded)
        graph.add_conditional_edges(
            "greeter",
            lambda state: "supervisor" if state.get("greeter_proceed", False) else END,
            {
                "supervisor": "supervisor",
                END: END,
            },
        )

        # Route from supervisor based on next_agent field in state
        graph.add_conditional_edges(
            "supervisor",
            lambda state: state.get("next_agent", "responder"),
            {
                "discovery": "discovery",
                "builder": "builder",
                "modifier": "modifier",
                "configurator": "configurator",
                "responder": "responder",
                "aborted": "aborted",
            },
        )

        # After each phase, return to supervisor for re-evaluation
        graph.add_edge("discovery", "supervisor")
        graph.add_edge("builder", "supervisor")
        graph.add_edge("modifier", "supervisor")
        graph.add_edge("configurator", "supervisor")
        graph.add_edge("responder", END)
        graph.add_edge("aborted", END)

        return graph.compile()

    # -------------------------------------------------------------------------
    # Graph node implementations
    # -------------------------------------------------------------------------
    
    async def _aborted_node(self, state: WorkflowState) -> Dict[str, Any]:
        print("🛑 Pipeline aborted — sending cancellation response")
        return {
            "messages": [{"role": "assistant", "content": "Workflow building has been cancelled by the user."}]
        }
    
    async def _greeter_node(self, state: WorkflowState) -> Dict[str, Any]:
        """
        FIRST agent in the pipeline.
        Detects intent and either:
          - Responds directly (greetings / guide / out-of-scope) → END
          - Passes control to supervisor → workflow pipeline
        """
        user_message = self._extract_last_user_message(state)
        print(f"🤝 Greeter agent checking: {user_message[:60]}...")
        session_id = state.get("session_id", "default")
        await emit(session_id, "greeter", StepStatus.RUNNING, "Analyzing")
        abort_event = state.get("abort_event")
        if abort_event and abort_event.is_set():
            return {
                "is_aborted": True,  
                "coordination_log": []
            }

        try:
            result = await self.greeter.handle(
                user_message,
                current_workflow=state.get("workflow_json"),
                token_tracker=state.get("token_tracker"),
                abort_event=abort_event,
            )
        except Exception as e:
            classified = classify_llm_error(e)
            print(f" ❌ Greeter error: {classified.detail}")
            await emit(session_id, "greeter", StepStatus.ERROR, classified.user_message)
            return {
                "greeter_proceed": False,
                "greeter_intent": "ERROR",
                "messages": [{"role": "assistant", "content": error_user_message(classified)}],
            }  
        intent = result["intent"]
        should_proceed = result["should_proceed"]
        
        if abort_event and abort_event.is_set():
            return {
                "is_aborted": True, 
                "coordination_log": []
            }

        if should_proceed:
            # Real workflow request → continue pipeline
            print(f"   → Intent: {intent} — proceeding to workflow pipeline")
            await emit(session_id, "greeter", StepStatus.DONE, "Analyzing")
            return {
                "greeter_proceed": True,
                "greeter_intent": intent,
            }
        else:
            # Greeting / Guide / Out-of-scope → respond and stop
            reply = result["response"]
            print(f"   → Intent: {intent} — greeter responding, pipeline stopped")
            await emit(session_id, "greeter", StepStatus.DONE, "Analyzing")
            return {
                "greeter_proceed": False,
                "greeter_intent": intent,
                "messages": [{"role": "assistant", "content": reply}],
            }


    async def _supervisor_node(self, state: WorkflowState) -> Dict[str, Any]:
        """Decide which agent acts next"""
        session_id = state.get("session_id", "default")
        await emit(session_id, "supervisor", StepStatus.RUNNING, "Planning next steps")
        
        abort_event = state.get("abort_event")
        if state.get("is_aborted") or (abort_event and abort_event.is_set()):
            print("🛑 Supervisor: aborted — routing to END")
            return {"next_agent": "aborted", "is_aborted": True}
        
        try :
            next_agent = await self.supervisor.decide_next_agent(state)
        except Exception as e:
            classified = classify_llm_error(e)
            print(f" ❌ Supervisor error: {classified.detail}")
            await emit(session_id, "supervisor", StepStatus.ERROR, classified.user_message)
            return {
                "next_agent": "responder",  # fallback to responder to at least give some response
                "supervisor_error": classified.detail,
                "messages": [{"role": "assistant", "content": error_user_message(classified)}],
            }

        print(f"🔀 Supervisor → {next_agent}")
        await emit(session_id, "supervisor", StepStatus.DONE, f"Planning next steps")
        return {"next_agent": next_agent}

    async def _discovery_node(self, state: WorkflowState) -> Dict[str, Any]:
        """Run discovery agent"""
        session_id = state.get("session_id", "default")
        abort_event = state.get("abort_event")

        if abort_event and abort_event.is_set():
            print("🛑 Discovery: aborted — routing to END")
            return {"is_aborted": True}
        
        await emit(session_id, "discovery", StepStatus.RUNNING, "Getting best practices")
        user_message = self._extract_last_user_message(state)
        print(f"🔍 Discovery agent analyzing: {user_message[:60]}...")
        
        try:
            result = await self.discovery.analyze(
                user_message,
                token_tracker=state.get("token_tracker"),
                abort_event=abort_event,
            )
        except Exception as e:
            classified = classify_llm_error(e)
            print(f" ❌ Discovery error: {classified.detail}")
            await emit(session_id, "discovery", StepStatus.ERROR, classified.user_message)
            from src.types.categorization import PromptCategorization, WorkflowTechnique
            fallback_cat = PromptCategorization(
                techniques=[WorkflowTechnique.API_INTEGRATION],
                confidence=0.5,
                reasoning=f"Fallback due to error: {classified.detail}",
            )
            log_entry = CoordinationLogEntry(
                phase="discovery",
                status="error",
                timestamp=datetime.now().timestamp(),
                summary=f"Discovery failed: {classified.detail}",
                metadata={"error": classified.user_message},
            )
            return {
                "categorization": fallback_cat,
                "best_practices": "No specific best practices (discovery failed).",
                "coordination_log": [log_entry],
            }

        if result.get("is_aborted"):
            return {"is_aborted": True}

        log_entry = CoordinationLogEntry(
            phase="discovery",
            status="completed",
            timestamp=datetime.now().timestamp(),
            summary=result["summary"],
            metadata={
                "techniques": [
                    t.value if hasattr(t, "value") else str(t)
                    for t in result["categorization"].techniques
                ],
                "confidence": result["categorization"].confidence,
            },
        )

        await emit(session_id, "discovery", StepStatus.DONE, "Getting best practices")

        return {
            "categorization": result["categorization"],
            "best_practices": result["best_practices"],
            "workflow_intent": result["intent"],
            "coordination_log": [log_entry],
        }

    async def _builder_node(self, state):
        """
        Run builder agent — writes `output` to its coordination log entry
        so the Responder can read a human-readable workflow summary.
        """

        print("Building workflow...")
        workflow = state["workflow_json"]
        abort_event = state.get("abort_event")  # retrieve abort_event from state
        session_id = state.get("session_id", "default")
        await emit(session_id, "builder", StepStatus.RUNNING, "Building workflow")
    
        # if workflow.nodes:
        #     return {
        #         "coordination_log": [],
        #         # no-op if already built
        #     }
        if abort_event and abort_event.is_set():
            print("🛑 Builder: aborted — routing to END")
            return {"is_aborted": True}
        

        builder_tools, _,_ = self._create_request_tools(workflow)
        builder = BuilderAgent(self.llm, builder_tools, self.search_engine, abort_event=abort_event)
        try:
            result = await builder.build_workflow(state,session_id=session_id)
        except YZeroError as e:
            print(f" ❌ Builder YZeroError: {e.detail}")
            await emit(session_id, "builder", StepStatus.ERROR, e.user_message)
            log_entry = CoordinationLogEntry(
                phase="builder",
                status="error",
                timestamp=datetime.now().timestamp(),
                summary=f"Builder failed: {e.detail}",
                metadata={"error": e.user_message, "status_code": e.status_code},
            )
            return {
                "coordination_log": [log_entry],
                "next_agent": "responder",
                "messages": [{"role": "assistant", "content": e.user_message}],
            }
        except Exception as e:
            classified = classify_llm_error(e)
            print(f" ❌ Builder unexpected error: {classified.detail}")
            await emit(session_id, "builder", StepStatus.ERROR, classified.user_message)
            log_entry = CoordinationLogEntry(
                phase="builder",
                status="error",
                timestamp=datetime.now().timestamp(),
                summary=f"Builder error: {classified.detail}",
                metadata={"error": classified.user_message},
            )
            return {
                "coordination_log": [log_entry],
                "next_agent": "responder",
                "messages": [{"role": "assistant", "content":error_user_message(classified)}],
            }

        if abort_event and abort_event.is_set():
            return {
                "is_aborted": True,  # ← KEY FIX
                "coordination_log": []
            }

        # ── Build human-readable workflow description for Responder ──────────
        node_chain = " → ".join(n.name for n in workflow.nodes)
        connection_count = count_connections(workflow)
        builder_output = (
            f"{len(workflow.nodes)} nodes created: {node_chain}\n"
            f"{connection_count} connection(s) established."
        )
    
        log_entry = CoordinationLogEntry(
            phase="builder",
            status="completed",
            timestamp=datetime.now().timestamp(),
            summary=result["summary"],
            output=builder_output,                         # ← NEW: Responder reads this
            metadata=create_builder_metadata(
                nodes_created=len(workflow.nodes),
                connections_created=connection_count,
                node_names=[n.name for n in workflow.nodes],
            ),
        )
    
        print(f"   → {result['nodes_added']} nodes in workflow")
        await emit(session_id, "builder", StepStatus.DONE, f"Building workflow")
        return {"coordination_log": [log_entry]}
    
    async def _modifier_node(self, state):
        """
        Run modify agent with dedicated modify tools for an existing workflow.

        """
        session_id = state.get("session_id", "default")
        await emit(session_id, "modifier", StepStatus.RUNNING, "Recreating workflow")
        print("Modifying workflow...")
        workflow = state["workflow_json"]
        abort_event = state.get("abort_event") 
        before_node_names = [n.name for n in workflow.nodes]
        
        if abort_event and abort_event.is_set():
            return {
                "is_aborted": True,  # ← KEY FIX
                "coordination_log": []
            }
        

        _, _, modify_tools = self._create_request_tools(workflow)
        modifier = ModifyWorkflowAgent(self.llm, modify_tools, self.search_engine, abort_event=abort_event)
        try:
            result = await modifier.modify_workflow(state)
        except YZeroError as e:
            print(f"   ❌ Modifier YZeroError: {e.detail}")
            await emit(session_id, "modifier", StepStatus.ERROR, e.user_message)
            log_entry = CoordinationLogEntry(
                phase="modifier",
                status="error",
                timestamp=datetime.now().timestamp(),
                summary=f"Modifier failed: {e.detail}",
                metadata={"error": e.user_message},
            )
            return {
                "coordination_log": [log_entry],
                "next_agent": "responder",
                "messages": [{"role": "assistant", "content": e.user_message}],
            }
        except Exception as e:
            classified = classify_llm_error(e)
            print(f"   ❌ Modifier unexpected error: {classified.detail}")
            await emit(session_id, "modifier", StepStatus.ERROR, classified.user_message)
            log_entry = CoordinationLogEntry(
                phase="modifier",
                status="error",
                timestamp=datetime.now().timestamp(),
                summary=f"Modifier error: {classified.detail}",
                metadata={"error": classified.user_message},
            )
            return {
                "coordination_log": [log_entry],
                "next_agent": "responder",
                "messages": [{"role": "assistant", "content": error_user_message(classified)}],
            }


        if abort_event and abort_event.is_set():
            return {
                "is_aborted": True,
                "coordination_log": [],
            }
        
        # ── Build human-readable workflow description for Responder ──────────
        node_chain = " â†’ ".join(n.name for n in workflow.nodes)
        connection_count = count_connections(workflow)
        modify_output = (
            f"Workflow updated. Previous nodes: {', '.join(before_node_names) if before_node_names else 'none'}\n"
            f"Current nodes: {node_chain}\n"
            f"{connection_count} connection(s) established."
        )

        log_entry = CoordinationLogEntry(
            phase="modifier",
            status="completed",
            timestamp=datetime.now().timestamp(),
            summary=result["summary"],
            output=modify_output,
            metadata=create_modifier_metadata(
                nodes_modified=len(workflow.nodes),
                connections_modified=connection_count,
                node_names=[n.name for n in workflow.nodes],
            ),
        )

        print(f"   â†’ {result['nodes_added']} nodes in workflow after modification")        
        await emit(session_id, "modifier", StepStatus.DONE, f"Recreating workflow")       
        return {"coordination_log": [log_entry]}


    async def _configurator_node(self, state):
        """
        Run configurator agent — writes `output` (setup instructions) to its
        coordination log entry so the Responder includes them in its reply.
        """
        session_id = state.get("session_id", "default")
        await emit(session_id, "configurator", StepStatus.RUNNING, "Getting node parameters")
        print("Configuring nodes...")
        workflow = state["workflow_json"]
        abort_event = state.get("abort_event")

        if abort_event and abort_event.is_set():
            return {
                "is_aborted": True,  
                "coordination_log": []
            }
    
        _,_, configurator_tools = self._create_request_tools(workflow)
        configurator = ConfiguratorAgent(self.llm, configurator_tools)
        try:
            result = await configurator.configure_workflow(state)
        except Exception as e:
            classified = classify_llm_error(e)
            print(f"   ❌ Configurator error: {classified.detail}")
            await emit(session_id, "configurator", StepStatus.ERROR, classified.user_message)
            log_entry = CoordinationLogEntry(
                phase="configurator",
                status="error",
                timestamp=datetime.now().timestamp(),
                summary=f"Configurator failed: {classified.detail}",
                metadata={"error": classified.user_message},
            )
            return {
                "coordination_log": [log_entry],
                "messages": [{"role": "assistant", "content": (
                    f"⚠️ Node configuration had an issue: {classified.user_message} "
                    "The workflow was still built — parameters may need manual review."
                )}],
            }
    
        # The configurator summary IS the setup instructions text
        configurator_output = result.get("summary", "")
    
        from src.types.coordination import CoordinationLogEntry, create_configurator_metadata
        from datetime import datetime
    
        log_entry = CoordinationLogEntry(
            phase="configurator",
            status="completed",
            timestamp=datetime.now().timestamp(),
            summary=(
                f"{result['nodes_configured']} nodes configured, "
                f"{result.get('nodes_pending_setup', 0)} nodes pending setup"
            ),
            output=configurator_output,                    # ← NEW: Responder reads this
            metadata=create_configurator_metadata(
                nodes_configured=result["nodes_configured"],
                nodes_pending_setup=result.get("nodes_pending_setup", 0),
                has_setup_instructions=bool(configurator_output),
            ),
        )
    
        print(f"   → {result['nodes_configured']} nodes configured")
        print(f"   Pending setup: {result.get('nodes_pending_setup', 0)} nodes")
        await emit(session_id, "configurator", StepStatus.DONE, f"Getting node parameters")
        return {"coordination_log": [log_entry]}
    


    async def _responder_node(self, state):
        """
        Generate final response using the dedicated ResponderAgent.
    
        The ResponderAgent:
        - Reads the coordination log for builder/configurator outputs
        - Reads workflow state for node count / structure
        - Applies n8n-style communication rules (no emojis, concise, setup instructions)
        - Returns a clean, user-facing string
        """
        from src.agents.responder import ResponderAgent
        
        session_id = state.get("session_id", "default")
        await emit(session_id, "responder", StepStatus.RUNNING, "Generating response")
    
        # Lazy init (or use self.responder_agent if pre-created in __init__)
        responder = ResponderAgent(self.llm_fast)
        try:
            response_text = await responder.generate_response(state)
        except Exception as e:
            classified = classify_llm_error(e)
            print(f"   ❌ Responder error: {classified.detail}")
            await emit(session_id, "responder", StepStatus.ERROR, classified.user_message)
            workflow = state.get("workflow_json")
            if workflow and workflow.nodes:
                node_chain = " → ".join(n.name for n in workflow.nodes)
                response_text = (
                    f"Workflow built with {len(workflow.nodes)} node(s): {node_chain}\n\n"
                    f"⚠️ Note: Response generation had an issue ({classified.user_message})"
                )
            else:
                response_text = error_user_message(classified)
    
        print(f"Responder: {response_text[:100]}...")
        await emit(session_id, "responder", StepStatus.DONE, "Generating response")
        return {"messages": [{"role": "assistant", "content": response_text}]}
    

    # -------------------------------------------------------------------------
    # Helpers
    # -------------------------------------------------------------------------

    # def _extract_last_user_message(self, state: Dict[str, Any]) -> str:
    #     messages = state.get("messages", [])
    #     if not messages:
    #         return ""
    #     last = messages[-1]
    #     if isinstance(last, dict):
    #         return last.get("content") or last.get("text") or ""
    #     return getattr(last, "content", None) or str(last)

    def _extract_last_user_message(self, state: Dict[str, Any]) -> str:
        messages = state.get("messages", [])
        if not messages:
            return ""
        # Walk backwards to find last user message
        for msg in reversed(messages):
            if isinstance(msg, dict):
                if msg.get("role") == "user":
                    return msg.get("content", "")
            else:
                if getattr(msg, "type", "") == "human":
                    return getattr(msg, "content", "")
        return ""
    
    async def process_message(
        self, user_message: str, state: Optional[WorkflowState] = None,
        current_workflow: Optional[SimpleWorkflow] = None,
        conversation_context: Optional[dict] = None,
        session_id: str = "default",
        abort_event: Optional[asyncio.Event] = None,
        token_tracker: Optional[TokenTracker] = None,

    ) -> WorkflowState:
        """
        Process a user message and build a workflow.

        Args:
            user_message: Natural language description of the desired workflow
            state: Optional existing state for multi-turn conversations

        Returns:
            Final WorkflowState after graph execution
        """
        if state is None:
            initial_workflow = 0
            if current_workflow:
                intent = await self.greeter.classify_intent(
                    user_message,
                    token_tracker=token_tracker,
                    phase="current_workflow_intent",
                )
                if intent not  in {"GREETINGS", "GUIDE_REQUEST", "OUT_OF_SCOPE"}:
                    initial_workflow = SimpleWorkflow.from_output_dict(current_workflow)
            state = create_initial_state(existing_workflow=initial_workflow)

        # Append user message to history
        if token_tracker is not None:
            state["token_tracker"] = token_tracker

        state["session_id"] = session_id  # ensure session_id is in state for tracking
        state["messages"].append({"role": "user", "content": user_message})
        state["abort_event"] = abort_event  # store in state for access by agents/tools
        state["conversation_context"] = (conversation_context or {} )

        print(f"\n{'='*60}")
        print(f"Processing: {user_message[:80]}...")
        print(f"{'='*60}")

        try:
            return await self.graph.ainvoke(state)
        finally:
            # Always release SSE listeners, even when the graph raises.
            await emit_done(session_id)
