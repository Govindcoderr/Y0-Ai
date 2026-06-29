
# state/workflow_state.py
from typing import TypedDict, List, Dict, Any, Annotated, Optional
from langgraph.graph import add_messages

from src.tracker.token_tracker import TokenTracker
from ..types.categorization import PromptCategorization
from ..types.workflow import SimpleWorkflow
from ..types.coordination import CoordinationLogEntry
import operator


def merge_logs(left: List, right: List) -> List:
    """Append new log entries to existing ones."""
    return left + right


def merge_dicts(left: Dict, right: Dict) -> Dict:
    """Merge two dicts, right takes precedence."""
    return {**left, **right}


class WorkflowState(TypedDict):

    session_id: str          # ADD THIS LINE at the top of fields
    
    # Core workflow - stored as a dict to be serializable by LangGraph
    workflow_json: SimpleWorkflow

    #conversation_context: Optional[Dict[str, Any]]  # Store conversation context in state for access by agents/tools
    conversation_context: Dict[str, Any]

    # ── Greeter Agent fields (NEW) 
    # True  → user sent a real workflow request → proceed to supervisor pipeline
    # False → greeter handled the response (greeting/guide/out-of-scope) → END
    greeter_proceed: bool

    # Detected intent: GREETING | GUIDE_REQUEST | WORKFLOW_REQUEST | OUT_OF_SCOPE
    greeter_intent: Optional[str]


    # Categorization
    categorization: Optional[PromptCategorization]

    # Best practices
    best_practices: Optional[str]

    # Structured intent extracted during discovery
    workflow_intent: Optional[Any]

    # Node configurations from examples
    node_configurations: Dict[str, List[Any]]

    # Messages - uses LangGraph reducer
    messages: Annotated[List[Any], add_messages]

    # Coordination log - uses append reducer
    coordination_log: Annotated[List[CoordinationLogEntry], merge_logs]

    # Available node types
    available_node_types: List[Dict[str, Any]]

    # Conversation history
    conversation_summary: Optional[str]

    # Next agent decision from supervisor
    next_agent: str

    token_tracker: TokenTracker  

    abort_event: Optional[Any] 
    is_aborted: bool


def create_initial_state(existing_workflow:Optional[SimpleWorkflow]=None) -> WorkflowState:
    return {
        "session_id": "default",  
        # Greeter defaults (NEW)
        "greeter_proceed": False,       # will be set by greeter node
        "greeter_intent": None,         # will be set by greeter node

        "workflow_json": existing_workflow or SimpleWorkflow(name="New Workflow"),
        "conversation_context": {},
        "categorization": None,
        "best_practices": None,
        "workflow_intent": None,
        "node_configurations": {},
        "messages": [],
        "coordination_log": [],
        "available_node_types": [],
        "conversation_summary": None,
        "next_agent": "discovery",
        "token_tracker": TokenTracker(),
        "abort_event": None,  # Initialize abort_event as None
        "is_aborted": False,
    }
