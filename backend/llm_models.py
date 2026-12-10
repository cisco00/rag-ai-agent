"""
llm_models.py — adapt to whatever models a provider currently offers.

Model names are retired and renamed all the time (e.g. gemini-1.5-pro -> 404).
Instead of trusting a hard-coded name, this module can:

  * list the chat models available to the configured key (list_available_models)
  * pick the closest current replacement for a missing model (pick_replacement)
  * transparently retry once with that replacement (AdaptiveLLMClient)

Nothing here changes which *provider* is used, and a working model name is
never touched — recovery only triggers on a "model not found" style error.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from llm_client import LLMClient, _build_client

logger = logging.getLogger(__name__)

# model ids that are not general chat/tool-calling models
_NON_CHAT = re.compile(
    r"(embed|tts|whisper|transcrib|image|imagen|veo|audio|speech|moderation|"
    r"guard|rerank|vision-only|dall-e|aqa|robotics|live|realtime|search-preview)", re.I)
_TIERS = ("pro", "flash", "lite", "mini", "nano", "large", "medium", "small", "plus",
          "max", "turbo", "sonnet", "haiku", "opus", "instant", "versatile", "chat")
_LISTING_TTL_S = 600


def is_model_not_found(exc: BaseException) -> bool:
    """True when *exc* means 'this model name doesn't exist / isn't supported'."""
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    resp = getattr(exc, "response", None)
    if code is None and resp is not None:
        code = getattr(resp, "status_code", None)
    msg = str(exc).lower()
    if code == 404:
        return True
    return "model" in msg and any(t in msg for t in (
        "not found", "does not exist", "is not supported", "no such model",
        "unknown model", "model_not_found", "decommissioned", "has been deprecated"))


def _version_key(model_id: str) -> Tuple:
    nums = [float(n) if "." in n else int(n) for n in re.findall(r"\d+(?:\.\d+)?", model_id)]
    return tuple(nums)


def chat_models(ids: List[str]) -> List[str]:
    return [m for m in ids if not _NON_CHAT.search(m)]


def pick_replacement(requested: str, available: List[str]) -> Optional[str]:
    """
    Choose the closest available model to *requested*: same vendor family and
    tier (pro / flash / large ...), newest version, stable before preview.
    Returns None when nothing sensible exists.
    """
    pool = [m for m in chat_models(available) if m != requested]
    if not pool:
        return None
    req = requested.lower().split("/", 1)[-1]
    vendor = re.split(r"[-_.:/\d]", req, maxsplit=1)[0]            # gemini, gpt, claude, mistral ...
    family = [m for m in pool if m.lower().split("/", 1)[-1].startswith(vendor)] or pool
    tiers = [t for t in _TIERS if t in req]

    def score(m: str) -> Tuple:
        low = m.lower()
        tier_hits = sum(1 for t in tiers if t in low)
        preview = any(x in low for x in ("preview", "exp", "experimental", "beta", "-latest-"))
        legacy = bool(re.search(r"(001|002|0\d{3}|\d{8})$", low))      # dated snapshots last
        return (tier_hits, not preview, _version_key(m), not legacy)

    best = max(family, key=score)
    return best


_listing_cache: Dict[str, Tuple[float, List[str]]] = {}
_cache_lock = threading.Lock()


def list_available_models(client: LLMClient, cache_key: str = "") -> List[str]:
    """Chat-capable model ids for *client* (cached ~10 min; [] if unsupported/failed)."""
    inner = getattr(client, "inner", client)
    key = cache_key or type(inner).__name__
    now = time.monotonic()
    with _cache_lock:
        hit = _listing_cache.get(key)
        if hit and now - hit[0] < _LISTING_TTL_S:
            return hit[1]
    try:
        ids = chat_models(sorted(set(inner.list_models())))
    except Exception as exc:
        logger.warning("Could not list models for %s: %s", key, exc)
        ids = []
    with _cache_lock:
        _listing_cache[key] = (now, ids)
    return ids


# (provider, requested model) -> (timestamp, replacement); shared by all client
# instances because get_llm_client() builds a fresh client per request.
_remaps: Dict[Tuple[str, str], Tuple[float, str]] = {}


def clear_caches() -> None:
    with _cache_lock:
        _listing_cache.clear()
        _remaps.clear()


class AdaptiveLLMClient(LLMClient):
    """Wraps a real client; swaps in a current model when the requested one is gone."""

    def __init__(self, inner: LLMClient, provider: str):
        self.inner = inner
        self.provider = provider

    def list_models(self) -> List[str]:
        return self.inner.list_models()

    def chat_completion(self, model: str, *args: Any, **kwargs: Any):
        requested = model
        with _cache_lock:
            hit = _remaps.get((self.provider, model))
        if hit and time.monotonic() - hit[0] < _LISTING_TTL_S:
            model = hit[1]
        try:
            return self.inner.chat_completion(model, *args, **kwargs)
        except Exception as exc:
            if not is_model_not_found(exc):
                raise
            replacement = pick_replacement(
                model, list_available_models(self, self.provider))
            if not replacement:
                raise RuntimeError(
                    f"Model '{model}' is not available for provider '{self.provider}' and no "
                    f"replacement could be found. Set LLM_MODEL_NAME to a model your key can use."
                ) from exc
            logger.warning(
                "Model '%s' unavailable on %s — using '%s' instead. "
                "Set LLM_MODEL_NAME=%s to make this permanent.",
                model, self.provider, replacement, replacement)
            with _cache_lock:
                _remaps[(self.provider, requested)] = (time.monotonic(), replacement)
            return self.inner.chat_completion(replacement, *args, **kwargs)


def discover_models(provider: str, api_key: Optional[str] = None,
                    base_url: Optional[str] = None,
                    azure_endpoint: Optional[str] = None,
                    config: Any = None) -> Dict[str, Any]:
    """
    Ask *provider* which chat models can be used.  Pass *api_key* (wizard) or a
    full *config* object (server's own configuration).  Never raises; returns
    {"models": [...], "error": str | None, "listable": bool}.
    """
    import types
    cfg = config or types.SimpleNamespace(
        llm_api_key=api_key, google_api_key=api_key, hf_token=api_key,
        azure_openai_endpoint=azure_endpoint, azure_openai_api_version="2024-08-01-preview",
    )

    def _clean(msg: str) -> str:
        if api_key:
            msg = msg.replace(api_key, "***")
        return msg[:300]

    try:
        inner = _build_client(provider, cfg, base_url=base_url)
    except Exception as exc:
        return {"models": [], "error": _clean(str(exc)), "listable": False}
    try:
        models = chat_models(sorted(set(inner.list_models())))
    except Exception as exc:
        return {"models": [], "error": _clean(f"{type(exc).__name__}: {exc}"), "listable": False}
    # the base LLMClient returns [] when a provider has no listing API (Azure, HF)
    return {"models": models, "error": None, "listable": bool(models)}
