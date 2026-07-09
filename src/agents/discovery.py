# agents/discovery.py
from langchain_core.messages import SystemMessage, HumanMessage
from langchain_core.language_models import BaseChatModel
from langsmith import traceable
from src.chains.categorization import categorize_prompt
from src.chains.intent_generation import generate_intent
from src.types.best_practices import get_best_practices
from typing import Dict, Any, Optional
import asyncio
from src.tracker.token_tracker import TokenTracker


class DiscoveryAgent:
    """Agent responsible for analyzing user intent and categorizing workflow type"""
    
    def __init__(self, llm: BaseChatModel):
        self.llm = llm
    @traceable(name="discovery_agent")
    async def analyze(
        self,
        user_prompt: str,
        token_tracker: Optional[TokenTracker] = None,
        abort_event: Optional[asyncio.Event] = None,
    ) -> Dict[str, Any]:
        """Analyze user prompt and categorize workflow"""
        
        # Generate intent
        intent = await generate_intent(
            self.llm,
            user_prompt,
            token_tracker=token_tracker,
        )

        if abort_event and abort_event.is_set():
            return {"is_aborted": True}
        
        # Categorize prompt
        categorization = await categorize_prompt(
            self.llm,
            user_prompt,
            token_tracker=token_tracker,
        )

        if abort_event and abort_event.is_set():
            return {"is_aborted": True}
        
        # Get best practices (simplified - in production would fetch from knowledge base)
        best_practices = get_best_practices(self, categorization.techniques)
        print(f"Best practices for techniques:{best_practices}")
        return {
            "intent": intent,
            "categorization": categorization,
            "best_practices": best_practices,
            "summary": f"Identified techniques: {', '.join([t.value for t in categorization.techniques])}"
        }

   