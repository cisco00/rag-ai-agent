"""
api.py — Production Ready Modular API Entry Point

Fixes applied
─────────────
Bug #9  — InsightScheduler now uses a real make_insight_engine factory instead
           of dummy_engine_factory that always returned None. Proactive insights
           were completely disabled. Ported from the old monolithic api.py.
Bug #13 — The routers/ package must exist (see routers/__init__.py and
           routers/stub.py). This file is the entry point; the actual route
           handlers live in the router modules.
Bug #14 — SPA catch-all route was registered with POST/PUT/DELETE/OPTIONS methods,
           causing it to intercept API requests (e.g. /auth/register returning 405)
           before they could reach the real router handlers. Fixed to GET-only.
"""

import os
import json
import asyncio
import logging
from typing import Optional
from datetime import datetime, timezone
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

import sys
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

import desktop_boot  # noqa: F401,E402  (per-user storage + stable secrets in desktop mode; must precede models/config)

from models import init_admin_db, get_org_by_api_key, SessionLocal, Organization
from database import DatabaseManager
from scheduler import start_scheduler, shutdown_scheduler, refresh_jobs, run_organizational_learning
from org_context_manager import ensure_context_tables
from insight_engine import InsightScheduler, ensure_insight_tables
from auth import ensure_auth_tables
from alerts import ensure_alert_tables, evaluate_all_alerts, ALERT_CHECK_INTERVAL_MINUTES
from query_templates import ensure_template_tables
from card_comments import ensure_comment_tables
from google_sheets import ensure_sheets_tables
from cloud_storage import ensure_cloud_storage_tables
from usage_tracker import ensure_usage_tables
from totp_auth import ensure_totp_columns
from data_permissions import ensure_permission_tables
from audit_log import ensure_audit_tables
from sso import ensure_sso_tables
from dashboards import ensure_dashboard_tables
from dependencies import get_org_connection_string
from job_queue import start_job_queue, stop_job_queue
from update_checker import check_for_updates, get_current_version, UPDATE_CHECK_ENABLED, UPDATE_CHECK_INTERVAL_HOURS

from prometheus_fastapi_instrumentator import Instrumentator

# Domain Routers
from routers import auth, data, analytics, branding, sessions, transformations, alerts, dashboards, insights, org_context, admin, integrations, billing, query_templates, schema_diagram, card_comments, sheets, totp, data_permissions, audit, sso
from routers import cloud_storage as cloud_storage_router
from routers import llm as llm_router
from routers import data_quality
from routers import notebooks as notebooks_router
from routers import impact as impact_router
from routers import data_access as data_access_router
from routers import analytics_interpret as analytics_interpret_router
from routers import business_profile as business_profile_router
from routers import cross_analysis as cross_analysis_router
from routers import notifications as notifications_router
from routers import stream_sources as stream_sources_router
from routers import workspaces as workspaces_router
from routers import connectors as connectors_router
from routers import user_profile as user_profile_router
from routers import investigations as investigations_router
from routers import recommendations as recommendations_router
from routers import bi_overview as bi_overview_router
from routers import knowledge as knowledge_router
from routers import catalog as catalog_router
from routers import fact_check as fact_check_router

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

from exceptions import RAGAgentError
from fastapi.responses import JSONResponse

insight_scheduler: Optional[InsightScheduler] = None
_main_loop: Optional[asyncio.AbstractEventLoop] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global insight_scheduler, _main_loop
    init_admin_db()
    if os.getenv("ENVIRONMENT", "").lower() == "desktop":
        import backup as _backup
        _backup.start_daily_backups()          # a copy of the user's data every day, last 7 kept
    if os.getenv("DISABLE_RETENTION", "").lower() not in ("1", "true"):
        import retention
        retention.start_daily()
    ensure_insight_tables()

    start_scheduler()
    refresh_jobs()
    try:
        from google_sheets import schedule_all_syncs
        schedule_all_syncs()
    except Exception as _e:
        logger.warning(f"Could not restore scheduled sheet syncs: {_e}")
    ensure_context_tables()
    ensure_auth_tables()
    ensure_alert_tables()
    ensure_dashboard_tables()
    ensure_template_tables()
    ensure_comment_tables()
    ensure_sheets_tables()
    ensure_totp_columns()
    ensure_permission_tables()
    ensure_audit_tables()
    ensure_sso_tables()
    ensure_cloud_storage_tables()
    ensure_usage_tables()
    from connector_manager import ensure_connector_tables
    ensure_connector_tables()

    # ── Alert evaluation via APScheduler ─────────────────────────────────────
    _ALERT_EVAL_TIMEOUT_S = int(ALERT_CHECK_INTERVAL_MINUTES * 60 * 0.8)
    _main_loop = asyncio.get_running_loop()

    def _run_evaluate_all_alerts():
        future = asyncio.run_coroutine_threadsafe(evaluate_all_alerts(), _main_loop)
        try:
            future.result(timeout=_ALERT_EVAL_TIMEOUT_S)
        except TimeoutError:
            logger.error(
                f"[Alerts] Evaluation timed out after {_ALERT_EVAL_TIMEOUT_S}s "
                f"(interval={ALERT_CHECK_INTERVAL_MINUTES}m)."
            )
        except Exception as _exc:
            logger.error(f"[Alerts] Scheduled evaluation raised: {_exc}", exc_info=True)

    from apscheduler.triggers.interval import IntervalTrigger
    from scheduler import scheduler as _scheduler
    try:
        _scheduler.add_job(
            _run_evaluate_all_alerts,
            trigger=IntervalTrigger(minutes=ALERT_CHECK_INTERVAL_MINUTES),
            id="alert_evaluator",
            replace_existing=True,
        )
        logger.info(f"Alert evaluator registered (interval={ALERT_CHECK_INTERVAL_MINUTES}m)")
        
        # ── Organizational Learning via APScheduler ─────────────────────────────
        _LEARNING_INTERVAL_MINUTES = 30
        _scheduler.add_job(
            run_organizational_learning,
            trigger=IntervalTrigger(minutes=_LEARNING_INTERVAL_MINUTES),
            id="org_learning",
            replace_existing=True,
        )
        logger.info(f"Organizational learning registered (interval={_LEARNING_INTERVAL_MINUTES}m)")

    except Exception as e:
        logger.error(f"Failed to register background jobs in lifespan: {e}")

    # ── Update Checker via APScheduler ────────────────────────────────────────
    if UPDATE_CHECK_ENABLED:
        def _run_update_check():
            future = asyncio.run_coroutine_threadsafe(check_for_updates(), _main_loop)
            try:
                future.result(timeout=30)
            except Exception as _exc:
                logger.error(f"[UpdateChecker] Scheduled check failed: {_exc}", exc_info=True)

        try:
            _scheduler.add_job(
                _run_update_check,
                trigger=IntervalTrigger(hours=UPDATE_CHECK_INTERVAL_HOURS),
                id="update_version_check",
                replace_existing=True,
            )
            logger.info(f"Update checker registered (interval={UPDATE_CHECK_INTERVAL_HOURS}h)")

            # Run initial check after a 30-second delay so the app boots fast
            async def _delayed_initial_check():
                await asyncio.sleep(30)
                await check_for_updates()

            asyncio.create_task(_delayed_initial_check())
        except Exception as e:
            logger.error(f"Failed to register update checker: {e}")
    else:
        logger.info("Update checker disabled via UPDATE_CHECK_ENABLED=false")

    # ── Main Loop ────────────────────────────────────────────────────────────
    # Start the job queue worker
    await start_job_queue()

    # Investigations left queued/running by a previous process can never finish.
    try:
        from investigation_orchestrator import InvestigationOrchestrator
        n = InvestigationOrchestrator.recover_interrupted()
        if n:
            logger.warning(f"Marked {n} interrupted investigation(s) as failed (retry available)")
    except Exception as e:
        logger.error(f"Investigation recovery failed: {e}")
    
    # Initialize the InsightScheduler (Fix #9)
    def make_insight_engine(org_id: int, threshold_pct: float = 10.0):
        try:
            from main import AnalyticsAgent
            from insight_engine import InsightEngine

            with SessionLocal() as session:
                org = session.query(Organization).filter(Organization.id == org_id).first()
                if not org:
                    return None

            conn_str = get_org_connection_string(org)
            if not conn_str:
                return None

            db_manager     = DatabaseManager(connection_string=conn_str)
            agent          = AnalyticsAgent(connection_string=conn_str, observability_tags=[f"org:{org_id}"])
            schema_summary = db_manager.get_schema_summary() if hasattr(db_manager, "get_schema_summary") else ""
            return InsightEngine(
                db_manager=db_manager,
                agent=agent,
                org_id=org_id,
                threshold_pct=threshold_pct,
                conn_str=conn_str,
                schema_summary=schema_summary,
            )
        except Exception as exc:
            logger.warning(f"[Insights] Could not create engine for org {org_id}: {exc}")
            return None
        
    insight_scheduler = InsightScheduler(
        engine_factory=make_insight_engine,
        interval_minutes=60
    )
    await insight_scheduler.start()

    yield
    
    # ── Cleanup ──────────────────────────────────────────────────────────────
    if insight_scheduler:
        await insight_scheduler.stop()
    await stop_job_queue()
    try:
        from investigation_orchestrator import shutdown_investigation_pool
        shutdown_investigation_pool()
    except Exception:
        pass
    shutdown_scheduler()
    logger.info("Application shutdown complete.")


app = FastAPI(
    title="Vela Agent API",
    description="Production-ready RAG AI Agent platform API",
    version=get_current_version(),
    lifespan=lifespan,
)

from slowapi.errors import RateLimitExceeded
from slowapi import _rate_limit_exceeded_handler
from dependencies import limiter

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


from starlette.exceptions import HTTPException as _StarletteHTTPException
from fastapi.exceptions import RequestValidationError as _RequestValidationError
import friendly_errors as _fe


@app.exception_handler(_StarletteHTTPException)
async def friendly_http_exception_handler(request: Request, exc: _StarletteHTTPException):
    """Technical details never reach the screen: raw driver/Python text is replaced with plain language.
    The original is logged with a reference id so support can find it."""
    detail = exc.detail
    if isinstance(detail, str):
        detail = _fe.rewrite_known(_fe.strip_status_prefix(detail))   # also "400: Invite token..." -> "Invite token..."
    if isinstance(detail, str) and _fe.looks_raw(detail):
        ref = _fe.new_ref()
        logger.error(f"[{ref}] {request.method} {request.url.path} -> {exc.status_code}: {_fe.mask_secrets(detail)[:2000]}")
        detail = _fe.humanize(detail, exc.status_code, ref)
    return JSONResponse(status_code=exc.status_code, content={"detail": detail},
                        headers=getattr(exc, "headers", None))


@app.exception_handler(_RequestValidationError)
async def friendly_validation_handler(request: Request, exc: _RequestValidationError):
    errors = exc.errors()
    safe = [{"loc": list(e.get("loc", [])), "msg": str(e.get("msg", "")), "type": str(e.get("type", ""))} for e in errors]
    return JSONResponse(status_code=422, content={"detail": _fe.validation_message(safe), "errors": safe})


@app.exception_handler(RAGAgentError)
async def rag_agent_exception_handler(request: Request, exc: RAGAgentError):
    """Global handler for custom application errors."""
    ref = _fe.new_ref()
    logger.error(f"[{ref}] RAG Agent Error: {exc.message}", exc_info=True)

    status_code = 400
    if "Authentication" in exc.__class__.__name__:
        status_code = 401
    elif "Permission" in exc.__class__.__name__:
        status_code = 403
    elif "NotFound" in exc.__class__.__name__:
        status_code = 404
    elif "Connection" in exc.__class__.__name__:
        status_code = 503

    return JSONResponse(
        status_code=status_code,
        content={
            "detail": _fe.humanize(exc.user_message, status_code, ref),
            "error_type": exc.__class__.__name__,
            "ref": ref,
        },
    )


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    """Fail-safe handler for any unhandled exceptions."""
    ref = _fe.new_ref()
    logger.error(f"[{ref}] Unhandled Exception on {request.method} {request.url.path}: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={
            "detail": _fe.humanize(exc, 500, ref),
            "error_type": "InternalServerError",
            "ref": ref,
        },
    )


# H-3 fix: restrict /metrics to loopback/internal callers only
import ipaddress as _ipaddress

def _metrics_guard(request: Request):
    client_host = request.client.host if request.client else "0.0.0.0"
    try:
        addr = _ipaddress.ip_address(client_host)
        if not (addr.is_loopback or addr.is_private):
            from fastapi.responses import JSONResponse as _JR
            raise HTTPException(status_code=403, detail="Metrics access restricted.")
    except ValueError:
        raise HTTPException(status_code=403, detail="Metrics access restricted.")

Instrumentator().instrument(app).expose(
    app,
    include_in_schema=False,
    dependencies=[Depends(_metrics_guard)],
)

# ── Security & Logging Middlewares ───────────────────────────────────────────
@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    # M-1 fix: removed 'unsafe-inline' and 'unsafe-eval' from script-src.
    # If your Vite build needs inline styles, move them to hashed/nonced directives.
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' data: https://fonts.gstatic.com; "
        "img-src 'self' data: https:; "
        "connect-src 'self' ws: wss: https:; "
        "object-src 'none'; "
        "base-uri 'self';"
    )
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response

@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Log every request method, path, headers, and response status code."""
    import time
    start_time = time.time()
    response = await call_next(request)
    duration = time.time() - start_time
    logger.info(
        f"DEBUG REQ: {request.method} {request.url} "
        f"STATUS: {response.status_code} ({duration:.2f}s) "
        f"CLIENT: {request.client.host if request.client else 'unknown'}"
    )
    return response

# ── Health check (used by Tauri desktop sidecar to detect startup) ────────
@app.get("/health")
async def health_check():
    """Health check endpoint for desktop app sidecar management."""
    schema = None
    try:
        from db_migrate import current_revision, head_revision
        from models import engine as _eng
        schema = {"revision": current_revision(_eng), "head": head_revision()}
        schema["up_to_date"] = schema["revision"] == schema["head"]
    except Exception:
        pass
    return {"status": "ok", "version": os.getenv("APP_VERSION", "2.7.0"), "schema": schema}


@app.get("/api/setup/status")
async def setup_status():
    """
    Returns whether the app is fully configured.
    The desktop frontend calls this on launch to decide whether to show
    the setup wizard or go straight to the main app.
    """
    import config as _config_mod
    is_desktop = os.getenv("ENVIRONMENT", "").lower() == "desktop"
    has_llm_key = bool(
        os.getenv("LLM_API_KEY") or
        os.getenv("OPENAI_API_KEY") or
        os.getenv("ANTHROPIC_API_KEY") or
        os.getenv("AZURE_OPENAI_API_KEY") or
        os.getenv("GOOGLE_API_KEY")
    )
    try:
        # If the current config validates cleanly the app is ready
        _config_mod.config.agent.validate()
        configured = True
    except Exception:
        configured = False

    return {
        "desktop_mode": is_desktop,
        "configured": configured,
        "needs_setup": is_desktop and not configured,
        "llm_provider": os.getenv("LLM_PROVIDER", "openai"),
    }


# ── Desktop configuration endpoint ───────────────────────────────────────
# C-2 fix: only available in desktop mode; returns 404 in all other environments.
if os.getenv("ENVIRONMENT", "development").lower() == "desktop":
    @app.post("/api/desktop/configure")
    async def desktop_configure(request: Request):
        """Save LLM configuration from the desktop setup wizard (desktop mode only)."""
        body = await request.json()
        env_path = desktop_boot.env_file()

        lines_to_write = []
        existing = {}
        if os.path.exists(env_path):
            with open(env_path, "r") as f:
                for line in f:
                    if "=" in line and not line.strip().startswith("#"):
                        key = line.split("=", 1)[0].strip()
                        existing[key] = line
                    lines_to_write.append(line)

        updates = {}
        if body.get("llm_provider"):
            updates["LLM_PROVIDER"] = body["llm_provider"]
        if body.get("llm_api_key"):
            updates["LLM_API_KEY"] = body["llm_api_key"]
        if body.get("llm_model_name"):
            updates["LLM_MODEL_NAME"] = body["llm_model_name"]
        if body.get("azure_endpoint"):
            updates["AZURE_OPENAI_ENDPOINT"] = body["azure_endpoint"]
        if body.get("llm_base_url"):
            updates["LLM_BASE_URL"] = body["llm_base_url"]

        # H-4 fix: strip newlines/carriage-returns from values to prevent
        # env-file injection (e.g. "sk-real\nJWT_SECRET=evil")
        safe_updates = {}
        for key, value in updates.items():
            safe_value = str(value).replace("\n", "").replace("\r", "")
            safe_updates[key] = safe_value
            new_line = f"{key}={safe_value}\n"
            if key in existing:
                lines_to_write = [new_line if l.startswith(f"{key}=") else l
                                  for l in lines_to_write]
            else:
                lines_to_write.append(new_line)

        with open(env_path, "w") as f:
            f.writelines(lines_to_write)

        # Apply new values to the live process environment so the config
        # hot-reloads without requiring an app restart.
        for key, value in safe_updates.items():
            os.environ[key] = value

        # Hot-reload the global config — validates the new key immediately
        # and returns an error to the wizard if it is invalid.
        try:
            import config as _config_mod
            _config_mod.config = _config_mod.AppConfig.from_env()
        except Exception as reload_err:
            raise HTTPException(
                status_code=422,
                detail=f"Key saved but config validation failed: {reload_err}"
            )

        return {
            "status": "ok",
            "message": "Configuration saved and applied. No restart needed.",
        }

    @app.post("/api/desktop/models")
    async def desktop_list_models(request: Request):
        """
        Setup-wizard helper: list the models a key can use *before* saving it.
        Desktop mode only; the key is used for this one request and not stored.
        """
        from fastapi.concurrency import run_in_threadpool
        from llm_models import discover_models
        body = await request.json()
        provider = str(body.get("provider", "")).strip()
        if not provider:
            raise HTTPException(status_code=422, detail="provider is required")
        return await run_in_threadpool(
            discover_models, provider, body.get("api_key") or None,
            body.get("base_url") or None, body.get("azure_endpoint") or None)

    @app.get("/api/desktop/backups")
    async def desktop_backups():
        import backup as _backup
        return {"folder": _backup.backup_dir(), "keep": _backup.keep_count(), "backups": _backup.list_backups()}

    @app.post("/api/desktop/backup")
    async def desktop_backup_now():
        import backup as _backup
        try:
            path = await run_in_threadpool(_backup.create)
        except _backup.BackupError as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        return {"name": os.path.basename(path), "bytes": os.path.getsize(path)}

    @app.get("/api/desktop/backups/{name}")
    async def desktop_backup_download(name: str):
        import re as _re
        import backup as _backup
        from fastapi.responses import FileResponse
        if not _re.fullmatch(r"vela-admin-\d{8}-\d{6}\.(sqlite|dump)", name):
            raise HTTPException(status_code=404, detail="No such backup.")
        path = os.path.join(_backup.backup_dir(), name)
        if not os.path.isfile(path):
            raise HTTPException(status_code=404, detail="No such backup.")
        return FileResponse(path, filename=name, media_type="application/octet-stream")

    @app.get("/api/desktop/status")
    async def desktop_status():
        """Return LLM configuration status so the setup wizard knows whether to show."""
        has_key = bool(
            os.getenv("LLM_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or os.getenv("ANTHROPIC_API_KEY")
            or os.getenv("GOOGLE_API_KEY")
            or os.getenv("GEMINI_API_KEY")
            or os.getenv("HF_TOKEN")
            or os.getenv("DEEPSEEK_API_KEY")
            or os.getenv("DASHSCOPE_API_KEY")
            or os.getenv("QWEN_API_KEY")
            or os.getenv("MISTRAL_API_KEY")
            or os.getenv("GROQ_API_KEY")
        )
        return {
            "llm_configured": has_key,
            "llm_provider": os.getenv("LLM_PROVIDER", ""),
            "llm_model": os.getenv("LLM_MODEL_NAME", ""),
        }


# M-3 fix: debug endpoints only in "development" (not staging, not production)
if os.getenv("ENVIRONMENT", "development").lower() == "development":
    @app.get("/debug/routes")
    async def get_all_routes():
        """Return a list of all registered routes and their methods."""
        routes = []
        for r in app.routes:
            if hasattr(r, "path"):
                methods = list(getattr(r, "methods", []))
                routes.append({"path": r.path, "methods": methods, "name": getattr(r, "name", "")})
        return {"total": len(routes), "routes": routes}

    @app.post("/app-level-post-test")
    async def app_level_post_test():
        return {"message": "App-level POST works"}

# ── CORS ──────────────────────────────────────────────────────────────────────
_DEV_ORIGINS = ["http://localhost:5173", "http://localhost:3000", "http://127.0.0.1:5173"]
_ENVIRONMENT = os.getenv("ENVIRONMENT", "development").lower()
_raw_cors    = os.getenv("CORS_ORIGINS", "").strip()


def _parse_and_validate_origins(raw: str) -> list[str]:
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    bad = []
    for o in origins:
        if "*" in o:
            bad.append(f"{o!r} — wildcards are not allowed")
        elif not (o.startswith("http://") or o.startswith("https://")):
            bad.append(f"{o!r} — must start with http:// or https://")
    if bad:
        raise ValueError("Invalid CORS origins:\n  " + "\n  ".join(bad))
    seen: set[str] = set()
    return [x for x in origins if not (x in seen or seen.add(x))]  # type: ignore


if _raw_cors:
    try:
        cors_origins = _parse_and_validate_origins(_raw_cors)
    except ValueError as _cors_err:
        raise RuntimeError(
            f"[CORS] CORS_ORIGINS is invalid and the server cannot start safely.\n"
            f"{_cors_err}\n"
            "Fix CORS_ORIGINS in your .env or environment variables."
        ) from _cors_err
    logger.info(f"[CORS] Allowing origins: {cors_origins}")
else:
    if _ENVIRONMENT == "production":
        raise RuntimeError(
            "[CORS] CORS_ORIGINS must be set explicitly in production.\n"
            "Example: CORS_ORIGINS=https://app.vela.ai\n"
            "Refusing to start — an unconfigured CORS allowlist would silently "
            "break authentication for every user."
        )
    cors_origins = _DEV_ORIGINS
    logger.warning(
        f"[CORS] CORS_ORIGINS not set — using dev defaults {_DEV_ORIGINS}. "
        "Set CORS_ORIGINS=<your frontend URL> before deploying to production."
    )

# M-2 fix: enumerate only the headers the frontend actually needs instead of "*"
_CORS_ALLOW_HEADERS = [
    "Authorization", "Content-Type", "X-API-KEY", "Accept",
    "X-Requested-With", "Cache-Control",
]
_CORS_EXPOSE_HEADERS = ["Content-Disposition", "X-Total-Count"]

# M-2 fix: removed "http://0.0.0.0" variants — not a real browser origin
_PERMISSIVE_ORIGINS = [
    "http://localhost:5173", "http://127.0.0.1:5173",
    "http://localhost:3000", "http://127.0.0.1:3000",
    "http://localhost",      "http://127.0.0.1",
]

class _CollapseSlashes:
    """Treat '//auth/login' like '/auth/login' (a trailing slash in the frontend's API address causes this)."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            path = scope.get("path", "")
            if path.startswith("//"):
                fixed = "/" + path.lstrip("/")
                scope = dict(scope, path=fixed, raw_path=fixed.encode())
        await self.app(scope, receive, send)


app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins + (_PERMISSIVE_ORIGINS if _ENVIRONMENT != "production" else []),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=_CORS_ALLOW_HEADERS,
    expose_headers=_CORS_EXPOSE_HEADERS,
)
app.add_middleware(_CollapseSlashes)


class _RealClientIP:
    """Behind a hosting proxy (Railway) every request appears to come from the proxy.
    Use the address the proxy recorded, so rate limits are per visitor, not shared by everyone.

    Takes the entry `TRUST_PROXY_HOPS` from the right of X-Forwarded-For (default 1): the proxy
    appends the real address on the right, while anything a visitor sends sits to its left and
    cannot be used to dodge limits. Off on the desktop app (no proxy there).
    """

    def __init__(self, app, hops: int = 1):
        self.app, self.hops = app, max(1, hops)

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            for k, v in scope.get("headers", []):
                if k == b"x-forwarded-for":
                    parts = [p.strip() for p in v.decode("latin-1").split(",") if p.strip()]
                    if len(parts) >= self.hops:
                        scope = dict(scope)
                        scope["client"] = (parts[-self.hops], (scope.get("client") or ("", 0))[1])
                    break
        await self.app(scope, receive, send)


if os.getenv("ENVIRONMENT", "").lower() != "desktop" and os.getenv("TRUST_PROXY", "1").lower() not in ("0", "false"):
    app.add_middleware(_RealClientIP, hops=int(os.getenv("TRUST_PROXY_HOPS", "1")))

# SPA Fallback Path Logic
def get_static_dir():
    # Fix: api.py is in backend/, so project_root is parent of backend/
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # Try multiple standard locations
    dirs = [
        os.path.join(project_root, "frontend", "dist"),
        os.path.join(project_root, "front-end", "dist"),
        os.path.join(os.path.dirname(project_root), "frontend", "dist"),
        "/app/static",
        "/app/frontend/dist"
    ]
    for d in dirs:
        if os.path.exists(d):
            return d
    return dirs[0]  # Fallback to first

static_dir = get_static_dir()
logger.info(f"Using static directory: {static_dir} (exists: {os.path.exists(static_dir)})")

app.include_router(integrations.router, prefix="/integrations", tags=["Integrations"])
app.include_router(auth.router,            prefix="/auth",           tags=["Authentication"])
app.include_router(totp.router,            prefix="/auth",           tags=["Two-Factor Auth"])
app.include_router(data.router,                                      tags=["Data Management"])
app.include_router(analytics.router,                                 tags=["Analytics"])
app.include_router(branding.router,                                  tags=["Branding"])
app.include_router(sessions.router,                                  tags=["Chat Sessions"])
app.include_router(transformations.router,                           tags=["Data Transformations"])
app.include_router(alerts.router,                                    tags=["Alerts"])
app.include_router(dashboards.router,                                tags=["Dashboards"])
app.include_router(insights.router,                                  tags=["Insights"])
app.include_router(org_context.router,                               tags=["Organization Context"])
app.include_router(admin.router,                                     tags=["Admin"])
app.include_router(billing.router,         prefix="/billing",        tags=["Billing Analytics"])
app.include_router(query_templates.router,                           tags=["Query Templates"])
app.include_router(schema_diagram.router,                            tags=["Schema Diagram"])
app.include_router(card_comments.router,                             tags=["Card Comments"])
app.include_router(sheets.router,                                    tags=["Google Sheets Sync"])
app.include_router(data_permissions.router,                          tags=["Data Permissions"])
app.include_router(audit.router,                                     tags=["Audit Trail"])
app.include_router(sso.router,                                       tags=["SSO / SAML"])
app.include_router(cloud_storage_router.router,                      tags=["Cloud Storage"])
app.include_router(data_quality.router,                              tags=["Data Quality"])
app.include_router(notebooks_router.router,                          tags=["Notebooks"])
app.include_router(impact_router.router,                             tags=["Impact Analysis"])
app.include_router(data_access_router.router,                        tags=["Data Access"])
app.include_router(analytics_interpret_router.router,                tags=["Analytics Interpretation"])
app.include_router(business_profile_router.router,                   tags=["Business Profile"])
app.include_router(cross_analysis_router.router,                     tags=["Cross-Analytical Intelligence"])
app.include_router(notifications_router.router,                      tags=["Notifications"])
app.include_router(stream_sources_router.router, prefix="/stream-sources", tags=["Stream Sources"])
app.include_router(workspaces_router.router,     prefix="/workspaces",     tags=["Workspaces"])
app.include_router(connectors_router.router,    prefix="/connectors",     tags=["Customer-Hosted Connector"])
app.include_router(user_profile_router.router,                           tags=["User Profile"])
app.include_router(investigations_router.router,                         tags=["Investigations"])
app.include_router(recommendations_router.router,                        tags=["Recommendations"])
app.include_router(bi_overview_router.router,                            tags=["BI Overview"])
app.include_router(knowledge_router.router,                               tags=["Business Knowledge"])
app.include_router(catalog_router.router,                                 tags=["Data Catalog"])
app.include_router(fact_check_router.router,                              tags=["Fact Check"])
app.include_router(llm_router.router,                                    tags=["LLM"])


@app.get("/")
async def root():
    """Root endpoint for health checks and API status."""
    return {
        "status": "online",
        "message": "Vela API is running",
        "version": get_current_version(),
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


# ── WebSocket Streaming ───────────────────────────────────────────────────────
@app.websocket("/ws/stream/{table_name}")
async def websocket_endpoint(websocket: WebSocket, table_name: str, api_key: Optional[str] = None):
    if not api_key:
        await websocket.close(code=4003)
        return
    org = get_org_by_api_key(api_key)
    if not org:
        await websocket.close(code=4003)
        return
    conn_str = get_org_connection_string(org)
    if not conn_str:
        await websocket.close(code=4000)
        return

    from validators import TableNameValidator
    try:
        TableNameValidator.validate(table_name)
    except Exception:
        await websocket.close(code=4001, reason="Invalid table name")
        return

    await websocket.accept()

    # ── Ping task: send a heartbeat every 20 s to prevent silent drops ────
    async def _ping_loop():
        try:
            while True:
                await asyncio.sleep(20)
                await websocket.send_text(json.dumps({"_ping": True}))
        except Exception:
            pass

    ping_task = asyncio.create_task(_ping_loop())

    try:
        db = DatabaseManager(connection_string=conn_str)
        try:
            available_tables = db.get_tables()
            if table_name not in available_tables:
                await websocket.send_text(json.dumps({"error": f"Table '{table_name}' not found"}))
                await websocket.close(code=4001, reason="Table not found")
                return

            dialect    = db.engine.dialect.name
            id_col     = "ctid" if dialect == "postgresql" else "rowid"
            safe_table = f'"{table_name}"'

            # ── Bootstrap: send up to 20 existing rows immediately ─────────
            bootstrap_q = (
                f"SELECT *, {id_col} as _stream_id FROM {safe_table} "
                f"ORDER BY {id_col} DESC LIMIT 20"
            )
            boot_rows = await run_in_threadpool(db.execute_query, bootstrap_q)
            last_sent_id = None
            if boot_rows:
                # Send oldest-first so the chart builds left-to-right
                for row in reversed(boot_rows):
                    row.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
                    last_sent_id = row.pop("_stream_id", None)
                    await websocket.send_text(json.dumps(row, default=str))

            # ── Incremental loop: fetch ALL rows newer than last_sent_id ──
            # Adaptive poll interval:
            #   • 200 ms when rows are arriving (keep latency low)
            #   • backs off up to 2 s when the table is idle (saves DB load)
            poll_interval = 0.5
            idle_polls = 0

            while True:
                await asyncio.sleep(poll_interval)

                if last_sent_id is None:
                    # table was empty at bootstrap; check for the first row
                    q = (
                        f"SELECT *, {id_col} as _stream_id FROM {safe_table} "
                        f"ORDER BY {id_col} ASC LIMIT 50"
                    )
                else:
                    # Fetch every row inserted since the last one we sent
                    q = (
                        f"SELECT *, {id_col} as _stream_id FROM {safe_table} "
                        f"WHERE {id_col} > {last_sent_id} "
                        f"ORDER BY {id_col} ASC LIMIT 50"
                    )

                new_rows = await run_in_threadpool(db.execute_query, q)
                if new_rows:
                    # Data is flowing — tighten the interval
                    idle_polls = 0
                    poll_interval = max(0.2, poll_interval * 0.5)
                    for row in new_rows:
                        row.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
                        last_sent_id = row.pop("_stream_id", None)
                        await websocket.send_text(json.dumps(row, default=str))
                else:
                    # No new rows — gradually back off (saves DB round-trips)
                    idle_polls += 1
                    if idle_polls >= 4:
                        poll_interval = min(poll_interval * 1.5, 2.0)
        finally:
            db.close()
    except WebSocketDisconnect:
        logger.info(f"WebSocket disconnected: {table_name}")
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        try:
            await websocket.close()
        except Exception:
            pass
    finally:
        ping_task.cancel()


# ── WebSocket: Push-based Event Stream (Kafka / CDC) ─────────────────────────
# Unlike the poll-based handler above, this endpoint makes NO periodic queries.
# It opens an AIOKafkaConsumer and forwards each message the broker pushes to it
# immediately — zero extra latency, no wasted round-trips to the DB.
#
# CDC (Debezium) messages carry an envelope  {before, after, op, source, ...}.
# We normalise them so the frontend receives the same flat-row format used by
# the poll-based endpoint.
@app.websocket("/ws/stream-events/{source_id}")
async def event_stream_websocket(
    websocket: WebSocket,
    source_id: int,
    api_key: Optional[str] = None,
):
    # ── Auth ─────────────────────────────────────────────────────────────────
    if not api_key:
        await websocket.close(code=4003, reason="Missing api_key")
        return
    org = get_org_by_api_key(api_key)
    if not org:
        await websocket.close(code=4003, reason="Invalid api_key")
        return

    # ── Resolve source config ─────────────────────────────────────────────────
    try:
        from routers.stream_sources import get_stream_source_config, _apply_kafka_security
        source = get_stream_source_config(org.id, source_id)
    except HTTPException as exc:
        await websocket.close(code=4004, reason=exc.detail)
        return

    details     = source["connection_details"]
    source_type = source["source_type"]   # 'kafka' or 'cdc_kafka'
    bootstrap   = details.get("bootstrap_servers", "localhost:9092")
    topic       = details.get("topic", "")
    group_id    = details.get("group_id", f"vela-ai-{org.id}-{source_id}")

    # ── Check aiokafka availability before accepting ───────────────────────────
    try:
        from aiokafka import AIOKafkaConsumer
    except ImportError:
        await websocket.close(
            code=4500,
            reason="aiokafka not installed — add it to requirements.txt",
        )
        return

    await websocket.accept()

    # ── Ping task ─────────────────────────────────────────────────────────────
    async def _ping_loop():
        try:
            while True:
                await asyncio.sleep(20)
                await websocket.send_text(json.dumps({"_ping": True}))
        except Exception:
            pass

    ping_task = asyncio.create_task(_ping_loop())

    consumer = None
    try:
        consumer_kwargs: dict = {
            "bootstrap_servers": bootstrap,
            "group_id": group_id,
            # Start from the latest offset so the client only sees new events.
            # Set auto_offset_reset='earliest' to replay from the beginning.
            "auto_offset_reset": details.get("auto_offset_reset", "latest"),
            "enable_auto_commit": True,
        }
        _apply_kafka_security(consumer_kwargs, details)

        consumer = AIOKafkaConsumer(topic, **consumer_kwargs)
        await consumer.start()

        # Notify the frontend that the connection is live
        await websocket.send_text(json.dumps({
            "_connected": True,
            "source": source["name"],
            "type": source_type,
            "topic": topic,
        }))

        async for msg in consumer:
            # Decode message value — most Kafka producers write JSON
            try:
                raw = json.loads(msg.value)
            except (json.JSONDecodeError, UnicodeDecodeError):
                raw = {"_raw": msg.value.decode("utf-8", errors="replace")}

            # ── CDC normalisation (Debezium envelope) ─────────────────────────
            # Debezium wraps changes in {op, before, after, source, ...}.
            # We flatten the 'after' payload (or 'before' for deletes) so the
            # frontend gets the same flat dict it expects from the poll endpoint.
            if source_type == "cdc_kafka" and isinstance(raw, dict):
                op = raw.get("op", "")            # c=create, u=update, d=delete, r=read
                payload = raw.get("after") or raw.get("before") or raw
                if isinstance(payload, dict):
                    payload["_cdc_op"] = op
                    payload["_cdc_source"] = raw.get("source", {}).get("table", "")
                    raw = payload

            raw.setdefault("timestamp", datetime.now(timezone.utc).isoformat())

            await websocket.send_text(json.dumps(raw, default=str))

    except WebSocketDisconnect:
        logger.info(f"Event stream WS disconnected: source_id={source_id}")
    except Exception as exc:
        logger.error(f"Event stream WS error (source_id={source_id}): {exc}")
        try:
            await websocket.send_text(json.dumps({"_error": str(exc)}))
            await websocket.close()
        except Exception:
            pass
    finally:
        ping_task.cancel()
        if consumer is not None:
            try:
                await consumer.stop()
            except Exception:
                pass


# ── SPA Static Files ──────────────────────────────────────────────────────────
# Fix #14: The catch-all is GET-only. Registering it with POST/PUT/DELETE/OPTIONS
# caused FastAPI to match API requests (e.g. POST /auth/register) against this
# handler instead of the real router endpoints, producing spurious 405 errors.
if os.path.exists(static_dir):
    assets_dir = os.path.join(static_dir, "assets")
    if os.path.exists(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

# ── Uploads Static Files ──────────────────────────────────────────────────────
# Ensure uploads directory exists and is served
backend_dir = os.path.dirname(os.path.abspath(__file__))
uploads_root = os.path.join(backend_dir, "static", "uploads")
os.makedirs(uploads_root, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=uploads_root), name="uploads")

@app.get("/{full_path:path}")
async def serve_spa(request: Request, full_path: str):
    # API Guard: Never serve HTML for paths that should be handled by API routers
    # Also exclude FastAPI's built-in docs routes so Swagger UI remains reachable.
    if any(full_path.startswith(p) for p in [
        "auth", "data", "integrations", "analytics", "branding", "sessions",
        "transformations", "alerts", "dashboards", "insights", "org_context", "admin",
        "workspaces", "stream-sources",
        "docs", "redoc", "openapi.json",
    ]):
        return JSONResponse(status_code=404, content={"detail": f"Route '{full_path}' not found in API."})

    # C-1 fix: resolve the real path and confirm it stays inside static_dir.
    # Without this, requests like GET /../../etc/passwd escape the static root.
    _static_root = os.path.realpath(static_dir)
    file_path    = os.path.realpath(os.path.join(_static_root, full_path))
    if not file_path.startswith(_static_root + os.sep) and file_path != _static_root:
        return JSONResponse(status_code=404, content={"detail": "Not found."})

    if os.path.exists(file_path) and os.path.isfile(file_path):
        return FileResponse(file_path)
    index_path = os.path.join(_static_root, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {"error": "Frontend not found"}

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8000"))
    host = os.getenv("HOST", "0.0.0.0")
    uvicorn.run(
        app,
        host=host,
        port=port,
        # log_config=None: skip uvicorn's dictConfig-based logging setup.
        # In a PyInstaller --onefile bundle, uvicorn.logging.DefaultFormatter
        # is not discoverable via the string reference in dictConfig, which
        # raises "ValueError: Unable to configure formatter 'default'".
        # Our logging_config.py already sets up all handlers, so this is safe.
        log_config=None,
    )
