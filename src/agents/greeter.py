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
            print(f"⚠️  Greeter response failed: {e}")
            return "Hello! I'm your Workflow Builder assistant. Describe the automation you'd like to build!"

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
            print(f"⚠️  Workflow question LLM call failed: {e}")
            return (
                "I couldn't answer that workflow question right now. "
                "Please try asking it again."
            )







# # src/agents/greeter.py
# """
# GreeterAgent — Pipeline's 1st Agent  (Production-Grade)

# Changes vs previous version:
#   1. Input validation is handled UPSTREAM (in main.py) via validate_input().
#      Greeter no longer needs to detect illegal content — it never sees bad prompts.
#   2. Intent classifier prompt tightened: clearer rules, fewer false positives.
#   3. WORKFLOW_MODIFY intent now checks whether a current workflow actually exists
#      before proceeding — prevents phantom modification attempts.
#   4. Greeter response for OUT_OF_SCOPE now mentions what Y-Zero *can* do
#      (mirrors n8n pattern of offering a redirection).
#   5. Added WORKFLOW_QUESTION handler for richer structured answers.
#   6. Added `_is_valid_workflow_modify()` guard.
#   7. `classify_intent()` is now async-safe with a hard timeout guard.
# """

# from __future__ import annotations

# import asyncio
# from typing import Any, Dict, Optional

# from langchain_core.language_models import BaseChatModel
# from langchain_core.messages import HumanMessage, SystemMessage

# # ─────────────────────────────────────────────────────────────────────────────
# # Intent classifier prompt
# # ─────────────────────────────────────────────────────────────────────────────

# INTENT_SYSTEM_PROMPT = """You are an intent classifier for an AI Workflow Builder tool called Y-Zero.

# Classify the user's message into EXACTLY ONE category. Respond with ONLY the category name — no explanation.

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# CATEGORIES
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# 1. GREETING
#    User is saying hi/hello OR asking HOW to use the tool (not requesting an actual build).
#    Key signal: message starts with greeting words OR asks "how can I / how do I / what can you do"
#    Examples:
#      "hi", "hello there", "hey"
#      "hi how can I build a workflow"         ← GREETING (asking HOW, not requesting)
#      "hiii how I CAN BUILD A WORKFLOW"       ← GREETING
#      "hello, how does this work?"            ← GREETING
#      "what can you do?"                      ← GREETING (capability question)
#      "hey what can you help me with"         ← GREETING

# 2. GUIDE_REQUEST
#    User wants to understand capabilities without a greeting and without a specific task.
#    Key signal: "explain", "guide me", "what is this", "what workflows can you build"
#    Examples:
#      "explain how to use this"
#      "guide me through the process"
#      "what is Y-Zero?"
#      "what kinds of workflows can you build?"

# 3. WORKFLOW_REQUEST
#    User describes a SPECIFIC automation task to build — concrete services, actions, data.
#    Key signal: verbs like "create", "build", "make", "set up" + specific tool names or actions.
#    Examples:
#      "create a workflow that sends email every morning at 9am"
#      "build automation that posts to Slack when I get a webhook"
#      "send daily Telegram message to my mom at 8am"
#      "fetch weather data hourly and save it to a spreadsheet"
#      "monitor GitHub issues and notify via WhatsApp"

# 4. WORKFLOW_MODIFY
#    User wants to CHANGE, ADD TO, or REMOVE FROM an existing workflow in the session.
#    Key signal: references existing nodes/flow with modification verbs.
#    Examples:
#      "add a Slack node after the Telegram node"
#      "remove the email node"
#      "change the schedule to 8am"
#      "also send to WhatsApp"
#      "delete the last node"
#      "update the message text"
#      "replace the HTTP node with a GraphQL node"

# 5. WORKFLOW_QUESTION
#    User is asking ABOUT the current workflow state — not modifying it.
#    Examples:
#      "what nodes do I have?"
#      "show me the workflow"
#      "how many connections are there?"
#      "is the workflow valid?"
#      "describe what I have so far"

# 6. OUT_OF_SCOPE
#    Completely unrelated to workflow automation.
#    Examples:
#      "write a poem", "what's the weather", "tell me a joke"
#      "help me with my homework", "what's the news today?"
#      "cook pasta recipe", "who won the football match?"

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# CRITICAL DECISION RULES
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# • "how can I build" / "how do I create" / "how to make"  →  GREETING  (asking HOW, not requesting)
# • "build a workflow that [specific task]"                 →  WORKFLOW_REQUEST
# • Message has both greeting + question about the tool     →  always GREETING
# • Modification verb + reference to existing flow          →  WORKFLOW_MODIFY
# • Question about current state / structure               →  WORKFLOW_QUESTION
# • Specific named service + concrete action               →  WORKFLOW_REQUEST

# Respond with ONLY ONE WORD from: GREETING, GUIDE_REQUEST, WORKFLOW_REQUEST, WORKFLOW_MODIFY, WORKFLOW_QUESTION, OUT_OF_SCOPE
# """

# # ─────────────────────────────────────────────────────────────────────────────
# # Greeter response prompt
# # ─────────────────────────────────────────────────────────────────────────────

# GREETER_SYSTEM_PROMPT = """You are the friendly front-desk assistant for Y-Zero, an AI-powered Workflow Builder.

# YOUR ROLE: First point of contact. Greet users, explain capabilities, guide them on usage.

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# RESPONSE TEMPLATES BY INTENT
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# [INTENT: GREETING]
# Respond exactly like this (no deviation):
# Hi there! 👋
# How can I help you with Y-Zero workflow automation today?

# Whether you want to:
# - Build a new workflow from scratch
# - Connect different apps and services
# - Automate a repetitive task
# - Integrate AI into your processes

# Just describe what you'd like to automate!


# [INTENT: GUIDE_REQUEST]
# Explain what Y-Zero does, give 3-4 concrete workflow examples, and end with a prompt.
# Keep it under 120 words. No emojis except 1-2 max.

# What Y-Zero can build:
# - Scheduled automations (e.g. "every morning at 9am, fetch news and send to Slack")
# - Webhook-triggered flows (e.g. "when a form is submitted, save to database and email")
# - API chains (e.g. "call weather API → process with OpenAI → send via Gmail")
# - Conditional routing (e.g. "if priority is high, alert team; else log to sheet")
# - Multi-step pipelines with branching logic

# Just describe your automation in plain English. You can refine iteratively.
# What would you like to automate?


# [INTENT: OUT_OF_SCOPE]
# Be brief and helpful. Acknowledge you can't help with their request, then offer a
# RELATED automation workflow idea if one exists. Keep it under 80 words.

# Pattern:
# "I'm built specifically for workflow automation, so I can't [their request].
# However, if you're interested in automating [related automation idea], I can help with that.
# For example: [concrete example]. Would you like to try that?"

# If no related automation exists: "I'm built specifically for workflow automation.
# Describe what you'd like to automate and I'll build it for you."


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# STYLE RULES (ALWAYS)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# - Match the user's language (English, Hindi, Hinglish — mirror their style)
# - No emojis unless explicitly in the template above
# - No corporate jargon
# - Be concise — under 150 words for any response
# - Always end with a clear next-step prompt for the user
# """

# # ─────────────────────────────────────────────────────────────────────────────
# # GreeterAgent
# # ─────────────────────────────────────────────────────────────────────────────

# class GreeterAgent:
#     """
#     First agent in the Y-Zero pipeline.

#     Responsibilities:
#     - Classify user intent (6 categories)
#     - Handle non-workflow intents locally (GREETING, GUIDE_REQUEST, OUT_OF_SCOPE,
#       WORKFLOW_QUESTION)
#     - Forward WORKFLOW_REQUEST and WORKFLOW_MODIFY to the supervisor pipeline

#     NOTE: Content safety and input validation are handled upstream in main.py
#     before this agent is called. Greeter does NOT re-validate input.
#     """

#     PIPELINE_INTENTS = {"WORKFLOW_REQUEST", "WORKFLOW_MODIFY"}
#     LOCAL_INTENTS    = {"GREETING", "GUIDE_REQUEST", "OUT_OF_SCOPE", "WORKFLOW_QUESTION"}
#     VALID_INTENTS    = PIPELINE_INTENTS | LOCAL_INTENTS

#     def __init__(self, llm: BaseChatModel):
#         self.llm = llm

#     # ──────────────────────────────────────────────────────────────
#     # Public API
#     # ──────────────────────────────────────────────────────────────

#     async def classify_intent(self, user_message: str) -> str:
#         """
#         Classify user intent.

#         Returns one of:
#           GREETING | GUIDE_REQUEST | WORKFLOW_REQUEST |
#           WORKFLOW_MODIFY | WORKFLOW_QUESTION | OUT_OF_SCOPE

#         Falls back to WORKFLOW_REQUEST on any LLM error (safe default).
#         """
#         try:
#             response = await asyncio.wait_for(
#                 self.llm.ainvoke([
#                     SystemMessage(content=INTENT_SYSTEM_PROMPT),
#                     HumanMessage(content=user_message),
#                 ]),
#                 timeout=15.0,  # 15-second hard timeout
#             )
#             intent = response.content.strip().upper()
#         except asyncio.TimeoutError:
#             print("⚠️  Greeter intent classification timed out — defaulting to WORKFLOW_REQUEST")
#             return "WORKFLOW_REQUEST"
#         except Exception as e:
#             print(f"⚠️  Intent classification failed: {e} — defaulting to WORKFLOW_REQUEST")
#             return "WORKFLOW_REQUEST"

#         # Extract just the first word in case LLM added explanation
#         first_word = intent.split()[0] if intent else ""
#         return first_word if first_word in self.VALID_INTENTS else "WORKFLOW_REQUEST"

#     async def respond(self, user_message: str, intent: str) -> str:
#         """Generate a response for non-pipeline intents (local handling)."""
#         try:
#             response = await asyncio.wait_for(
#                 self.llm.ainvoke([
#                     SystemMessage(content=GREETER_SYSTEM_PROMPT),
#                     HumanMessage(content=f"[INTENT: {intent}]\nUser message: {user_message}"),
#                 ]),
#                 timeout=20.0,
#             )
#             return response.content.strip()
#         except Exception as e:
#             print(f"⚠️  Greeter response failed: {e}")
#             return (
#                 "Hello! I'm your Y-Zero Workflow Builder assistant. "
#                 "Describe the automation you'd like to build and I'll get started!"
#             )

#     async def handle(
#         self,
#         user_message: str,
#         current_workflow: Optional[Any] = None,
#         simplification_note: Optional[str] = None,
#     ) -> Dict[str, Any]:
#         """
#         Main entry point.

#         Args:
#             user_message:        Validated (and possibly simplified) user message
#             current_workflow:    SimpleWorkflow object if session has one (for QUESTION answers)
#             simplification_note: Note from input_validator if prompt was simplified

#         Returns:
#             {
#                 "should_proceed":      bool,        # True → supervisor pipeline
#                 "intent":              str,         # Detected intent
#                 "response":            str | None,  # Reply text (None when proceeding)
#                 "simplification_note": str | None,  # Pass-through to frontend
#             }
#         """
#         intent = await self.classify_intent(user_message)
#         print(f"🤝 Greeter: intent = {intent}")

#         # ── WORKFLOW_MODIFY guard: no existing workflow → treat as WORKFLOW_REQUEST ──
#         if intent == "WORKFLOW_MODIFY" and not self._has_nodes(current_workflow):
#             print("   → WORKFLOW_MODIFY with no existing workflow — treating as WORKFLOW_REQUEST")
#             intent = "WORKFLOW_REQUEST"

#         # ── Forward to pipeline ───────────────────────────────────────────────
#         if intent in self.PIPELINE_INTENTS:
#             return {
#                 "should_proceed":      True,
#                 "intent":              intent,
#                 "response":            None,
#                 "simplification_note": simplification_note,
#             }

#         # ── WORKFLOW_QUESTION — answer locally without full pipeline ──────────
#         if intent == "WORKFLOW_QUESTION":
#             reply = self._answer_workflow_question(current_workflow)
#             return {
#                 "should_proceed":      False,
#                 "intent":              intent,
#                 "response":            reply,
#                 "simplification_note": simplification_note,
#             }

#         # ── GREETING / GUIDE_REQUEST / OUT_OF_SCOPE — respond here ───────────
#         reply = await self.respond(user_message, intent)
#         return {
#             "should_proceed":      False,
#             "intent":              intent,
#             "response":            reply,
#             "simplification_note": simplification_note,
#         }

#     # ──────────────────────────────────────────────────────────────
#     # Helpers
#     # ──────────────────────────────────────────────────────────────

#     @staticmethod
#     def _has_nodes(workflow: Optional[Any]) -> bool:
#         """Return True if the workflow object has at least one node."""
#         if workflow is None:
#             return False
#         nodes = getattr(workflow, "nodes", None)
#         return bool(nodes)

#     def _answer_workflow_question(self, workflow: Optional[Any]) -> str:
#         """Build a human-readable answer about current workflow state."""
#         if not self._has_nodes(workflow):
#             return (
#                 "No workflow has been built yet in this session.\n"
#                 "Describe what you'd like to automate and I'll build it for you!"
#             )

#         nodes = workflow.nodes
#         lines = [f"**Current Workflow** — {len(nodes)} node(s):\n"]

#         for i, node in enumerate(nodes, 1):
#             role_tag = ""
#             role = getattr(node, "role", None)
#             if role:
#                 role_tag = f" [{role}]"
#             lines.append(f"  {i}. **{node.name}** (`{node.type}`){role_tag}")

#         # Connection summary
#         connections = getattr(workflow, "connections", {})
#         edge_count = sum(
#             len(arr)
#             for conn_types in connections.values()
#             for arrays in conn_types.values()
#             for arr in arrays
#         )
#         lines.append(f"\n**Connections:** {edge_count} edge(s)")

#         # Flow summary if linear
#         if len(nodes) <= 8:
#             flow = " → ".join(n.name for n in nodes)
#             lines.append(f"\n**Flow:** {flow}")

#         lines.append("\nYou can:")
#         lines.append('  • Add nodes: "Add a Slack node after the Telegram node"')
#         lines.append('  • Remove nodes: "Remove the email node"')
#         lines.append('  • Update: "Change the schedule to every morning at 7am"')

#         return "\n".join(lines)
