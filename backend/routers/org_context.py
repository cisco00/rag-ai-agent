"""
routers/org_context.py — Routes for organizational context and business rules.
"""

import asyncio
import json
import logging
import time
from threading import Thread
from typing import List, Optional
from pydantic import BaseModel
from fastapi import APIRouter, BackgroundTasks, HTTPException, Depends, Body
from fastapi.responses import StreamingResponse
from fastapi.concurrency import run_in_threadpool

from models import (
    get_org_history, create_feedback, create_query_history,
    get_chat_history, add_chat_message, create_shared_report,
    get_shared_report, get_org_shared_reports, ScheduledReport,
    get_db, update_org_db,
    save_query, unsave_query, get_saved_queries,
    ColumnDescription,
)
from exceptions import RAGAgentError, ModelAPIError
from database import DatabaseManager
from dependencies import (
    get_current_org, get_org_connection_string, resolve_query_connection, get_cached_schema_summary,
    require_permission, FILE_DB_CACHE, FILE_DB_CACHE_LOCK
)
from auth import get_current_user
from org_context_manager import OrgContextManager
from context_assembler import assemble_context, record_query_feedback
from export_manager import ExportManager
from scheduler import schedule_job_for_report
from schemas import (
    ContextEntryRequest, ContextEntryResponse, QueryRequest,
    QueryResponse, ScheduledReportRequest, ConfigRequest
)
from friendly_errors import humanize  # plain-language errors

logger = logging.getLogger(__name__)
router = APIRouter()

# ── No-auth ping (startup / pre-login connectivity check) ────────────────────

@router.get("/system/ping")
async def system_ping():
    """
    Unauthenticated liveness probe.  Used by the desktop app *before* login to
    verify the local backend is up without needing a valid token.

    Returns 200 { "ok": true, "ts": "<iso>" } always.
    """
    from datetime import datetime, timezone
    return {"ok": True, "ts": datetime.now(timezone.utc).isoformat()}


# ── Connectivity probe ────────────────────────────────────────────────────────

@router.get("/system/connectivity")
async def check_connectivity(org=Depends(get_current_org)):
    """
    Lightweight internet/LLM connectivity probe used by the desktop app to
    distinguish 'offline' from 'API error'.

    Returns:
      { "internet": bool, "llm": bool, "llm_provider": str, "error": str|null }

    * internet — reachable if a lightweight HTTPS HEAD to 1.1.1.1 (Cloudflare)
                 responds within 3 s.
    * llm      — reachable if the configured LLM provider's public hostname
                 responds to a HEAD request within 5 s.
    """
    import httpx
    import os

    provider   = os.getenv("LLM_PROVIDER", "openai").lower()
    llm_hosts  = {
        "openai":       "https://api.openai.com",
        "anthropic":    "https://api.anthropic.com",
        "azure_openai": "https://login.microsoftonline.com",
        "google":       "https://generativelanguage.googleapis.com",
        "huggingface":  "https://huggingface.co",
        "deepseek":     "https://api.deepseek.com",
        "qwen":         "https://dashscope-intl.aliyuncs.com",
        "mistral":      "https://api.mistral.ai",
        "groq":         "https://api.groq.com",
    }
    llm_host = llm_hosts.get(provider, "https://api.openai.com")

    internet = False
    llm      = False
    err      = None

    # Multiple fallback URLs — raw IPs are blocked by many ISPs/firewalls, so
    # we try several reliable FQDN probes and stop at the first success.
    _INTERNET_PROBES = [
        "https://one.one.one.one",          # Cloudflare DNS (FQDN, not raw IP)
        "https://www.google.com",
        "https://www.cloudflare.com",
        "https://connectivitycheck.gstatic.com/generate_204",
    ]

    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
        # Internet probe — try each URL until one succeeds
        for _url in _INTERNET_PROBES:
            try:
                r = await client.head(_url)
                if r.status_code < 600:
                    internet = True
                    break
            except Exception as exc:
                err = str(exc)

        # LLM provider probe
        if internet:
            # A model call that succeeded in the last 10 minutes proves the provider is reachable;
            # a slow HEAD probe from a busy server must not raise a false "Google is unreachable".
            try:
                import time as _t, llm_client as _lc
                if _t.time() - _lc.LAST_LLM_OK < 600:
                    llm = True
            except Exception:
                pass
            for _attempt in range(0 if llm else 2):
                try:
                    r2 = await client.head(llm_host)
                    llm = r2.status_code < 600
                    err = None if llm else err
                    break
                except Exception as exc:
                    llm = False
                    err = str(exc)

    return {
        "internet":     internet,
        "llm":          llm,
        "llm_provider": provider,
        "error":        err,
    }


# ── Routes ──

@router.get("/config")
async def get_config(org=Depends(get_current_org)):
    """Return the structured DB config for the current organization."""
    conn_str = org.db_connection_string or ""
    config_data = {
        "db_type": "sqlite",
        "host": "",
        "port": None,
        "user": "",
        "db_name": ""
    }
    
    if conn_str.startswith("postgresql://") or conn_str.startswith("mysql://"):
        import urllib.parse
        parsed = urllib.parse.urlparse(conn_str)
        config_data["db_type"] = parsed.scheme
        config_data["host"] = parsed.hostname or ""
        config_data["port"] = parsed.port
        config_data["user"] = parsed.username or ""
        config_data["db_name"] = parsed.path.lstrip('/') if parsed.path else ""
    elif conn_str.startswith("sqlite:///"):
        config_data["db_type"] = "sqlite"
        config_data["db_name"] = conn_str.replace("sqlite:///", "")

    return {
        "status": "success",
        "config": config_data
    }

@router.post("/config")
async def configure_db(request: ConfigRequest, org=Depends(get_current_org),
                      user=Depends(require_permission("MANAGE_ORG"))):
    """Update the DB connection string for the current organization."""
    try:
        import os
        import re
        
        # Construct the connection string safely based on db_type
        if request.db_type == "sqlite":
            safe_api_key = re.sub(r'[^a-zA-Z0-9_]', '', org.api_key)
            db_path = f"/data/file_db_{safe_api_key}.sqlite"
            connection_string = f"sqlite:///{db_path}"
        elif request.db_type in ["postgresql", "mysql"]:
            from urllib.parse import quote as _url_quote
            raw_user = request.user or ""
            raw_pass = request.password or ""
            # URL-encode username and password so that special characters
            # (including '@' in email-style Neon usernames) don't break parsing.
            enc_user = _url_quote(raw_user, safe="!$&'()*+,;=") if raw_user else ""
            enc_pass = _url_quote(raw_pass, safe="")            if raw_pass else ""
            pass_part = f":{enc_pass}" if enc_pass else ""
            auth_part = f"{enc_user}{pass_part}@" if enc_user or pass_part else ""
            port_part = f":{request.port}" if request.port else ""
            host_part = request.host or "localhost"
            db_name_part = request.db_name or ""
            connection_string = f"{request.db_type}://{auth_part}{host_part}{port_part}/{db_name_part}"
        else:
            raise ValueError(f"Unsupported db_type: {request.db_type}")

        db_manager = DatabaseManager(connection_string=connection_string)
        db_manager.list_tables()  # Validate connection
        db_manager.close()

        update_org_db(org.api_key, connection_string)

        with FILE_DB_CACHE_LOCK:
            FILE_DB_CACHE.pop(org.api_key, None)

        return {"status": "success", "message": "Database connection string updated."}
    except Exception as e:
        logger.error(f"DB CONFIG ERROR: {e}")
        from db_errors import as_detail
        raise HTTPException(status_code=400, detail=as_detail(e, getattr(request, "db_type", None), getattr(request, "host", None)))

@router.get("/organization/context", response_model=List[ContextEntryResponse])
async def get_org_context(org=Depends(get_current_org)):
    """Fetch all business context for the organization."""
    ctx_manager = OrgContextManager(org.id)
    return ctx_manager.get_all_context()


@router.post("/organization/context", response_model=ContextEntryResponse)
async def add_org_context(request: ContextEntryRequest, org=Depends(get_current_org),
                          user=Depends(require_permission("MANAGE_ORG"))):
    """Add or update business context."""
    ctx_manager = OrgContextManager(org.id)
    try:
        return ctx_manager.add_context(
            key=request.key,
            definition=request.definition,
            context_type=request.context_type,
            sql_snippet=request.sql_snippet,
            examples=request.examples
        )
    except Exception as e:
        logger.error(f"Failed to add context: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/organization/context/{key}")
async def delete_org_context(key: str, org=Depends(get_current_org),
                             user=Depends(require_permission("MANAGE_ORG"))):
    """Delete context entry."""
    ctx_manager = OrgContextManager(org.id)
    ctx_manager.delete_context(key)
    return {"status": "success", "message": f"Context for {key} deleted."}


@router.get("/organization/context/stats")
async def get_org_context_stats(org=Depends(get_current_org)):
    """Get statistics about organizational context."""
    ctx_manager = OrgContextManager(org.id)
    return ctx_manager.get_stats()


@router.post("/organization/context/process-corrections")
async def process_corrections(org=Depends(get_current_org),
                              user=Depends(require_permission("MANAGE_ORG"))):
    """Trigger processing of pending corrections for implicit learning."""
    from main import AnalyticsAgent
    from config import get_agent_config
    
    config = get_agent_config()
    db_conn_str = get_org_connection_string(org)
    
    agent = AnalyticsAgent(connection_string=db_conn_str, observability_tags=[f"org:{org.id}"])
    
    async def llm_caller(prompt: str) -> str:
        # Offload blocking LLM call
        response = await run_in_threadpool(
            agent.client.chat_completion,
            model=config.model_name,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=1000
        )
        return response.choices[0].message.content

    ctx_manager = OrgContextManager(org.id, llm_caller=llm_caller)
    count = await ctx_manager.process_pending_corrections()
    agent.close()
    
    return {"status": "success", "learned_rules_count": count}


async def _reusable_answer(request, org, user):
    """A verified answer for this exact question, if reusing it is allowed (see knowledge.cached_answer_for)."""
    from knowledge import cached_answer_for
    try:
        has_history = bool(request.history) or bool(
            request.session_id and await run_in_threadpool(get_chat_history, request.session_id))
    except Exception:
        has_history = True       # cannot tell => treat as a follow-up and run fresh
    hit = await run_in_threadpool(
        cached_answer_for, org, user, request.query, has_history=has_history,
        verify_only=request.verify_only, confirmed_sql=request.confirmed_sql,
        force_refresh=request.force_refresh)
    if hit and request.session_id:
        try:
            add_chat_message(request.session_id, "user", request.query)
            add_chat_message(request.session_id, "assistant", hit["text"], visualization=hit["visualization"],
                             sql_query=hit["sql_query"], query_id=hit["history_id"])
        except Exception as exc:
            logger.warning("could not store reused answer in the chat: %s", exc)
    return hit


@router.post("/query", response_model=QueryResponse)
async def execute_query(request: QueryRequest, org=Depends(get_current_org), user=Depends(get_current_user)):
    conn_str = resolve_query_connection(org, request.use_file)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")
    
    schema_summary = get_cached_schema_summary(conn_str)

    # ── Reuse a human-verified answer to the exact same question ──────────────
    _reuse = await _reusable_answer(request, org, user)
    if _reuse:
        return QueryResponse(
            query=request.query, response=_reuse["text"], visualization=_reuse["visualization"],
            status="success", sql_query=_reuse["sql_query"], query_id=_reuse["history_id"],
            provenance=_reuse["provenance"],
        )

    # ── Three-layer context assembly (Layer 1 + Layer 2 hooks + Layer 3) ────────
    from config import get_agent_config
    config = get_agent_config()
    enriched_prompt = await assemble_context(
        base_prompt=config.system_prompt,
        org_id=org.id,
        user_id=user.get("id", 0),
        conn_str=conn_str,
        schema_summary=schema_summary,
    )

    # ── Cross-database federation (optional) ─────────────────────────────────
    fed_session = None
    if request.secondary_source_ids:
        try:
            from federation import FederationSession, load_secondary_sources
            secondary_sources = load_secondary_sources(org.id, request.secondary_source_ids)
            if secondary_sources:
                fed_session = FederationSession()
                await run_in_threadpool(fed_session.setup, conn_str, secondary_sources)
                if fed_session.schema_addendum:
                    enriched_prompt += fed_session.schema_addendum
        except Exception as _fe:
            logger.warning(f"[federation] setup failed (non-fatal): {_fe}")

    from main import AnalyticsAgent
    agent = AnalyticsAgent(
        connection_string=conn_str,
        schema_summary=schema_summary,
        system_prompt_override=enriched_prompt,
        observability_tags=[f"org:{org.id}"]
    )

    try:
        from row_policy import apply_to_agent, RowPolicyError
        apply_to_agent(agent, org.id, user)
    except RowPolicyError as _rp:
        agent.close()
        raise HTTPException(status_code=403, detail=str(_rp))

    if request.session_id:
        try:
            add_chat_message(request.session_id, "user", request.query)
        except Exception as e:
            logger.error(f"Failed to save user message: {e}")

    try:
        history = request.history
        if request.session_id and not history:
             db_messages = get_chat_history(request.session_id)
             history = [{"role": m.role, "content": m.content} for m in db_messages]

        # Offload blocking agent run_query
        result = await run_in_threadpool(
            agent.run_query,
            request.query,
            history,
            tables=request.tables,
            verify_only=request.verify_only,
            confirmed_sql=request.confirmed_sql
        )

        # Feature #10 — apply row/column permissions to result
        try:
            from data_permissions import apply_permissions
            sql_for_perms = result.get("sql_query") or ""
            rows_for_perms = result.get("last_result_rows")
            if sql_for_perms:
                _, filtered_rows = apply_permissions(
                    sql=sql_for_perms,
                    rows=rows_for_perms,
                    org_id=org.id,
                    role=user.get("role", "viewer"),
                    user_id=user.get("id", 0),
                )
                if filtered_rows is not None and isinstance(result, dict):
                    result["last_result_rows"] = filtered_rows
                    # Rebuild visualization from filtered rows if present
                    if result.get("visualization") and "data" in result["visualization"]:
                        result["visualization"]["data"] = filtered_rows[:1000]
        except Exception as _pe:
            logger.warning(f"Permission enforcement skipped: {_pe}")

        # Feature #11 — log query to audit trail (fire-and-forget)
        try:
            import time as _time
            from audit_log import log_query as _log_query
            _log_query(
                org_id=org.id,
                user_id=user.get("id", 0),
                user_email=user.get("email", ""),
                user_role=user.get("role", ""),
                question=request.query,
                sql_query=result.get("sql_query") or "",
                status=result.get("status", "success"),
                error_message=result.get("error") if result.get("status") == "error" else None,
                row_count=len(result.get("last_result_rows") or []) if result.get("last_result_rows") else None,
            )
        except Exception as _ae:
            logger.warning(f"Audit log write skipped: {_ae}")

        history_id: Optional[int] = None
        if result.get("status") == "success" and not request.verify_only:
             try:
                h = create_query_history(
                    org_id=org.id,
                    query=request.query,
                    response=result["text"],
                    visualization=result.get("visualization"),
                    sql_query=result.get("sql_query"),
                    user_id=user["id"]
                )
                history_id = h.id if h else None
             except Exception as ex:
                logger.error(f"Failed to save history: {ex}")
             # Layer 3 — update user profile from this query (fire-and-forget)
             try:
                 record_query_feedback(
                     user_id=user["id"],
                     org_id=org.id,
                     query=request.query,
                     sql=result.get("sql_query") or "",
                     visualization=result.get("visualization"),
                     response=result.get("text", ""),
                 )
             except Exception:
                 pass
             # Track AI query activity
             try:
                 from auth import log_activity
                 log_activity(user["id"], org.id, "AI Query", {"query": request.query[:200], "sql": (result.get("sql_query") or "")[:200]})
             except Exception:
                 pass
        elif request.confirmed_sql and result.get("status") == "success":
             try:
                h = create_query_history(
                    org_id=org.id,
                    query=request.query,
                    response=result["text"],
                    visualization=result.get("visualization"),
                    sql_query=request.confirmed_sql,
                    user_id=user["id"]
                )
                history_id = h.id if h else None
             except Exception as ex:
                logger.error(f"Failed to save history: {ex}")

        if request.session_id:
            try:
                add_chat_message(
                    request.session_id, "assistant", result.get("text", ""),
                    visualization=result.get("visualization"),
                    thinking_process=result.get("thinking_process"),
                    sql_query=result.get("sql_query") or (request.confirmed_sql if request.confirmed_sql else None),
                    query_id=history_id,
                )
            except Exception as e:
                logger.error(f"Failed to save assistant message: {e}")

        _ctx = {"data_notes": [], "provenance": None, "fact_check": None}
        if result.get("status", "success") == "success" and not request.verify_only:
            from knowledge import answer_context
            _ctx = await run_in_threadpool(answer_context, org, request.query, result, history_id)

        return QueryResponse(
            query=request.query,
            response=result.get("text", ""),
            visualization=result.get("visualization"),
            status=result.get("status", "success"),
            sql_query=result.get("sql_query"),
            thinking_process=result.get("thinking_process"),
            query_id=history_id,
            data_notes=_ctx["data_notes"] or None,
            provenance=_ctx["provenance"],
            fact_check=_ctx.get("fact_check"),
        )
    finally:
        agent.close()
        if fed_session:
            try:
                fed_session.close(conn_str)
            except Exception:
                pass


@router.post("/query/stream")
async def stream_query(request: QueryRequest, org=Depends(get_current_org), user=Depends(get_current_user)):
    """SSE endpoint that streams thinking steps + final result as they arrive."""
    conn_str = resolve_query_connection(org, request.use_file)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")

    schema_summary = get_cached_schema_summary(conn_str)

    # ── Reuse a human-verified answer to the exact same question ──────────────
    _reuse = await _reusable_answer(request, org, user)
    if _reuse:
        async def _cached_events():
            result = {"text": _reuse["text"], "visualization": _reuse["visualization"], "status": "success",
                      "sql_query": _reuse["sql_query"], "query_id": _reuse["history_id"],
                      "provenance": _reuse["provenance"], "thinking_process": [], "data_notes": []}
            yield f"data: {json.dumps({'type': 'done', 'result': result}, default=str)}\n\n"
        return StreamingResponse(_cached_events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ── Three-layer context assembly (Layer 1 + Layer 2 hooks + Layer 3) ────────
    from config import get_agent_config
    config = get_agent_config()
    enriched_prompt = await assemble_context(
        base_prompt=config.system_prompt,
        org_id=org.id,
        user_id=user.get("id", 0),
        conn_str=conn_str,
        schema_summary=schema_summary,
    )

    # ── Cross-database federation (optional) ─────────────────────────────────
    stream_fed_session = None
    if request.secondary_source_ids:
        try:
            from federation import FederationSession, load_secondary_sources
            secondary_sources = load_secondary_sources(org.id, request.secondary_source_ids)
            if secondary_sources:
                stream_fed_session = FederationSession()
                stream_fed_session.setup(conn_str, secondary_sources)
                if stream_fed_session.schema_addendum:
                    enriched_prompt += stream_fed_session.schema_addendum
        except Exception as _fe:
            logger.warning(f"[federation] stream setup failed (non-fatal): {_fe}")

    from main import AnalyticsAgent
    agent = AnalyticsAgent(
        connection_string=conn_str,
        schema_summary=schema_summary,
        system_prompt_override=enriched_prompt,
        observability_tags=[f"org:{org.id}"],
    )

    try:
        from row_policy import apply_to_agent, RowPolicyError
        apply_to_agent(agent, org.id, user)
    except RowPolicyError as _rp:
        agent.close()
        raise HTTPException(status_code=403, detail=str(_rp))

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def progress_callback(event: dict):
        """Called from worker thread — schedules SSE event on event loop."""
        asyncio.run_coroutine_threadsafe(queue.put(event), loop)

    def run_agent():
        try:
            history = request.history
            if request.session_id and not history:
                db_messages = get_chat_history(request.session_id)
                history = [{"role": m.role, "content": m.content} for m in db_messages]

            if request.session_id:
                try:
                    add_chat_message(request.session_id, "user", request.query)
                except Exception:
                    pass

            result = agent.run_query(
                request.query,
                history,
                tables=request.tables,
                verify_only=request.verify_only,
                confirmed_sql=request.confirmed_sql,
                progress_callback=progress_callback,
            )

            # Feature #10 — apply row/column permissions to streamed result
            try:
                from data_permissions import apply_permissions
                sql_for_perms = result.get("sql_query") or ""
                if sql_for_perms:
                    _, filtered_rows = apply_permissions(
                        sql=sql_for_perms,
                        rows=result.get("last_result_rows"),
                        org_id=org.id,
                        role=user.get("role", "viewer"),
                        user_id=user.get("id", 0),
                    )
                    if filtered_rows is not None:
                        result["last_result_rows"] = filtered_rows
                        if result.get("visualization") and "data" in result["visualization"]:
                            result["visualization"]["data"] = filtered_rows[:1000]
            except Exception as _pe:
                logger.warning(f"Stream permission enforcement skipped: {_pe}")

            # Feature #11 — audit log for streamed query (fire-and-forget)
            try:
                from audit_log import log_query as _log_query
                _log_query(
                    org_id=org.id,
                    user_id=user.get("id", 0),
                    user_email=user.get("email", ""),
                    user_role=user.get("role", ""),
                    question=request.query,
                    sql_query=result.get("sql_query") or "",
                    status=result.get("status", "success"),
                    error_message=result.get("error") if result.get("status") == "error" else None,
                    row_count=len(result.get("last_result_rows") or []) if result.get("last_result_rows") else None,
                )
            except Exception as _ae:
                logger.warning(f"Audit log (stream) write skipped: {_ae}")

            # Persist history
            if result.get("status") == "success":
                try:
                    h = create_query_history(
                        org_id=org.id,
                        query=request.query,
                        response=result["text"],
                        visualization=result.get("visualization"),
                        sql_query=result.get("sql_query"),
                        user_id=user["id"],
                    )
                    if h:
                        result["query_id"] = h.id
                except Exception as ex:
                    logger.error(f"Failed to save history: {ex}")
                # Layer 3 — update user profile from streamed query (fire-and-forget)
                try:
                    record_query_feedback(
                        user_id=user["id"],
                        org_id=org.id,
                        query=request.query,
                        sql=result.get("sql_query") or "",
                        visualization=result.get("visualization"),
                        response=result.get("text", ""),
                    )
                except Exception:
                    pass

            if result.get("status") == "success" and not request.verify_only:
                try:
                    from knowledge import answer_context
                    _ctx = answer_context(org, request.query, result, result.get("query_id"))
                    result["data_notes"] = _ctx["data_notes"]
                    result["provenance"] = _ctx["provenance"]
                    result["fact_check"] = _ctx.get("fact_check")
                except Exception as _ce:
                    logger.warning(f"answer context skipped: {_ce}")

            if request.session_id:
                try:
                    add_chat_message(
                        request.session_id, "assistant", result.get("text", ""),
                        visualization=result.get("visualization"),
                        thinking_process=result.get("thinking_process"),
                        sql_query=result.get("sql_query"),
                        query_id=result.get("query_id"),
                    )
                except Exception as ex:
                    logger.error(f"Failed to save assistant message: {ex}")

            asyncio.run_coroutine_threadsafe(
                queue.put({"type": "done", "result": result}), loop
            )
        except Exception as exc:
            logger.error(f"Streaming agent error: {exc}", exc_info=True)
            asyncio.run_coroutine_threadsafe(
                queue.put({"type": "error", "message": humanize(exc)}), loop
            )
        finally:
            agent.close()
            asyncio.run_coroutine_threadsafe(queue.put(None), loop)  # sentinel

    Thread(target=run_agent, daemon=True).start()

    async def event_generator():
        try:
            while True:
                event = await asyncio.wait_for(queue.get(), timeout=330.0)
                if event is None:
                    break
                yield f"data: {json.dumps(event, default=str)}\n\n"
        except asyncio.TimeoutError:
            yield f"data: {json.dumps({'type': 'error', 'message': 'Query timed out'})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


class ShareSnapshotRequest(BaseModel):
    """Payload for creating a public link from an already-computed result."""
    query: str                          # the user's original question
    response: str                       # the AI's markdown / text answer
    visualization: Optional[dict] = None  # chart/table payload (optional)


@router.post("/share")
async def share_report(request: ShareSnapshotRequest, org=Depends(get_current_org)):
    """
    Create a public shareable link for an already-computed result.

    Accepts the pre-rendered query + response + visualization so that the
    LLM is *not* re-invoked — this is purely a storage operation.
    """
    import os
    try:
        shared_report = create_shared_report(
            org_id=org.id,
            query=request.query,
            response=request.response,
            visualization=request.visualization,
        )
        # APP_URL should be the *frontend* origin so the link opens in the browser.
        # Fall back to the backend origin if not set.
        app_url = __import__("email_service").app_url().rstrip("/")
        share_url = f"{app_url}/shared/{shared_report.id}"

        return {
            "status": "success",
            "share_url": share_url,
            "report_id": shared_report.id,
            "expires_at": shared_report.expires_at.isoformat() if shared_report.expires_at else None,
        }
    except Exception as e:
        logger.error("share_report error: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/shared")
async def get_all_shared_reports(limit: int = 50, org=Depends(get_current_org)):
    """Get all shared reports for the organization."""
    try:
        reports = get_org_shared_reports(org.id, limit)
        return {"reports": reports}
    except Exception as e:
        logger.error(f"Error fetching shared reports: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch shared reports")


@router.get("/shared/{report_id}")
async def get_shared(report_id: str):
    """Public endpoint to view shared reports (no auth required)"""
    import json
    report = get_shared_report(report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found or expired")
    
    visualization = json.loads(report.visualization) if report.visualization else None
    return {
        "query": report.query,
        "response": report.response,
        "visualization": visualization,
        "created_at": report.created_at.isoformat()
    }


def _company_header(org, user) -> dict:
    """Letterhead details (name, logo, address, contact...) printed before the analysis."""
    from report_header import build_company_header
    who = None
    if isinstance(user, dict):
        who = user.get("display_name") or user.get("name") or user.get("email")
    else:
        who = getattr(user, "display_name", None) or getattr(user, "email", None)
    return build_company_header(org, prepared_by=who)


@router.post("/export/pdf")
async def export_pdf(request: QueryResponse, org=Depends(get_current_org),
                     user=Depends(require_permission("EXPORT"))):
    """Export analysis result as PDF"""
    try:
        manager = ExportManager()
        pdf_buffer = manager.generate_pdf(request.query, request.response, request.visualization,
                                          company=_company_header(org, user))
        timestamp = int(time.time())
        filename = f"report_{timestamp}.pdf"
        return StreamingResponse(
            pdf_buffer, 
            media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )
    except Exception as e:
        logger.error(f"Error exporting PDF: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/export/pptx")
async def export_pptx(request: QueryResponse, org=Depends(get_current_org),
                      user=Depends(require_permission("EXPORT"))):
    """Export analysis result as PowerPoint"""
    try:
        manager = ExportManager()
        pptx_buffer = manager.generate_pptx(request.query, request.response, request.visualization,
                                            company=_company_header(org, user))
        timestamp = int(time.time())
        filename = f"report_{timestamp}.pptx"
        return StreamingResponse(
            pptx_buffer, 
            media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )
    except Exception as e:
        logger.error(f"Error exporting PPTX: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/scheduled-reports")
async def create_scheduled_report(request: ScheduledReportRequest, org=Depends(get_current_org),
                                  user=Depends(require_permission("VIEW_REPORTS"))):
    """Schedule a new automated report"""
    from datetime import datetime, timedelta
    try:
        with get_db() as db:
            next_run = datetime.utcnow() + timedelta(minutes=2) 
            report = ScheduledReport(
                org_id=org.id,
                query=request.query,
                frequency=request.frequency,
                next_run_at=next_run,
                recipients=request.recipients
            )
            db.add(report)
            db.flush()
            db.refresh(report)
            schedule_job_for_report(report.id, report.next_run_at)
            
            return {
                "id": report.id,
                "message": "Report scheduled successfully",
                "next_run_at": report.next_run_at.isoformat()
            }
    except Exception as e:
        logger.error(f"Failed to schedule report: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/scheduled-reports")
async def list_scheduled_reports(org=Depends(get_current_org)):
    """List all scheduled reports for the organization."""
    try:
        with get_db() as db:
            reports = db.query(ScheduledReport).filter(
                ScheduledReport.org_id == org.id
            ).all()
            return [
                {
                    "id": r.id,
                    "query": r.query,
                    "frequency": r.frequency,
                    "next_run_at": r.next_run_at.isoformat(),
                    "recipients": r.recipients,
                    "is_active": r.is_active
                }
                for r in reports
            ]
    except Exception as e:
        logger.error(f"Failed to list scheduled reports: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/scheduled-reports/{report_id}")
async def delete_scheduled_report(report_id: int, org=Depends(get_current_org),
                                  user=Depends(require_permission("VIEW_REPORTS"))):
    """Delete a scheduled report permanently."""
    with get_db() as db:
        report = db.query(ScheduledReport).filter(
            ScheduledReport.id == report_id,
            ScheduledReport.org_id == org.id
        ).first()
        if not report:
            raise HTTPException(status_code=404, detail="Report not found")
        db.delete(report)
        db.commit()
        return {"message": "Report deleted successfully"}


@router.patch("/scheduled-reports/{report_id}/toggle")
async def toggle_scheduled_report(report_id: int, org=Depends(get_current_org),
                                  user=Depends(require_permission("VIEW_REPORTS"))):
    """Toggle a scheduled report (Pause/Resume)."""
    with get_db() as db:
        report = db.query(ScheduledReport).filter(
            ScheduledReport.id == report_id,
            ScheduledReport.org_id == org.id
        ).first()
        if not report:
            raise HTTPException(status_code=404, detail="Report not found")
        report.is_active = 1 if report.is_active == 0 else 0
        db.commit()
        db.refresh(report)
        return {"status": "success", "is_active": report.is_active}


@router.put("/scheduled-reports/{report_id}")
async def update_scheduled_report(report_id: int, request: ScheduledReportRequest,
                                  org=Depends(get_current_org),
                                  user=Depends(require_permission("VIEW_REPORTS"))):
    """Update a scheduled report configuration."""
    with get_db() as db:
        report = db.query(ScheduledReport).filter(
            ScheduledReport.id == report_id,
            ScheduledReport.org_id == org.id
        ).first()
        if not report:
            raise HTTPException(status_code=404, detail="Report not found")
        
        report.query = request.query
        report.frequency = request.frequency
        report.recipients = request.recipients
        db.commit()
        db.refresh(report)
        return {"message": "Report updated successfully", "id": report.id}


# ── Saved Queries endpoints ──────────────────────────────────────────────────

@router.get("/saved-queries")
async def list_saved_queries(org=Depends(get_current_org), user=Depends(get_current_user)):
    """Return all saved/bookmarked queries for this org."""
    items = get_saved_queries(org.id, user_id=user["id"] if user else None)
    return [
        {
            "id": item.id,
            "query": item.query,
            "response": item.response,
            "sql_query": item.sql_query,
            "visualization": item.get_visualization(),
            "saved_title": item.saved_title,
            "created_at": item.created_at.isoformat(),
        }
        for item in items
    ]


@router.post("/saved-queries/{query_id}")
async def bookmark_query(
    query_id: int,
    body: dict = Body(default={}),
    org=Depends(get_current_org),
):
    """Bookmark (save) a query history entry. Optionally pass {\"title\": \"...\"}."""
    title = body.get("title") if isinstance(body, dict) else None
    item = save_query(query_id, org.id, title=title)
    if not item:
        raise HTTPException(status_code=404, detail="Query not found")
    return {"status": "saved", "id": item.id, "saved_title": item.saved_title}


@router.delete("/saved-queries/{query_id}")
async def unbookmark_query(query_id: int, org=Depends(get_current_org)):
    """Remove the saved bookmark from a query history entry."""
    ok = unsave_query(query_id, org.id)
    if not ok:
        raise HTTPException(status_code=404, detail="Query not found")
    return {"status": "unsaved", "id": query_id}


# ── Column Descriptions ───────────────────────────────────────────────────────

@router.get("/column-descriptions")
async def list_column_descriptions(
    table_name: Optional[str] = None,
    org=Depends(get_current_org),
):
    """Return AI-generated column descriptions for this org, optionally filtered by table."""
    from column_describer import get_descriptions_for_schema
    tables = [table_name] if table_name else None
    descs = get_descriptions_for_schema(org.id, tables)
    # Flatten to a list for easy consumption by the frontend
    result = []
    for tbl, cols in descs.items():
        for col, desc in cols.items():
            result.append({"table_name": tbl, "column_name": col, "description": desc})
    return result


@router.put("/column-descriptions/{table_name}/{column_name}")
async def update_column_description(
    table_name: str,
    column_name: str,
    body: dict = Body(...),
    org=Depends(get_current_org),
    user=Depends(require_permission("WRITE_DATA")),
):
    """Manually update a column description (marks it as human-edited)."""
    description = body.get("description", "").strip()
    if not description:
        raise HTTPException(status_code=400, detail="description is required")
    from datetime import datetime as _dt
    with get_db() as db:
        row = db.query(ColumnDescription).filter_by(
            org_id=org.id,
            table_name=table_name,
            column_name=column_name,
        ).first()
        if row:
            row.description  = description
            row.generated_by = "manual"
            row.generated_at = _dt.utcnow()
        else:
            db.add(ColumnDescription(
                org_id=org.id,
                table_name=table_name,
                column_name=column_name,
                description=description,
                generated_by="manual",
                generated_at=_dt.utcnow(),
            ))
    return {"status": "updated", "table_name": table_name, "column_name": column_name}


@router.post("/column-descriptions/{table_name}/regenerate")
async def regenerate_column_descriptions(
    table_name: str,
    background_tasks: BackgroundTasks,
    org=Depends(get_current_org),
    user=Depends(require_permission("WRITE_DATA")),
):
    """Re-generate AI descriptions for all columns in the given table."""
    from dependencies import get_org_connection_string
    conn_str = get_org_connection_string(org)
    if not conn_str:
        raise HTTPException(status_code=400, detail="No database configured.")
    from column_describer import generate_and_store_descriptions
    background_tasks.add_task(generate_and_store_descriptions, org.id, table_name, conn_str, True)
    return {"status": "queued", "table_name": table_name}



# ── Data Freshness ────────────────────────────────────────────────────────────

@router.get("/data/freshness")
async def get_data_freshness(org=Depends(get_current_org)):
    """
    Return last-updated timestamps for all tables in the org.
    Used by the frontend to show 'last updated X ago' badges.
    """
    from models import engine as admin_engine
    from sqlalchemy import text as sa_text
    try:
        with admin_engine.connect() as conn:
            rows = conn.execute(
                sa_text(
                    "SELECT table_name, last_updated FROM table_freshness "
                    "WHERE org_id = :org_id ORDER BY last_updated DESC"
                ),
                {"org_id": org.id},
            ).fetchall()
        return {
            "freshness": [
                {"table_name": r[0], "last_updated": r[1]}
                for r in rows
            ]
        }
    except Exception as exc:
        logger.warning(f"[freshness] query failed: {exc}")
        return {"freshness": []}


# ── CSV / Excel export ────────────────────────────────────────────────────────

class ExportDataRequest(BaseModel):
    """Rows + columns extracted from a visualization or table result."""
    columns: list          # list of column name strings
    rows: list             # list of dicts {col: value}
    filename: str = "export"


@router.post("/export/csv")
async def export_csv(request: ExportDataRequest, org=Depends(get_current_org)):
    """Stream result data as a UTF-8 CSV file."""
    import csv
    import io

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=request.columns, extrasaction="ignore")
    writer.writeheader()
    for row in request.rows:
        writer.writerow({c: row.get(c, "") for c in request.columns})

    filename = f"{request.filename}_{int(time.time())}.csv"
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),   # utf-8-sig adds BOM for Excel compat
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/export/xlsx")
async def export_xlsx(request: ExportDataRequest, org=Depends(get_current_org)):
    """Stream result data as an Excel (.xlsx) file."""
    import io
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Results"

    header_font  = Font(bold=True, color="FFFFFF")
    header_fill  = PatternFill("solid", fgColor="2563EB")  # Tailwind blue-600
    header_align = Alignment(horizontal="center", vertical="center")

    # Header row
    for col_idx, col_name in enumerate(request.columns, start=1):
        cell = ws.cell(row=1, column=col_idx, value=col_name)
        cell.font   = header_font
        cell.fill   = header_fill
        cell.alignment = header_align

    # Data rows
    for row_idx, row in enumerate(request.rows, start=2):
        for col_idx, col_name in enumerate(request.columns, start=1):
            ws.cell(row=row_idx, column=col_idx, value=row.get(col_name, ""))

    # Auto-size columns (cap at 60)
    for col_idx, col_name in enumerate(request.columns, start=1):
        max_len = max(len(str(col_name)), *(len(str(r.get(col_name, ""))) for r in request.rows or [{}]))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 60)

    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    filename = f"{request.filename}_{int(time.time())}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Query History Browser ─────────────────────────────────────────────────────

@router.get("/history")
async def get_query_history(
    page: int = 1,
    page_size: int = 20,
    search: str = "",
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """
    Paginated, searchable query history for the organisation.
    Returns entries newest-first; each includes id, query, response snippet,
    visualization type, sql_query, created_at, is_saved, saved_title.
    """
    from models import QueryHistory
    offset = (page - 1) * page_size
    with get_db() as db:
        q = db.query(QueryHistory).filter(QueryHistory.org_id == org.id)
        if search:
            like = f"%{search}%"
            q = q.filter(
                (QueryHistory.query.ilike(like)) | (QueryHistory.response.ilike(like))
            )
        total = q.count()
        items = (
            q.order_by(QueryHistory.created_at.desc())
            .offset(offset)
            .limit(page_size)
            .all()
        )

    results = []
    for item in items:
        viz_type = None
        if item.visualization:
            try:
                viz_type = json.loads(item.visualization).get("type")
            except Exception:
                pass
        results.append({
            "id":           item.id,
            "query":        item.query,
            "response":     item.response[:300] + "…" if len(item.response) > 300 else item.response,
            "visualization_type": viz_type,
            "sql_query":    item.sql_query,
            "created_at":   item.created_at.isoformat(),
            "is_saved":     bool(item.is_saved),
            "saved_title":  item.saved_title,
        })

    return {
        "items": results,
        "total": total,
        "page":  page,
        "page_size": page_size,
        "pages": max(1, -(-total // page_size)),   # ceiling division
    }
