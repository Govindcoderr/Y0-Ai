import asyncio
import json
import os
import sys
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI

from src.engines.node_search_engine import NodeSearchEngine
from src.prompt.agents.builder_prompt import get_builder_prompt
from src.tools.add_node import create_add_node_tool
from src.tools.connect_nodes import create_connect_nodes_tool
from src.tools.search_nodes import create_search_nodes_tool
from src.tools.validate_workflow import create_validate_workflow_tool
from src.types.workflow import SimpleWorkflow
from utils.es_utils.node_loader import fetch_nodes_from_api
from src.utils.workflow_analysis import count_connections

load_dotenv()

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


Q0_CHAT_URL = os.getenv("Q0_tools_URL", "").strip()
Q0_MODEL = os.getenv("Q0_MODEL", "gpt-oss-120b").strip()


def _openai_base_url_from_chat_url(chat_url: str) -> str:
    chat_url = chat_url.rstrip("/")
    suffix = "/chat/completions"
    if chat_url.endswith(suffix):
        return chat_url[: -len(suffix)]
    return chat_url


def _format_available_nodes(search_engine: NodeSearchEngine) -> str:
    all_nodes = search_engine.get_all_node_names()
    groups = {
        "Triggers": [n["name"] for n in all_nodes if n["nodeType"] == "trigger"],
        "Actions": [n["name"] for n in all_nodes if n["nodeType"] == "action"],
        "Conditionals": [n["name"] for n in all_nodes if n["nodeType"] == "conditional"],
        "Transformations": [n["name"] for n in all_nodes if n["nodeType"] == "transformation"],
    }

    return "\n".join(
        f"{label}: {', '.join(names)}"
        for label, names in groups.items()
        if names
    )


def _tool_map(tools: list[Any]) -> dict[str, Any]:
    return {tool.name: tool for tool in tools}


async def run_native_langchain_builder_test(
    user_prompt: str,
    max_iterations: int = 12,
) -> None:
    """
    Native LangChain tool-binding test for Q0_tools_URL.

    This file intentionally does not contain a manual node catalog.
    Nodes come from NODES_API_URL, schemas come from LangChain @tool factories,
    and model tool calls come from llm.bind_tools(...).
    """
    if not Q0_CHAT_URL:
        raise RuntimeError("Please set Q0_tools_URL in your .env file.")

    print("=== Native LangChain Tool Binding Builder Test ===")
    print(f"Q0 chat URL: {Q0_CHAT_URL}")
    print(f"Q0 model: {Q0_MODEL}")

    node_types = await fetch_nodes_from_api()
    if not node_types:
        print("Could not load node types from NODES_API_URL.")
        print("Clear issue: this native test requires real node data and has no manual fallback.")
        return

    search_engine = NodeSearchEngine(node_types)
    workflow = SimpleWorkflow(name="Native LangChain Builder Test")

    connect_by_name, connect_by_id = create_connect_nodes_tool(workflow)
    tools = [
        create_search_nodes_tool(search_engine),
        create_add_node_tool(workflow, search_engine),
        connect_by_name,
        connect_by_id,
        create_validate_workflow_tool(workflow),
    ]
    tools_by_name = _tool_map(tools)

    print(f"Loaded real node types: {len(node_types)}")
    print(f"Bound LangChain tools: {', '.join(tools_by_name)}")

    llm = ChatOpenAI(
        model=Q0_MODEL,
        base_url=_openai_base_url_from_chat_url(Q0_CHAT_URL),
        api_key=os.getenv("Q0_API_KEY", "dummy"),
        temperature=0,
        max_tokens=2048,
    )
    llm_with_tools = llm.bind_tools(tools)

    messages = [
        SystemMessage(
            content=(
                get_builder_prompt()
                + "\n\nNATIVE LANGCHAIN TOOL CALLING RULES:\n"
                + "- Use the bound tools directly; do not print JSON tool calls as text.\n"
                + "- The actual tool schemas are provided by LangChain.\n"
                + "- For connect_nodes_by_name use source_node_name and target_node_name.\n"
                + "- Call validate_workflow once after nodes are added and connected.\n"
            )
        ),
        HumanMessage(
            content=(
                "Build the workflow now.\n\n"
                f"AVAILABLE NODES:\n{_format_available_nodes(search_engine)}\n\n"
                f"USER REQUEST:\n{user_prompt}"
            )
        ),
    ]

    validation_passed = False

    for iteration in range(1, max_iterations + 1):
        print(f"\n--- LLM call {iteration} ---")

        try:
            response = llm_with_tools.invoke(messages)
        except Exception as exc:
            error_text = str(exc)
            if "500" in error_text or "InternalServerError" in type(exc).__name__:
                print("Native LangChain tool calling is NOT supported by this endpoint right now.")
                print("Clear issue: Q0 returned HTTP 500 for an OpenAI-style tools payload.")
                print("Fix the Triton/vLLM OpenAI wrapper so it supports tools/tool_choice.")
            else:
                print("Native LangChain tool binding request failed.")
            print(f"Raw error: {exc}")
            return

        messages.append(response)
        tool_calls = getattr(response, "tool_calls", None) or []

        if response.content:
            print(response.content)
        print(f"tool_calls returned: {len(tool_calls)}")

        if not tool_calls:
            break

        for call in tool_calls:
            tool_name = call.get("name")
            tool_args = call.get("args", {})
            tool_call_id = call.get("id")
            tool = tools_by_name.get(tool_name)

            if not tool:
                result = f"Tool '{tool_name}' not found. Available: {list(tools_by_name)}"
            else:
                result = tool.invoke(tool_args)

            print(f"\nTool executed: {tool_name}")
            print(result)

            messages.append(
                ToolMessage(
                    content=str(result),
                    tool_call_id=tool_call_id,
                )
            )

            if tool_name == "validate_workflow" and "Validation passed" in str(result):
                validation_passed = True

        if validation_passed:
            print("\nValidation passed. Stopping native tool loop.")
            break

    print("\n=== Workflow State ===")
    print(json.dumps(workflow.to_dict(), indent=2))

    if workflow.nodes:
        connection_count = count_connections(workflow)
        print(
            f"\nResult: built {len(workflow.nodes)} node(s) "
            f"and {connection_count} connection(s)."
        )
    else:
        print("\nResult: no workflow nodes were created.")


if __name__ == "__main__":
    prompt = (
        "Create a workflow that sends me a daily weather report at 7am. via telegram and"
    )
    asyncio.run(run_native_langchain_builder_test(prompt))
