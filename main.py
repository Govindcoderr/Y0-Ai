
# main.py - FastAPI Backend 
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
import json
import os
from dotenv import load_dotenv
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
import httpx
from src.error_handle.error_classifier import classify_llm_error, error_user_message
from src.error_handle.error_classifier import make_error_payload
from src.error_handle.exceptions import YZeroError
from src.utils.es_utils.node_loader import fetch_nodes_from_api
# from src.utils.node_normalizer import load_and_normalize_nodes
from src.utils.es_utils.es_indexer import reindex_all
from src.utils.es_utils.es_loader import load_nodes_from_es
from src.utils.config import Config
from src.utils.workflow_analysis import clean_model_response
from fastapi.responses import StreamingResponse
from src.tracker.stream_tracker import get_or_create_queue, drop_queue, StepStatus ,emit
import asyncio
import time

from src.tracker.token_tracker import TokenTracker 
from src.inpul_layer.input_validator import (
    validate_input,
    ValidationStatus,
    get_validation_error_response,
)
from submain import WorkflowBuilderOrchestrator

load_dotenv()



# # Load node types locally
# try:
#     with open("node_types.json", "r", encoding="utf-8") as f:
#         NODE_TYPES = json.load(f)
#     print(f"✅ Loaded {len(NODE_TYPES)} node types")
# except FileNotFoundError:
#     print("⚠️  node_types.json not found, using empty list")
#     NODE_TYPES = []

# BAAD MEIN (naya code):
# from src.utils.node_normalizer import load_and_normalize_nodes

# NODE_TYPES = load_and_normalize_nodes()
# print(f"✅ Loaded {len(NODE_TYPES)} node types")

@dataclass
class ActiveRun:
    abort_event: asyncio.Event
    token_tracker: TokenTracker
    workflow_task: Optional[asyncio.Task] = None
    status: str = "running"
    abort_reason: Optional[str] = None
    started_at: float = 0.0


ACTIVE_RUNS: Dict[str, ActiveRun] = {}
orchestrator: Optional[WorkflowBuilderOrchestrator] = None

@asynccontextmanager
async def lifespan(app: FastAPI):
    global orchestrator

    NODE_TYPES = []

    # ── STEP 1: API se load karo (PRIMARY SOURCE) ─────────────────
    nodes_api_url = Config.NODES_API_URL

    if nodes_api_url:
        NODE_TYPES = await fetch_nodes_from_api(nodes_api_url)
        print(f"♾️ API nodes: {len(NODE_TYPES)}")

    # ── STEP 2: fallback to ES agar API fail ho ──────────────────
    if not NODE_TYPES:
        print("⚠️ API failed — loading from Elasticsearch")
        NODE_TYPES = await load_nodes_from_es()
        print(f"📦 ES nodes: {len(NODE_TYPES)}")

    if not NODE_TYPES:
        raise RuntimeError("❌ No nodes available from API or Elasticsearch")

    # ── STEP 3: Orchestrator init ────────────────────────────────
    try:
        api_key = Config.GROQ_API_KEY
        if not api_key:
            raise ValueError("GROQ_API_KEY not set")

        orchestrator = WorkflowBuilderOrchestrator(
            api_key=api_key,
            node_types=NODE_TYPES
        )
        print("✅ Orchestrator initialized successfully")

    except Exception as e:
        print(f"❌ Orchestrator init failed: {e}")
        raise

    # ── STEP 4: ALWAYS sync ES from API (IMPORTANT FIX) ──────────
    try:
        await reindex_all(orchestrator.search_engine, NODE_TYPES)
    except Exception as e:
        print(f"⚠️ ES reindex skipped: {e}")

    try:
        warmup_ask_services()
    except Exception as e:
        print(f"⚠️ Ask warmup skipped: {e}")

    yield

    orchestrator = None
    print("🔄 Orchestrator shutdown complete")

app = FastAPI(
    title="Workflow Builder API",
    description="AI-powered workflow builder",
    version="2.0.0",
    lifespan=lifespan,
)

origins = [origin.strip() for origin in Config.CORS_ORIGINS if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ------------------------------------------------------------------
# Pydantic models
# ------------------------------------------------------------------

class WorkflowRequest(BaseModel):
    message: str
    session_id: Optional[str] = None
    conversation_context: Optional[Dict[str, Any]] = None
    current_workflow: Optional[Dict[str, Any]] = None
    

class HandleBoundItem(BaseModel):
    id: str
    type: str
    nodeId: str
    position: str
    x: float
    y: float
    width: int
    height: int


class HandleBounds(BaseModel):
    source: List[HandleBoundItem]
    target: Optional[List[HandleBoundItem]] = None


class NodeData(BaseModel):
    icon: str
    color: str
    label: str
    value: Dict[str, Any]
    actionId: str
    operation: Optional[str] = None
    description: str
    resourceName: Optional[str] = None


class NodeOut(BaseModel):
    id: str
    type: str
    dimensions: Dict[str, Any]
    computedPosition: Dict[str, Any]
    handleBounds: HandleBounds
    selectable: bool
    selected: bool
    dragging: bool
    resizing: bool
    initialized: bool
    isParent: bool
    position: Dict[str, Any]
    data: NodeData
    events: Dict[str, Any]
    parameters: Dict[str, Any]
    nodeTypeActions: Optional[str] = None


class EdgeOut(BaseModel):
    id: str
    type: str
    source: str
    target: str
    sourceHandle: str
    targetHandle: str
    sourceX: Optional[float] = None
    sourceY: Optional[float] = None
    targetX: Optional[float] = None
    targetY: Optional[float] = None


class WorkflowResponse(BaseModel):
    id: int
    name: str
    nodes: List[NodeOut]
    edges: List[EdgeOut]
    viewport: Dict[str, Any]
    publish: int
    response: str
    session_id: str
    token_usage: Dict[str, Any] = {}

class HealthResponse(BaseModel):
    status: str
    message: str

class WorkflowState(BaseModel):
    session_id: str 

# Helper: extract last assistant message from LangGraph state   

def extract_assistant_message(result: dict, fallback: str = "Done") -> str:
    """
    Robustly extract the last assistant/AI message from LangGraph state.

    LangGraph's add_messages reducer can store messages as:
      - dict:       {"role": "assistant", "content": "..."}
      - AIMessage:  msg.type == "ai", msg.content == "..."
      - HumanMessage, SystemMessage (skip these)
    
    We walk the list in reverse and return the first assistant reply found.
    """
    messages = result.get("messages", [])

    for msg in reversed(messages):
        # ── dict format ───────────────────────────────────────────
        if isinstance(msg, dict):
            role = msg.get("role", "")
            if role in ("assistant", "ai"):
                content = msg.get("content", "").strip()
                if content:
                    return clean_model_response(content)

        # ── LangChain message object format ───────────────────────
        else:
            msg_type = getattr(msg, "type", "")
            if msg_type in ("ai", "assistant"):
                content = getattr(msg, "content", "").strip()
                if content:
                    return clean_model_response(content)

    return fallback


# ------------------------------------------------------------------
# Routes
# ------------------------------------------------------------------

@app.get("/health", response_model=HealthResponse , tags=["Y0 build"])
async def health_check():
    return {"status": "healthy", "message": "Workflow Builder API is running"}


# @app.get("/node-types")
# async def get_node_types():
#     return {"node_types": NODE_TYPES[:20], "count": len(NODE_TYPES)}


@app.post("/workflow", tags=["Y0 build"])
async def workflow_stream(request: WorkflowRequest):
    

    if not orchestrator:
        raise HTTPException(status_code=503, detail="Orchestrator not initialized")

    if not request.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty")

    session_id = request.session_id or "default"
    
    existing_run = ACTIVE_RUNS.get(session_id)
    if existing_run and existing_run.status in {"running", "cancelling"}:
        raise HTTPException(
            status_code=409,
            detail="A workflow is already active for this session_id",
        )

    abort_event = asyncio.Event()
    tracker = TokenTracker()
    active_run = ActiveRun(
        abort_event=abort_event,
        token_tracker=tracker,
        started_at=time.time(),
    )
    ACTIVE_RUNS[session_id] = active_run

    # Auto-cancel after 5 minutes
    async def auto_cancel():
        await asyncio.sleep(300)
        if not abort_event.is_set():
            print(f"⏰ Auto-timeout: session {session_id} exceeded 5 minutes")
            active_run.status = "cancelling"
            active_run.abort_reason = "timeout"
            abort_event.set()



    # INPUT VALIDATION LAYER — runs before ANY orchestrator logic
    validation = validate_input(request.message)

    if not validation.is_ok:
        ACTIVE_RUNS.pop(session_id, None)
        error_body = get_validation_error_response(validation)
        raise HTTPException(status_code=400, detail=error_body)

    timeout_task = asyncio.create_task(auto_cancel())

    # Use the cleaned/simplified prompt from this point on
    effective_message  = validation.cleaned_prompt
    was_simplified     = validation.was_simplified
    simplification_note = validation.simplification_note


    if was_simplified:
        print(f"🔄 Prompt simplified: {simplification_note}")
        print(f"   Original length: {len(request.message)} → Cleaned: {len(effective_message)}")


    async def event_generator():
        q = get_or_create_queue(session_id)

        try:
            # Start workflow in background
            workflow_task = asyncio.create_task(
                orchestrator.process_message(
                    effective_message,
                    current_workflow=request.current_workflow,
                    conversation_context=request.conversation_context,
                    session_id=session_id,
                    abort_event=abort_event,
                    token_tracker=tracker,
                )
            )
            active_run.workflow_task = workflow_task

            try:
                heartbeat_interval = 10 # seconds
                while True:
                    if workflow_task.done() and q.empty():
                        break

                    queue_task = asyncio.create_task(q.get())
                    done, _ = await asyncio.wait(
                        {queue_task, workflow_task},
                        timeout=heartbeat_interval,
                        return_when=asyncio.FIRST_COMPLETED,
                    )

                    if queue_task in done:
                        event = queue_task.result()
                        data = event.to_dict()

                        # Send step updates
                        yield f"data: {json.dumps(data)}\n\n"

                        if data.get("step") == "__done__":
                            break
                        continue

                    queue_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await queue_task

                    if workflow_task in done:
                        break

                    # Shape is identical to every other pipeline event.
                    heartbeat = {
                        "session_id": session_id,
                        "step":       "Thinking...",
                        "status":     StepStatus.RUNNING,
                        "message":    "Thinking...",
                        "ts":         time.time(),
                        "meta":       {},
                    }
                    yield f"data: {json.dumps(heartbeat)}\n\n"
                    # Continue loop — keep waiting for the next real event
            except Exception as e:
    
                classified = classify_llm_error(e)
                print(f"❌ Event stream error: {classified.detail}")
                await emit(session_id, "error", StepStatus.ERROR, classified.user_message)
                yield f"data: {json.dumps(make_error_payload(session_id, error_user_message(classified), tracker.summary()))}\n\n"
                return


            # Wait for workflow result
            try:
                result = await workflow_task
            except YZeroError as e:
                print(f"❌ YZeroError in workflow: {e.detail}")
                await emit(session_id, "error", StepStatus.ERROR, e.user_message)
                yield f"data: {json.dumps(make_error_payload(session_id, e.user_message, tracker.summary()))}\n\n"
                return
            except Exception as e:
                classified = classify_llm_error(e)
                print(f"❌ Workflow error: {classified.detail}")
                await emit(session_id, "error", StepStatus.ERROR, classified.user_message)
                yield f"data: {json.dumps(make_error_payload(session_id, error_user_message(classified), tracker.summary()))}\n\n"
                return

            result_tracker: TokenTracker = result.get("token_tracker")
            usage = (result_tracker or tracker).summary()

            # Handle greeter shortcut
            greeter_proceed = result.get("greeter_proceed", True)

            if not greeter_proceed:
                reply = extract_assistant_message(
                    result,
                    fallback="Hello! How can I help you?"
                )
                workflow = result.get("workflow_json")
                if hasattr(workflow, "to_output_dict"):
                    output = workflow.to_output_dict()
                else:
                    output = {
                        "id": 1,
                        "name": getattr(workflow, "name", "Chat"),
                        "nodes": [],
                        "edges": [],
                        "viewport": {"x": 0, "y": 0, "zoom": 1},
                        "publish": 0,
                    }

                final_payload = {
                    "id": output.get("id", 1),
                    "name": output.get("name", "Chat"),
                    "nodes": output.get("nodes", []),
                    "edges": output.get("edges", []),
                    "viewport": output.get("viewport", {"x": 0, "y": 0, "zoom": 1}),
                    "publish": output.get("publish", 0),
                    "response": reply,
                    "session_id": session_id,
                    "token_usage": usage,
                    "usage_final": True,
                }

                yield f"data: {json.dumps({'step': '__final__', 'data': final_payload})}\n\n"
                return

            if abort_event.is_set():
                if active_run.abort_reason == "timeout":
                    msg = "Workflow building timed out after 5 minutes. Please try again and explain your request simply."
                else:
                    msg = "Workflow building has been cancelled by the user."
                cancelled_payload = {
                    "id": 1,
                    "name": "Cancelled",
                    "nodes": [],
                    "edges": [],
                    "viewport": {"x": 0, "y": 0, "zoom": 1},
                    "publish": 0,
                    "response": msg,
                    "session_id": session_id,
                    "token_usage": usage,
                    "usage_final": True,
                }
                yield f"data: {json.dumps({'step': '__final__', 'data': cancelled_payload})}\n\n"
                return

            workflow = result.get("workflow_json")

            if hasattr(workflow, "to_output_dict"):
                output = workflow.to_output_dict()
            else:
                output = {
                    "name": getattr(workflow, "name", "Workflow"),
                    "nodes": [],
                    "edges": [],
                }

            assistant_message = extract_assistant_message(
                result,
                fallback="✅ Workflow built successfully"
            )

            final_payload = {
                "id": output.get("id", 1),
                "name": output["name"],
                "nodes": output["nodes"],
                "edges": output["edges"],
                "viewport": output.get(
                    "viewport",
                    {"x": 0, "y": 0, "zoom": 1},
                ),
                "publish": output.get("publish", 0),
                "response": assistant_message,
                "session_id": session_id,
                "token_usage": usage,
                "usage_final": True,
            }

            # Send final workflow
            yield f"data: {json.dumps({'step': '__final__', 'data': final_payload})}\n\n"

        finally:
            timeout_task.cancel()  # cancel timer if done early
            active_run.status = "aborted" if abort_event.is_set() else "completed"
            if ACTIVE_RUNS.get(session_id) is active_run:
                ACTIVE_RUNS.pop(session_id, None)
            drop_queue(session_id)
           

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/workflow/cancel", tags=["Y0 build"])
async def cancel_workflow(WorkflowState: WorkflowState):
    session_id = WorkflowState.session_id
    active_run = ACTIVE_RUNS.get(session_id)
    if active_run:
        active_run.status = "cancelling"
        active_run.abort_reason = "user"
        active_run.abort_event.set()
        return {
            "status": "cancelling",
            "session_id": session_id,
            "token_usage": active_run.token_tracker.summary(),
            "usage_final": False,
        }
    return {"status": "not_found", "session_id": session_id }

@app.get("/workflow/{workflow_id}", tags=["Y0 build"])
async def get_workflow(workflow_id: str):
    return {"workflow_id": workflow_id, "message": "Workflow retrieval not yet implemented"}


# OPTIONAL: add this admin endpoint for manual re-sync
# (useful when new nodes added to DB without restart)
# ─────────────────────────────────────────────────────────────────
 
# @app.post("/admin/reindex")
# async def admin_reindex():
#     """
#     Re-sync all nodes from the database into Elasticsearch.
#     Call this after adding new nodes — no server restart needed.
#     """
#     if not orchestrator:
#         raise HTTPException(status_code=503, detail="Orchestrator not ready")
 
#     node_types = orchestrator.node_types
#     await reindex_all(orchestrator.search_engine, node_types)
 
#     return {
#         "status": "ok",
#         "nodes_indexed": len(node_types),
#         "es_available": getattr(orchestrator.search_engine, "_es_available", False),
#     }
 
@app.get("/admin/es-status", tags=["Y0-Elastic"])
async def es_status():
    """Check Elasticsearch connection and index stats."""
    if not orchestrator:
        raise HTTPException(status_code=503, detail="Orchestrator not ready")

    se = orchestrator.search_engine

    try:
        from src.engines.node_search_engine import ES_INDEX
        stats = se._es.count(index=ES_INDEX)
        return {
            "es_available": True,
            "backend": "elasticsearch",
            "es_doc_count": stats["count"],
            "total_node_names_indexed": len(se._name_index),
        }
    except Exception as e:
        return {"es_available": False, "error": str(e)}


@app.post("/admin/sync-nodes",tags=["Y0-Elastic"])
async def sync_nodes_to_es():
    """
    Standalone node sync endpoint.

    Mirrors exactly what NodeSearchEngine.__init__ does at orchestrator
    startup: fetch → normalize → dedupe → push to Elasticsearch.

    Independent of orchestrator startup — callable anytime, no restart needed.
    Also attempts to (re)connect to ES if it wasn't available at boot time.
    """
    if not orchestrator:
        raise HTTPException(status_code=503, detail="Orchestrator not ready")

    sync_started = time.time()
    search_engine = orchestrator.search_engine

    # ── STEP 1: Fetch fresh nodes from the backend API ─────────────────────
    nodes_api_url = Config.NODES_API_URL
    if not nodes_api_url:
        raise HTTPException(
            status_code=400,
            detail="NODES_API_URL is not configured — cannot sync nodes",
        )

    raw_nodes = await fetch_nodes_from_api(nodes_api_url)

    if not raw_nodes:
        raise HTTPException(
            status_code=502,
            detail="Fetched 0 nodes from NODES_API_URL — aborting sync to avoid wiping the index",
        )

    # ── STEP 2: Normalize + dedupe — SAME logic NodeSearchEngine.__init__ uses ─
    from utils.es_utils.node_normalizer import normalize_nodes
    from src.types.workflow import register_node_types

    normalized = normalize_nodes(raw_nodes)

    def _latest_version(node: dict) -> int:
        v = node.get("version", 1)
        if isinstance(v, list):
            valid = [int(x) for x in v if x is not None]
            return max(valid) if valid else 1
        try:
            return int(v or 1)
        except (TypeError, ValueError):
            return 1

    deduped_map = {}
    for node in normalized:
        name = node.get("name", "")
        if not name:
            continue
        cached = deduped_map.get(name)
        if not cached or _latest_version(node) > _latest_version(cached):
            deduped_map[name] = node
    deduped_nodes = list(deduped_map.values())

    # ── STEP 3: Reconnect to ES if it wasn't available at boot/last attempt ──
    if not getattr(search_engine, "_es_available", False):
        try:
            from elasticsearch import Elasticsearch

            es_url, es_user, es_pass = Config.es_url, Config.es_user, Config.es_pass
            es_client = (
                Elasticsearch(es_url, basic_auth=(es_user, es_pass), verify_certs=False,
                               request_timeout=60, retry_on_timeout=True, max_retries=2)
                if es_user and es_pass else
                Elasticsearch(es_url, request_timeout=60, retry_on_timeout=True, max_retries=2)
            )

            if es_client.ping():
                search_engine._es = es_client
                search_engine._es_available = True
                search_engine._ensure_index()
                print(f"🔌 Reconnected to Elasticsearch at {es_url}")
            else:
                print("⚠️  ES still unreachable — sync will update in-memory state only")
        except Exception as e:
            print(f"⚠️  ES reconnect attempt failed: {e}")

    # ── STEP 4: Push normalized+deduped nodes into ES (upsert by name) ──────
    es_indexed = False
    if getattr(search_engine, "_es_available", False):
        try:
            await reindex_all(search_engine, deduped_nodes)
            es_indexed = True
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"ES reindex failed: {e}")

    # ── STEP 5: Refresh in-memory search engine + orchestrator state ────────
    search_engine.node_types = deduped_nodes
    search_engine._by_name = {n.get("name", ""): n for n in deduped_nodes}
    register_node_types(deduped_nodes)
    orchestrator.node_types = deduped_nodes

    elapsed = round(time.time() - sync_started, 2)

    return {
        "status": "ok",
        "nodes_fetched": len(raw_nodes),
        "nodes_indexed": len(deduped_nodes),
        "es_available": getattr(search_engine, "_es_available", False),
        "pushed_to_es": es_indexed,
        "elapsed_seconds": elapsed,
    }




##----------------------------Ask-feature  endpoints----------------------------------------------------

from datetime import datetime

from fastapi import UploadFile, File

from Y0_Ask.src.extractor import extract_text
from Y0_Ask.src.upload_service import ingest_document
from Y0_Ask.src.retrieval_service import ask_question, stream_ask_events
from Y0_Ask.src.qdrant_store import delete_file_points, get_vector_store, list_indexed_files
from Y0_Ask.src.schemas import AskRequest, DeleteDocumentRequest
from Y0_Ask.src.llama_config import initialize_llamaindex, CONFIG_VERSION


def log(message: str) -> None:
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}", flush=True)


def warmup_ask_services() -> None:
    """
    Warm expensive singletons before the first user request.
    Startup remains resilient: temporary external-service failures are logged,
    but they do not prevent the API from starting.
    """
    try:
        log("🔄  Warmup started")
        initialize_llamaindex()
        get_vector_store()
        log("✅ Warmup complete | answer_llm_provider=get_llm_no_tools")
    except Exception as exc:
        log(f"Warmup skipped | {exc}")


# ─────────────────────────────────────────────
# Health
# ─────────────────────────────────────────────

@app.get("/ask/health", tags=["Y0 Ask"])
def ask_health():
    """
    Basic liveness check.
    Also reports which llama_config.py is loaded (config_version) and which
    Ask answers use the real project's get_llm_no_tools() provider.
    """
    log("Health endpoint called")
    return {
        "status": "healthy",
        "config_version": CONFIG_VERSION,
        "answer_llm_provider": "get_llm_no_tools",
    }


# ─────────────────────────────────────────────
# Upload
# ─────────────────────────────────────────────

@app.post("/upload", tags=["Y0 Ask"])
async def upload_document(file: UploadFile = File(...)):
    """
    Upload a document (PDF, DOCX, TXT, MD, CSV, HTML).
    The file is chunked, embedded, and stored in Qdrant.
    Re-uploading the same filename replaces the previous version.
    """
    try:
        log("=" * 70)
        log(f"UPLOAD | file={file.filename}")

        content = await file.read()
        log(f"Read {len(content):,} bytes")

        text = extract_text(filename=file.filename, content=content)
        log(f"Extracted {len(text):,} characters")

        result = ingest_document(text=text, filename=file.filename)
        log(f"Ingestion complete | chunks={result.get('chunks', 0)}")

        return {
            "status": "success",
            "file": file.filename,
            "chunks": result.get("chunks", 0),
        }

    except Exception as exc:
        log(f"UPLOAD ERROR | {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ─────────────────────────────────────────────
# List indexed files
# ─────────────────────────────────────────────

@app.get("/files", tags=["Y0 Ask"])
def list_files():
    """
    Return all filenames currently indexed in Qdrant.
    """
    try:
        files = list_indexed_files()
        log(f"FILES | {len(files)} indexed")
        return {"status": "success", "files": files}
    except Exception as exc:
        log(f"FILES ERROR | {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ─────────────────────────────────────────────
# Delete indexed document
# ─────────────────────────────────────────────

@app.delete("/documents", tags=["Y0 Ask"])
def delete_document(data: DeleteDocumentRequest):
    """
    Delete one indexed document from Qdrant by the filename used at upload time.

    Example:
    ```json
    { "file_name": "policy.pdf" }
    ```
    """
    try:
        filename = data.file_name.strip()
        if not filename:
            raise HTTPException(status_code=400, detail="file_name is required")

        log("=" * 70)
        log(f"DELETE DOCUMENT | file={filename}")
        delete_file_points(filename)
        log(f"DELETE OK | file={filename}")

        return {
            "status": "success",
            "file_name": filename,
            "message": "Document deleted from Qdrant.",
        }

    except HTTPException:
        raise
    except Exception as exc:
        log(f"DELETE ERROR | {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ─────────────────────────────────────────────
# Ask
# ─────────────────────────────────────────────

@app.post("/ask", tags=["Y0 Ask"])
def ask(data: AskRequest):
    """
    Ask a question against all uploaded documents indexed in Qdrant.

    - **question** (required): The question to answer.

    Example:
    ```json
    { "question": "What is the refund policy?" }
    ```
    """
    try:
        log("=" * 70)
        log(f"ASK | question={data.question!r} | files=all")

        response = ask_question(
            question=data.question,
            file_names=None,
        )

        log(f"ASK OK | sources={len(response.get('sources', []))}")
        return response

    except Exception as exc:
        log(f"ASK ERROR | {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


# ─────────────────────────────────────────────
# Ask streaming
# ─────────────────────────────────────────────

@app.post("/ask/stream", tags=["Y0 Ask"])
def ask_stream(data: AskRequest):
    """
    Stream a safe assistant answer as Server-Sent Events.
    """
    def event_generator():
        try:
            log("=" * 70)
            log(f"ASK STREAM | question={data.question!r} | files=all")
            for event in stream_ask_events(question=data.question, file_names=None):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            log("ASK STREAM OK")
        except Exception as exc:
            log(f"ASK STREAM ERROR | {exc}")
            error_event = {
                "type": "error",
                "message": "I couldn’t complete that request. Please try again.",
            }
            yield f"data: {json.dumps(error_event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )




if __name__ == "__main__":
    import uvicorn
    print("🚀 Starting Workflow Builder API on http://localhost:8000")
    uvicorn.run(app, host="0.0.0.0", port=8000, reload=False)
