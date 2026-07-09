# backend/agents/greeter.py
"""
GreeterAgent — Pipeline ka 1st Agent

Intents handled:
  GREETING          → Warm welcome + tool explanation
  GUIDE_REQUEST     → How-to guide
  WORKFLOW_REQUEST  → Forward to workflow pipeline (new build)
  WORKFLOW_MODIFY   → Forward to pipeline (existing workflow edit)
  WORKFLOW_QUESTION → Answer about current workflow state, no pipeline
  OUT_OF_SCOPE      → Polite refusal
"""

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage, HumanMessage
from typing import Dict, Any, Optional 
import asyncio
import re

from langsmith import traceable
from src.prompt.agents.greeter_prompt import INTENT_SYSTEM_PROMPT, GREETER_SYSTEM_PROMPT
from src.tracker.token_tracker import TokenTracker
from src.utils.workflow_analysis import clean_model_response

VALID_INTENTS = {
    "GREETING",
    "GUIDE_REQUEST",
    "WORKFLOW_REQUEST",
    "WORKFLOW_MODIFY",
    "WORKFLOW_QUESTION",
    "OUT_OF_SCOPE",
}
 
def extract_intent(raw: str) -> str: # for robust intent extraction from Q0 and reasoning models that may prepend chain-of-thought
    """
    Robustly extract a valid intent label from raw LLM output.
 
    The Q0 model (and some reasoning models) may prepend chain-of-thought
    before the final answer, e.g.:
        "ANALYSIS...blah blah...FINAL\nWORKFLOW_QUESTION"
 
    Strategy (in order):
      1. Strip whitespace; if the whole string IS a valid intent → return it.
      2. Scan the string in reverse for the LAST occurrence of any valid
         intent keyword — this is always the model's final answer.
      3. Fallback → WORKFLOW_REQUEST (safe default: let the pipeline run).
    """
    cleaned = raw.strip().upper()
 
    # 1. Whole response is already the intent (ideal case)
    if cleaned in VALID_INTENTS:
        return cleaned
 
    # 2. Find the LAST valid intent keyword anywhere in the response.
    #    We search from the end so chain-of-thought mentions earlier in the
    #    text don't win over the final answer.
    best_pos = -1
    best_intent = None
    for intent in VALID_INTENTS:
        # Use regex word boundary to avoid partial matches like
        # "GUIDE_REQUESTS" matching "GUIDE_REQUEST"
        for m in re.finditer(rf"\b{re.escape(intent)}\b", cleaned):
            if m.start() > best_pos:
                best_pos = m.start()
                best_intent = intent
 
    if best_intent:
        return best_intent
 
    # 3. Fallback
    print(f"⚠️  Could not parse intent from: {raw[:120]!r} — defaulting to WORKFLOW_REQUEST")
    return "WORKFLOW_REQUEST"
 



class GreeterAgent:
    """
    First agent in the pipeline.

    Handles greetings, guide requests, workflow questions, and out-of-scope.
    For WORKFLOW_REQUEST and WORKFLOW_MODIFY, sets should_proceed=True so the
    supervisor pipeline takes over.
    """

    def __init__(self, llm: BaseChatModel):
        self.llm = llm

    # .─
    # Main handler
    # .─

    @traceable(name="greeter_agent")
    async def classify_intent(
        self,
        user_message: str,
        token_tracker: Optional[TokenTracker] = None,
        phase: str = "greeter_intent",
    ) -> str:
        """
        Classify user intent.
        Returns one of:
          GREETING | GUIDE_REQUEST | WORKFLOW_REQUEST |
          WORKFLOW_MODIFY | WORKFLOW_QUESTION | OUT_OF_SCOPE
        """
        try:
            response = await self.llm.ainvoke([
                SystemMessage(content=INTENT_SYSTEM_PROMPT),
                HumanMessage(content=user_message),
            ])
            if token_tracker:
                token_tracker.record(phase, response)
            raw_intent = str(response.content).strip().upper()
            # print(f"Raw intent classification response: '{raw_intent}'")
            # intent = raw_intent.splitlines()[0].split()[0].strip(".,:;!?\"'") # groq model support 
            intent = extract_intent(raw_intent) #  that the Q0 model support 
            # print(f"extracted intent: '{intent}'") 
        except Exception as e:
            print(f"⚠️  Intent classification failed: {e} ")
            return "GUIDE_REQUEST"

        valid = {
            "GREETING",
            "GUIDE_REQUEST",
            "WORKFLOW_REQUEST",
            "WORKFLOW_MODIFY",
            "WORKFLOW_QUESTION",
            "OUT_OF_SCOPE",
        }
        return intent if intent in valid else "OUT_OF_SCOPE"

    async def respond(
        self,
        user_message: str,
        intent: str,
        token_tracker: Optional[TokenTracker] = None,
    ) -> str:
        """Generate a response for non-pipeline intents."""
        try:
            response = await self.llm.ainvoke([
                SystemMessage(content=GREETER_SYSTEM_PROMPT),
                HumanMessage(content=f"[INTENT: {intent}]\nUser message: {user_message}"),
            ])
            if token_tracker:
                token_tracker.record("greeter_response", response)
            return response.content.strip()
        except Exception as e:
            print(f"⚠️ Greeter response failed: {e}")
            return (
                "Workflow Builder is temporarily unavailable. "
                "The intent model service is currently unavailable. Please try again later."
            )

    async def handle(
        self,
        user_message: str,
        current_workflow: Optional[Any] = None,
        simplification_note: Optional[str] = None,
        token_tracker: Optional[TokenTracker] = None,
        abort_event: Optional[asyncio.Event] = None,
    ) -> Dict[str, Any]:
        """
        Main entry point.

        Args:
            user_message:     Latest user message
            current_workflow: SimpleWorkflow object if a session exists (for QUESTION answers)

        Returns:
            {
                "should_proceed": bool,   # True → continue to supervisor pipeline
                "intent":         str,    # Detected intent
                "response":       str | None,  # Reply (None when should_proceed=True)
            }
        """
        intent = await self.classify_intent(
            user_message,
            token_tracker=token_tracker,
        )
        if abort_event and abort_event.is_set():
            return {
                "should_proceed": False,
                "intent": intent,
                "response": None,
                "is_aborted": True,
                "simplification_note": simplification_note,
            }
        print(f"🤝 Greeter: intent = {intent}")

        # ── Forward to pipeline ───────────────────────────────────
        if intent in ("WORKFLOW_REQUEST", "WORKFLOW_MODIFY"):
            return {
                "should_proceed": True,
                "intent": intent,
                "response": None,
                "simplification_note": simplification_note,
            }

        # ── Answer workflow questions locally ─────────────────────
        if intent == "WORKFLOW_QUESTION":
            reply = await self._answer_workflow_question(
                user_message, current_workflow, token_tracker=token_tracker
            )
            return {
                "should_proceed": False,
                "intent": intent,
                "response": reply,
                "simplification_note": simplification_note,
            }

        # ── Greeting / Guide / Out-of-scope → respond here ────────
        reply = await self.respond(
            user_message,
            intent,
            token_tracker=token_tracker,
        )
        return {
            "should_proceed": False,
            "intent": intent,
            "response": reply,
            "simplification_note": simplification_note,
        }

    # .─
    # Helpers
    # .─

    async def _answer_workflow_question(
        self,
        user_message: str,
        workflow: Optional[Any],
        token_tracker: Optional[TokenTracker] = None,
    ) -> str:
        """Dynamically answer any question about the current workflow using the LLM."""

        if workflow is None or not workflow.nodes:
            return (
                """I don't see a workflow file yet. You haven't created a workflow - would you like me to help you build one? Just describe what you'd like your workflow to do (for example: "send me a daily email with weather updates" or "post to Slack when I get a new Gmail message").
"""
            )

        # ── Serialize nodes ───────────────────────────────────────────
        node_lines = []
        for i, node in enumerate(workflow.nodes, 1):
            role = getattr(node, "role", "unknown")
            params = getattr(node, "parameters", {})
            node_lines.append(
                f"  {i}. name={node.name!r}  type={node.type}  role={role}  parameters={params}"
            )

        # ── Serialize connections ─────────────────────────────────────
        connection_lines = []
        edge_count = 0
        for src_name, conn_types in workflow.connections.items():
            for output_type, arrays in conn_types.items():
                for arr in arrays:
                    for conn in (arr or []):
                        edge_count += 1
                        connection_lines.append(
                            f"  {src_name!r} --[{output_type}]--> {conn.node!r}"
                        )

        workflow_context = (
            f"Workflow name: {workflow.name}\n"
            f"Total nodes: {len(workflow.nodes)}\n"
            f"Nodes:\n" + "\n".join(node_lines) + "\n\n"
            f"Total edges: {edge_count}\n"
            f"Connections:\n" + ("\n".join(connection_lines) or "  (none yet)")
        )

        system_prompt = (
            "You are a workflow assistant for an AI-powered workflow builder.\n"
            "The user has a workflow currently being built in their session.\n"
            "Give a direct, user-friendly answer to the exact question they asked.\n"
            "The workflow context contains internal technical data for reference only.\n"
            "Rules:\n"
            "- Start with the answer. Do not begin with a node profile, workflow summary, or metadata list.\n"
            "- For a normal question, answer in 1-2 short sentences using everyday language.\n"
            "- If the user asks about one node, discuss only that node and only the detail they asked for.\n"
            "- Do not mention type, role, raw parameters, IDs, edge counts, or connection syntax unless "
            "the user explicitly asks for technical details, configuration, or connections.\n"
            "- Do not list every known fact about a node. Include only information needed to answer the question.\n"
            "- Give a longer answer or bullets only when the user asks for a list, full explanation, "
            "workflow summary, or technical breakdown.\n"
            "- Be factual. Use only the workflow data provided; do not invent nodes, settings, or connections.\n"
            "- If something is not present in the workflow, say so clearly.\n"
            "- Do not suggest modifications unless the user explicitly asks for them.\n"
            "- Never expose the internal workflow-context format in the answer.\n"
            "- Match the language/style the user writes in (English, Hindi, Hinglish, etc.)."
        )

        try:
            response = await self.llm.ainvoke([
                SystemMessage(content=system_prompt),
                HumanMessage(content=(
                    f"Current workflow state:\n{workflow_context}\n\n"
                    f"User's question: {user_message}"
                )),
            ])
            if token_tracker:
                token_tracker.record("workflow_question", response)
            return clean_model_response(response.content)

        except Exception as e:
            print(f"⚠️ workflow Question response failed: {e}")
            return (
                "Workflow Builder is temporarily unavailable. "
                "The response model service is currently unavailable. Please try again later."
            )
