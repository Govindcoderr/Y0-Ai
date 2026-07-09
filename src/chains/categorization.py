
# chains/categorization.py
import json
import re
from langchain_core.language_models import BaseChatModel
from typing import List, Optional
from ..types.categorization import WorkflowTechnique, PromptCategorization, TECHNIQUE_DESCRIPTIONS
from src.tracker.token_tracker import TokenTracker
from langchain_core.messages import SystemMessage, HumanMessage


def _extract_json(text: str) -> dict:
    """Extract first JSON object from LLM response."""
    text = re.sub(r"```(?:json)?", "", text).replace("```", "").strip()
    match = re.search(r"\{.*?\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass
    return {}


def _normalize_techniques(raw_techniques) -> List[WorkflowTechnique]:
    if isinstance(raw_techniques, str):
        raw_techniques = [raw_techniques]
    elif not isinstance(raw_techniques, list):
        raw_techniques = []

    techniques = []
    for technique in raw_techniques:
        try:
            techniques.append(WorkflowTechnique(technique))
        except ValueError:
            pass
    return techniques


async def categorize_prompt(
    llm: BaseChatModel,
    user_prompt: str,
    token_tracker: Optional[TokenTracker] = None,
) -> PromptCategorization:
    """Categorize user prompt into workflow techniques using plain JSON output."""

    techniques_text = "\n".join(
        f"- {tech.value}: {desc}" for tech, desc in TECHNIQUE_DESCRIPTIONS.items()
    )
    valid_values = [t.value for t in WorkflowTechnique]

    system_prompt = f"""You are a workflow automation analyzer.
Identify which techniques are needed for the user's request.

Available techniques:
{techniques_text}

Respond with ONLY a valid JSON object — no markdown, no explanation:
{{
  "techniques": ["technique1", "technique2"],
  "confidence": 0.9,
  "reasoning": "brief explanation"
}}
techniques must be values from: {valid_values}"""


    try:
        
        result = await llm.ainvoke([
            SystemMessage(content=system_prompt),
             HumanMessage(content=user_prompt),
            ])

        if token_tracker:
            token_tracker.record("discovery_categorization", result)

        content = result.content if hasattr(result, "content") else str(result)
        data = _extract_json(content)

        techniques = _normalize_techniques(data.get("techniques", []))

        return PromptCategorization(
            techniques=techniques or [WorkflowTechnique.API_INTEGRATION],
            confidence=float(data.get("confidence", 0.7)),
            reasoning=data.get("reasoning", ""),
        )
    except Exception as e:
        return PromptCategorization(
            techniques=[WorkflowTechnique.API_INTEGRATION],
            confidence=0.5,
            reasoning=f"Fallback due to error: {e}",
        )
