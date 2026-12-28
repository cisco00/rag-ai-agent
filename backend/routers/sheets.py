"""
routers/sheets.py — Feature #8: Google Sheets / Excel Live Sync
"""

import html as html_mod
import json
from typing import Optional
from fastapi import APIRouter, HTTPException, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, HTMLResponse
from pydantic import BaseModel

from dependencies import get_current_org
from auth import get_current_user
from google_sheets import (
    GOOGLE_CONFIGURED,
    get_auth_url,
    exchange_code,
    create_new_sheet,
    list_syncs,
    get_sync,
    create_sync,
    delete_sync,
    run_sync,
    make_state,
    check_state,
    schedule_sync,
    validate_query,
    validate_cron,
)

router = APIRouter()


# ── Request models ─────────────────────────────────────────────────────────────

class SyncCreate(BaseModel):
    name: str
    query_text: str
    spreadsheet_id: Optional[str] = None   # None → create new
    spreadsheet_name: Optional[str] = None  # used when creating new
    worksheet_name: str = "Vela Sync"
    cron_schedule: Optional[str] = None
    access_token: str
    refresh_token: str


class ExchangeCodeRequest(BaseModel):
    code: str
    state: str = ""


# ── Routes ─────────────────────────────────────────────────────────────────────

@router.get("/sheets/status")
async def sheets_status():
    """Returns whether Google OAuth is configured server-side."""
    return {"configured": GOOGLE_CONFIGURED}


@router.get("/sheets/auth-url")
async def auth_url(
    state: str = Query(default=""),   # ignored: we issue our own signed state
    org=Depends(get_current_org),
):
    """Return the Google OAuth consent page URL."""
    if not GOOGLE_CONFIGURED:
        raise HTTPException(
            status_code=503,
            detail="Google OAuth not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.",
        )
    try:
        signed = make_state(org.id)
        url = get_auth_url(state=signed)
        return {"url": url, "state": signed}
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))


@router.get("/sheets/callback")
async def oauth_callback(
    request: Request,
    code: str = Query(default=""),
    error: str = Query(default=""),
    state: str = Query(default=""),
):
    """
    Google OAuth redirect landing page.

    After the user approves access Google redirects here with ?code=... .
    This page posts the code back to the opener window via postMessage so
    the popup can close itself and the main page can exchange it for tokens.
    """
    if error:
        # Sanitise the user-supplied `error` parameter before embedding in HTML/JS
        safe_error_html = html_mod.escape(error)           # for HTML text nodes
        safe_error_js   = json.dumps(error)                # for JavaScript string literals
        html = f"""<!DOCTYPE html>
<html>
<head><title>Google Auth</title>
<style>
  body {{ font-family: system-ui, sans-serif; display: flex; align-items: center;
         justify-content: center; min-height: 100vh; margin: 0; background: #0f172a; color: #f1f5f9; }}
  .card {{ background: #1e293b; border: 1px solid #ef4444; border-radius: 12px;
           padding: 32px; max-width: 400px; text-align: center; }}
  h2 {{ color: #ef4444; margin: 0 0 12px; }}
</style>
</head>
<body>
<div class="card">
  <h2>Sign-in failed</h2>
  <p style="color:#94a3b8">{safe_error_html}</p>
  <button onclick="window.close()" style="margin-top:16px;padding:8px 20px;background:#3b82f6;color:#fff;border:none;border-radius:8px;cursor:pointer">Close</button>
</div>
<script>
  (function() {{
    var msg = {{ type: 'google-oauth-error', error: {safe_error_js} }};
    try {{ if (window.opener) window.opener.postMessage(msg, '*'); }} catch(e) {{}}
    try {{ var bc = new BroadcastChannel('vela-google-oauth'); bc.postMessage(msg); bc.close(); }} catch(e) {{}}
    setTimeout(function() {{ window.close(); }}, 300);
  }})();
</script>
</body>
</html>"""
        return HTMLResponse(content=html)

    # Sanitise user-supplied query parameters before embedding in HTML/JS
    safe_code_js  = json.dumps(code)    # proper JSON string literal — safe in JS context
    safe_state_js = json.dumps(state)   # ditto
    html = f"""<!DOCTYPE html>
<html>
<head><title>Google Auth</title>
<style>
  body {{ font-family: system-ui, sans-serif; display: flex; align-items: center;
         justify-content: center; min-height: 100vh; margin: 0; background: #0f172a; color: #f1f5f9; }}
  .card {{ background: #1e293b; border: 1px solid #22c55e; border-radius: 12px;
           padding: 32px; max-width: 400px; text-align: center; }}
  .spinner {{ width: 40px; height: 40px; border: 3px solid #334155;
              border-top-color: #3b82f6; border-radius: 50%;
              animation: spin 0.8s linear infinite; margin: 0 auto 16px; }}
  @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
  #msg {{ color: #94a3b8; margin: 0 0 16px; }}
  #closebtn {{ display: none; margin-top: 12px; padding: 8px 20px;
               background: #3b82f6; color: #fff; border: none;
               border-radius: 8px; cursor: pointer; font-size: 14px; }}
</style>
</head>
<body>
<div class="card">
  <div class="spinner" id="spinner"></div>
  <p id="msg">Completing sign-in…</p>
  <button id="closebtn" onclick="window.close()">Close this window</button>
</div>
<script>
  (function() {{
    var msg = {{ type: 'google-oauth-code', code: {safe_code_js}, state: {safe_state_js} }};

    // Method 1 — BroadcastChannel (same-origin tabs, survives Google COOP headers)
    try {{
      var bc = new BroadcastChannel('vela-google-oauth');
      bc.postMessage(msg);
      bc.close();
    }} catch(e) {{}}

    // Method 2 — postMessage to opener (works when opener ref is preserved)
    try {{ if (window.opener) window.opener.postMessage(msg, '*'); }} catch(e) {{}}

    // Close the popup; if blocked, show a manual close button after 1 s
    window.close();
    setTimeout(function() {{
      document.getElementById('spinner').style.display = 'none';
      document.getElementById('msg').textContent = 'Sign-in complete!';
      document.getElementById('closebtn').style.display = 'inline-block';
    }}, 1000);
  }})();
</script>
</body>
</html>"""
    return HTMLResponse(content=html)


@router.post("/sheets/exchange-code")
async def exchange_oauth_code(
    request: ExchangeCodeRequest,
    org=Depends(get_current_org),
):
    """Exchange a Google auth code for access + refresh tokens."""
    if not check_state(request.state, org.id):
        raise HTTPException(status_code=400,
                            detail="This Google sign-in has expired or didn't start here. Please try connecting again.")
    try:
        tokens = await run_in_threadpool(exchange_code, request.code)
        return {"status": "ok", **tokens}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/sheets/create-new")
async def create_sheet(
    body: dict,
    org=Depends(get_current_org),
):
    """Create a brand-new Google Sheet and return its id + url."""
    try:
        result = await run_in_threadpool(
            create_new_sheet,
            name=body.get("name", "Vela Export"),
            access_token=body["access_token"],
            refresh_token=body["refresh_token"],
        )
        return {"status": "ok", **result}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/sheets/syncs")
async def list_sheet_syncs(org=Depends(get_current_org)):
    """List all sync configs for the org."""
    syncs = list_syncs(org.id)
    return {"syncs": syncs, "total": len(syncs)}


@router.post("/sheets/syncs")
async def create_sheet_sync(
    request: SyncCreate,
    org=Depends(get_current_org),
    user=Depends(get_current_user),
):
    """Create a new sync config (optionally creating a new sheet first)."""
    spreadsheet_id  = request.spreadsheet_id
    spreadsheet_url = None

    try:   # check the query and schedule before we create anything in Google
        validate_query(request.query_text)
        validate_cron(request.cron_schedule)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Auto-create a new sheet if no ID provided
    if not spreadsheet_id:
        sheet_name = request.spreadsheet_name or request.name
        try:
            created = await run_in_threadpool(
                create_new_sheet,
                name=sheet_name,
                access_token=request.access_token,
                refresh_token=request.refresh_token,
            )
            spreadsheet_id  = created["spreadsheet_id"]
            spreadsheet_url = created["spreadsheet_url"]
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Failed to create sheet: {e}")

    data = {
        "name":            request.name,
        "query_text":      request.query_text,
        "spreadsheet_id":  spreadsheet_id,
        "spreadsheet_url": spreadsheet_url,
        "worksheet_name":  request.worksheet_name,
        "cron_schedule":   request.cron_schedule,
        "access_token":    request.access_token,
        "refresh_token":   request.refresh_token,
    }
    user_id = user.get("id") if user else None
    sync = create_sync(org.id, user_id, data)
    try:
        schedule_sync(sync)
    except Exception:
        pass
    sync.pop("access_token", None)
    sync.pop("refresh_token", None)
    return {"status": "success", "sync": sync}


@router.get("/sheets/syncs/{sync_id}")
async def get_sheet_sync(sync_id: int, org=Depends(get_current_org)):
    s = get_sync(sync_id, org.id)
    if not s:
        raise HTTPException(status_code=404, detail="Sync not found")
    # Never expose tokens to the client
    s.pop("access_token", None)
    s.pop("refresh_token", None)
    return {"sync": s}


@router.delete("/sheets/syncs/{sync_id}")
async def delete_sheet_sync(sync_id: int, org=Depends(get_current_org)):
    if not delete_sync(sync_id, org.id):
        raise HTTPException(status_code=404, detail="Sync not found")
    return {"status": "success"}


@router.post("/sheets/syncs/{sync_id}/run")
async def run_sheet_sync(
    sync_id: int,
    org=Depends(get_current_org),
):
    """Manually trigger a sync run now."""
    s = get_sync(sync_id, org.id)
    if not s:
        raise HTTPException(status_code=404, detail="Sync not found")

    from dependencies import get_org_connection_string
    db_url = get_org_connection_string(org)
    if not db_url:
        raise HTTPException(
            status_code=422,
            detail="There's no data to sync yet. Upload a file or connect a database on the Data page first.")
    try:
        result = await run_in_threadpool(run_sync, sync_id, org.id, db_url)
        return {"status": "success", **result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # anything else is turned into a plain-language message by the app-wide error handler
