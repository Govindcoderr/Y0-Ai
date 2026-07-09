# backend/chains/configuration_intent.py
"""
Configuration Intent Extraction — Y0

ONE LLM call that converts the user's original request into structured,
per-node field values. This becomes the single source of truth for
parameter resolution — the Configurator never re-parses the raw prompt
per node, keeping token usage flat regardless of workflow size.

Only fields the resolver couldn't already fill deterministically are asked
for, and only fields explicitly requested per node are returned — this keeps
the LLM from inventing unrelated parameters.
"""
from __future__ import annotations
import json
import re
from typing import Any, Dict, List, Optional

from langchain_core.prompts import ChatPromptTemplate
from langchain_core.language_models import BaseChatModel

from src.tracker.token_tracker import TokenTracker


def _extract_json(text: str) -> dict:
    text = re.sub(r"```(?:json)?", "", text).replace("```", "").strip()
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass
    return {}


async def extract_configuration_intent(
    llm: BaseChatModel,
    user_prompt: str,
    node_specs: List[Dict[str, Any]],
    token_tracker: Optional[TokenTracker] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    node_specs: [
        {"name": "Send Alert", "type": "SLACK",
         "pattern_fields": ["channel"], "llm_fields": ["message"]},
        ...
    ]

    Returns: { node_name: { field_name: value, ... }, ... }

    If a node needs no pattern/llm fields it's simply omitted from the prompt
    entirely — zero extra tokens spent on nodes the rule engine already solved.
    """
    spec_lines = []
    for spec in node_specs:
        fields = spec.get("pattern_fields", []) + spec.get("llm_fields", [])
        if not fields:
            continue
        spec_lines.append(f'- "{spec["name"]}" ({spec["type"]}): fields needed = {fields}')

    if not spec_lines:
        return {}

    prompt = ChatPromptTemplate.from_messages([
        ("system", """You extract configuration values for workflow nodes from a user's request.

For each node listed below, provide ONLY the requested fields, using information
explicitly present or clearly implied in the user's request.

If a value is not stated, OMIT that field entirely — never invent emails,
channel names, URLs, recipients, or business content that isn't in the request.

For message/body/content/prompt fields, write natural, ready-to-send text that
matches the user's stated intent — do not pad with unrelated commentary.

Respond with ONLY valid JSON, no markdown, no explanation, in this exact shape:
{{
  "Node Name": {{ "field_name": "value" }},
  "Other Node Name": {{ "field_name": "value" }}
}}

Nodes and fields needed:
""" + "\n".join(spec_lines)),
        ("human", "{user_prompt}"),
    ])

    try:
        chain = prompt | llm
        result = await chain.ainvoke({"user_prompt": user_prompt})
        if token_tracker:
            token_tracker.record("configurator_intent", result)
        content = result.content if hasattr(result, "content") else str(result)
        data = _extract_json(content) 
        # print(f"⚡  Configuration intent extracted: {data}")
        return data if isinstance(data, dict) else {}
    except Exception as e:
        print(f"⚠️  Failed to extract configuration intent: {e}")
        return {}