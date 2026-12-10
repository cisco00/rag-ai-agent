"""
routers/llm.py — inspect the server's configured LLM provider / model.

GET /llm/models   (owner / admin / superuser)
    Lists the chat models the *server-configured* key can use and says whether
    the currently configured LLM_MODEL_NAME is among them, so a retired model
    is visible in the UI instead of surfacing as a 404 at query time.
"""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

from auth import get_current_user
from llm_models import discover_models, pick_replacement

router = APIRouter()


@router.get("/llm/models")
async def list_server_models(user=Depends(get_current_user)):
    if not (user.get("is_superuser") or user.get("role") in ("owner", "admin")):
        raise HTTPException(status_code=403, detail="Owner or admin access required.")

    import config as _cfg
    agent_cfg = _cfg.config.agent
    provider = agent_cfg.model_provider
    current = agent_cfg.model_name

    result = await run_in_threadpool(discover_models, provider, config=agent_cfg)
    available = result["models"]
    return {
        "provider": provider,
        "current_model": current,
        "current_model_available": (current in available) if available else None,
        "suggested_model": (pick_replacement(current, available)
                            if available and current not in available else None),
        "models": available,
        "error": result["error"],
    }
