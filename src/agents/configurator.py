# agents/configurator.py
from langchain_core.language_models import BaseChatModel
from typing import Dict, Any, List

from langsmith import traceable
from src.utils.workflow_analysis import find_setup_issues

class ConfiguratorAgent:
    """Agent responsible for configuring node parameters"""
    
    def __init__(self, llm: BaseChatModel, tools: List[Any]):
        self.llm = llm
        self.tools = tools
    
    @traceable(name="configurator_agent")
    async def configure_workflow(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """Report user-supplied setup still required without inventing values."""
        workflow = state["workflow_json"]
        
        # Identify nodes needing configuration
        def _has_placeholder(value) -> bool:
            if isinstance(value, str):
                upper = value.upper()
                return (
                    "YOUR_" in upper
                    or "API.EXAMPLE.COM" in upper
                    or value.strip() in ("{{path}}", "{{ path }}")
                )
            if isinstance(value, dict):
                return any(_has_placeholder(v) for v in value.values())
            if isinstance(value, list):
                return any(_has_placeholder(v) for v in value)
            return False

        def _needs_config(node) -> bool:
            if not node.parameters:
                return True
            if _has_placeholder(node.parameters):
                return True
            
            node_type = (node.type or "").upper()
            if node_type in ("IF", "SWITCH"):
                conds = node.parameters.get("conditions", {})
                values = conds.get("value", []) if isinstance(conds, dict) else conds
                if not values:
                    return True
                # check if any condition row is still empty/None
                return any(
                    not row.get("value1") or not row.get("operator")
                    for row in values
                    if isinstance(row, dict)
                )
            return False

        nodes_to_configure = [node for node in workflow.nodes if _needs_config(node)]

        
        setup_issues = find_setup_issues(workflow)

        if not nodes_to_configure and not setup_issues:
            return {
                "summary": "All nodes are already configured",
                "nodes_configured": 0,
                "nodes_pending_setup": 0,
            }

        pending_nodes = list(dict.fromkeys(node.name for node in nodes_to_configure))
        lines = ["Workflow draft created. User setup is still required before execution."]
        if pending_nodes:
            lines.append("Nodes pending setup: " + ", ".join(pending_nodes))
        lines.extend(f"- {issue}" for issue in setup_issues)

        return {
            "summary": "\n".join(lines),
            "nodes_configured": 0,
            "nodes_pending_setup": len(pending_nodes),
        }
    
    def _create_workflow_summary(self, workflow) -> str:
        """Create workflow summary"""
        summary = [f"Workflow: {workflow.name}"]
        summary.append(f"Total nodes: {len(workflow.nodes)}")
        
        if workflow.nodes:
            summary.append("Nodes:")
            for node in workflow.nodes:
                summary.append(f"  - {node.name} ({node.type})")
        
        return "\n".join(summary)
