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


def is_rate_limited(exc: BaseException) -> bool:
    """True for 429 / quota-exhausted style errors (also when wrapped by ModelAPIError)."""
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    resp = getattr(exc, "response", None)
    if code is None and resp is not None:
        code = getattr(resp, "status_code", None)
    if code == 429:
        return True
    msg = f"{type(exc).__name__} {exc}".lower()
    return any(t in msg for t in ("429", "resource_exhausted", "resourceexhausted", "quota",
                                  "rate limit", "rate_limit", "too many requests"))


def is_overloaded(exc: BaseException) -> bool:
    """True for 500/502/503/504 'overloaded / unavailable / high demand' style errors."""
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    resp = getattr(exc, "response", None)
    if code is None and resp is not None:
        code = getattr(resp, "status_code", None)
    if code in (500, 502, 503, 504, 529):
        return True
    msg = f"{type(exc).__name__} {exc}".lower()
    return any(t in msg for t in ("503", "502", "504", "overloaded", "unavailable",
                                  "high demand", "internal server error", "bad gateway",
                                  "gateway timeout", "try again later", "timed out", "timeout"))


def is_transient(exc: BaseException) -> bool:
    """Errors where another model/provider is likely to succeed right now."""
    return is_rate_limited(exc) or is_overloaded(exc)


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


# (provider, model) -> monotonic time until which it is skipped after a 429
_cooldowns: Dict[Tuple[str, str], float] = {}
_COOLDOWN_S = 60

DEFAULT_FALLBACK_MODELS: Dict[str, List[str]] = {
    "google": ["gemini-3.5-flash-lite", "gemini-3.6-flash"],
}


def clear_caches() -> None:
    with _cache_lock:
        _listing_cache.clear()
        _remaps.clear()
        _cooldowns.clear()


def _cooling(provider: str, model: str) -> bool:
    with _cache_lock:
        until = _cooldowns.get((provider, model), 0.0)
    return time.monotonic() < until


def _start_cooldown(provider: str, model: str) -> None:
    with _cache_lock:
        _cooldowns[(provider, model)] = time.monotonic() + _COOLDOWN_S


def fallback_models_for(provider: str) -> List[str]:
    """Backup models on the *same* provider: LLM_FALLBACK_MODELS (comma list) or built-in defaults."""
    import os
    raw = os.getenv("LLM_FALLBACK_MODELS")
    if raw is not None:
        return [m.strip() for m in raw.split(",") if m.strip()]
    return list(DEFAULT_FALLBACK_MODELS.get(provider, []))


# Tried automatically (in order) when their own API key env var is set and
# no explicit LLM_FALLBACK_PROVIDER is configured.  Retired names self-heal
# through the not-found remap.
AUTO_FALLBACKS: List[Tuple[str, str]] = [
    ("groq", "llama-3.3-70b-versatile"),
    ("deepseek", "deepseek-chat"),
    ("qwen", "qwen-plus"),
    ("mistral", "mistral-small-latest"),
]


def _cross_provider_fallbacks(current: str) -> List[Tuple[str, str, Optional[str]]]:
    """[(provider, model, api_key)] — explicit LLM_FALLBACK_* first, then providers whose key is set."""
    import os
    from llm_client import OPENAI_COMPATIBLE_PROVIDERS, compatible_provider_key
    out: List[Tuple[str, str, Optional[str]]] = []
    prov = (os.getenv("LLM_FALLBACK_PROVIDER") or "").strip()
    model = (os.getenv("LLM_FALLBACK_MODEL") or "").strip()
    if prov and model:
        key = os.getenv("LLM_FALLBACK_API_KEY") or (
            compatible_provider_key(prov) if prov in OPENAI_COMPATIBLE_PROVIDERS else None)
        out.append((prov, model, key or None))
    for p, m in AUTO_FALLBACKS:
        if p != current and p != prov and p in OPENAI_COMPATIBLE_PROVIDERS:
            key = compatible_provider_key(p)
            if key:
                out.append((p, m, key))
    return out


class AdaptiveLLMClient(LLMClient):
    """
    Wraps a real client and adapts to what the provider currently offers:
      * a retired/renamed model is replaced with the closest current one
      * a rate-limited / out-of-quota model falls back to backup models
        (same provider: LLM_FALLBACK_MODELS; other providers: LLM_FALLBACK_PROVIDER/MODEL/
        API_KEY, else automatically any of groq/deepseek/qwen/mistral whose key is set)
    """

    def __init__(self, inner: LLMClient, provider: str, config: Any = None):
        self.inner = inner
        self.provider = provider
        self.config = config

    def list_models(self) -> List[str]:
        return self.inner.list_models()

    def _call_with_remap(self, client: LLMClient, provider: str, model: str,
                         *args: Any, **kwargs: Any):
        requested = model
        with _cache_lock:
            hit = _remaps.get((provider, model))
        if hit and time.monotonic() - hit[0] < _LISTING_TTL_S:
            model = hit[1]
        try:
            return client.chat_completion(model, *args, **kwargs)
        except Exception as exc:
            if not is_model_not_found(exc):
                raise
            replacement = pick_replacement(
                model, list_available_models(client, provider))
            if not replacement:
                raise RuntimeError(
                    f"Model '{model}' is not available for provider '{provider}' and no "
                    f"replacement could be found. Set LLM_MODEL_NAME to a model your key can use."
                ) from exc
            logger.warning(
                "Model '%s' unavailable on %s — using '%s' instead. "
                "Set LLM_MODEL_NAME=%s to make this permanent.",
                model, provider, replacement, replacement)
            with _cache_lock:
                _remaps[(provider, requested)] = (time.monotonic(), replacement)
            return client.chat_completion(replacement, *args, **kwargs)

    def _fallback_attempts(self, primary: str):
        """Yield (label, provider, model, client) backups, in order."""
        for m in fallback_models_for(self.provider):
            if m != primary and not _cooling(self.provider, m):
                yield (f"{self.provider}/{m}", self.provider, m, self.inner)
        for prov, model, key in _cross_provider_fallbacks(self.provider):
            if _cooling(prov, model):
                continue
            client = None
            try:
                import copy
                cfg = copy.copy(self.config)
                if key:
                    cfg.llm_api_key = key
                client = _build_client(prov, cfg)
            except Exception as exc:
                logger.warning("Fallback provider %s unusable: %s", prov, exc)
            if client is not None:
                yield (f"{prov}/{model}", prov, model, client)

    def chat_completion(self, model: str, *args: Any, **kwargs: Any):
        # last line of defence: tool results are data, never send them unmasked
        from data_masking import mask_messages
        if "messages" in kwargs:
            kwargs["messages"] = mask_messages(kwargs["messages"])
        elif args:
            args = (mask_messages(args[0]),) + tuple(args[1:])
        last_exc: Optional[BaseException] = None
        if not _cooling(self.provider, model):
            try:
                return self._call_with_remap(self.inner, self.provider, model, *args, **kwargs)
            except Exception as exc:
                if not is_transient(exc):
                    raise
                _start_cooldown(self.provider, model)
                last_exc = exc
                logger.warning("%s/%s is rate limited or overloaded — trying backup models", self.provider, model)

        for label, prov, m, client in self._fallback_attempts(model):
            try:
                result = self._call_with_remap(client, prov, m, *args, **kwargs)
                logger.warning("Served by backup model %s (primary %s/%s limited)",
                               label, self.provider, model)
                return result
            except Exception as exc:
                if not is_transient(exc) and not is_model_not_found(exc):
                    raise
                if is_transient(exc):
                    _start_cooldown(prov, m)
                last_exc = exc
                logger.warning("Backup %s also unavailable: %s", label, str(exc)[:200])
        if last_exc is not None:
            raise last_exc
        # primary is cooling down and no backup is usable: try it anyway
        return self._call_with_remap(self.inner, self.provider, model, *args, **kwargs)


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
