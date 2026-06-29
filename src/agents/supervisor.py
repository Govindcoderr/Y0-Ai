

# agents/supervisor.py
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.language_models import BaseChatModel
from langsmith import traceable
from pydantic import BaseModel, Field
from typing import Literal, Dict, Any


class SupervisorDecision(BaseModel):
    next_agent: Literal["discovery", "builder", "modifier", "configurator", "responder"] = Field(
        description="Which agent should act next"
    )
    reasoning: str = Field(description="Why this agent should act", default="")


class SupervisorAgent:
    """Agent that orchestrates the workflow building process"""

    def __init__(self, llm: BaseChatModel):
        self.llm = llm

    @traceable(name="supervisor_agent")
    async def decide_next_agent(self, state: Dict[str, Any]) -> str:
        """Decide which agent should act next based on current state"""

        workflow = state["workflow_json"]
        # abort_event = state.get("abort_event")
        has_categorization = state.get("categorization") is not None
        has_best_practices = state.get("best_practices") is not None
        node_count = len(workflow.nodes)
        # print(f"Supervisor: Workflow has {node_count} nodes")

        completed_phases = set()
        failed_phases = set()
        for entry in state.get("coordination_log", []):
            if isinstance(entry, dict):
                phase = entry.get("phase")
                status = entry.get("status")
            else:
                phase = getattr(entry, "phase", None)
                status = getattr(entry, "status", None)

            if status == "completed" and phase:
                completed_phases.add(phase)
            elif status == "error" and phase:
                failed_phases.add(phase)

        # Hard-coded routing logic to avoid LLM call overhead and avoid loops
        if failed_phases.intersection({"greeter", "discovery", "builder", "modifier", "configurator"}):
            return "responder"

        if not has_categorization or not has_best_practices:
            return "discovery"
        
        if state.get("greeter_intent") == "WORKFLOW_MODIFY" and "modifier" not in completed_phases:
            return "modifier"
        
        if state.get("greeter_intent") == "WORKFLOW_REQUEST" and node_count == 0 and "builder" not in completed_phases:
            return "builder"

        if state.get("greeter_intent") == "WORKFLOW_MODIFY" and "modifier" in completed_phases and node_count >= 0:
            return "responder"

        # if "builder" not in completed_phases and node_count == 0:
        #     return "builder"

        if "configurator" not in completed_phases:
            return "configurator"

        return "responder"
