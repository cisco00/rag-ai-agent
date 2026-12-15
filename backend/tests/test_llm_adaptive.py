"""Tests for model discovery, replacement picking and the adaptive wrapper."""
import types
import pytest

import llm_models
from llm_models import (
    AdaptiveLLMClient, pick_replacement, is_model_not_found, chat_models, clear_caches,
)
from llm_client import (
    LLMClient, get_llm_client, OPENAI_COMPATIBLE_PROVIDERS, CUSTOM_PROVIDER,
    is_known_provider,
)


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    clear_caches()
    for k in ("LLM_API_KEY", "LLM_BASE_URL", "OLLAMA_API_KEY", "XAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    yield
    clear_caches()


class NotFound(Exception):
    status_code = 404


class FakeClient(LLMClient):
    def __init__(self, available, retired=()):
        self.available, self.retired, self.calls, self.listed = available, set(retired), [], 0

    def chat_completion(self, model, *a, **k):
        self.calls.append(model)
        if model in self.retired or model not in self.available:
            raise NotFound(f"models/{model} is not found")
        return f"ok:{model}"

    def list_models(self):
        self.listed += 1
        return list(self.available)


GEMINI = ["gemini-2.5-flash", "gemini-3.8-flash", "gemini-3.6-flash",
          "gemini-3.5-flash-lite", "text-embedding-004", "gemini-3.8-flash-preview-tts",
          "gemini-3.9-pro-preview"]


# ── error detection ──────────────────────────────────────────────────────────

def test_detects_not_found_by_status():
    assert is_model_not_found(NotFound("x"))


@pytest.mark.parametrize("msg", [
    "The model `gpt-9` does not exist", "model gemini-1.5-pro is not found",
    "The model has been decommissioned",
])
def test_detects_not_found_by_message(msg):
    assert is_model_not_found(Exception(msg))


@pytest.mark.parametrize("msg", ["rate limit exceeded", "invalid api key", "context too long"])
def test_other_errors_are_not_model_errors(msg):
    assert not is_model_not_found(Exception(msg))


# ── replacement picking ──────────────────────────────────────────────────────

def test_filters_non_chat_models():
    assert chat_models(GEMINI) == [m for m in GEMINI if "embedding" not in m and "tts" not in m]


def test_keeps_tier_and_prefers_stable_newest():
    # requested a "pro": the only pro is a preview — still beats a flash
    assert pick_replacement("gemini-1.5-pro", GEMINI) == "gemini-3.9-pro-preview"
    # requested a "flash": newest stable flash, not the preview/tts/lite
    assert pick_replacement("gemini-1.5-flash", GEMINI) == "gemini-3.8-flash"


def test_same_vendor_family_preferred():
    avail = ["gpt-4o", "gpt-4o-mini", "gemini-3.8-flash"]
    assert pick_replacement("gpt-4-turbo", avail).startswith("gpt-")


def test_nothing_to_pick_returns_none():
    assert pick_replacement("x", []) is None
    assert pick_replacement("x", ["text-embedding-3"]) is None


# ── adaptive wrapper ─────────────────────────────────────────────────────────

def test_working_model_is_untouched():
    inner = FakeClient(GEMINI)
    c = AdaptiveLLMClient(inner, "google")
    assert c.chat_completion("gemini-3.8-flash", []) == "ok:gemini-3.8-flash"
    assert inner.calls == ["gemini-3.8-flash"] and inner.listed == 0


def test_retired_model_is_replaced_and_remembered():
    inner = FakeClient(GEMINI)
    c = AdaptiveLLMClient(inner, "google")
    assert c.chat_completion("gemini-1.5-flash", []) == "ok:gemini-3.8-flash"
    # second request (even via a brand-new wrapper) goes straight to the replacement
    c2 = AdaptiveLLMClient(FakeClient(GEMINI), "google")
    c2.chat_completion("gemini-1.5-flash", [])
    assert c2.inner.calls == ["gemini-3.8-flash"]
    assert inner.listed == 1


def test_non_model_errors_propagate_untouched():
    class Boom(FakeClient):
        def chat_completion(self, *a, **k):
            raise RuntimeError("rate limit")
    with pytest.raises(RuntimeError, match="rate limit"):
        AdaptiveLLMClient(Boom(GEMINI), "google").chat_completion("m", [])


def test_clear_error_when_no_replacement_exists():
    c = AdaptiveLLMClient(FakeClient([]), "hf")
    with pytest.raises(RuntimeError, match="LLM_MODEL_NAME"):
        c.chat_completion("gone", [])


def test_listing_failure_does_not_mask_the_error():
    class NoList(FakeClient):
        def list_models(self):
            raise ConnectionError("offline")
    with pytest.raises(RuntimeError, match="LLM_MODEL_NAME"):
        AdaptiveLLMClient(NoList(GEMINI), "google").chat_completion("gemini-1.5-pro", [])


# ── providers ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,host", [
    ("xai", "api.x.ai"), ("openrouter", "openrouter.ai"), ("together", "api.together.xyz"),
    ("fireworks", "api.fireworks.ai"), ("cerebras", "api.cerebras.ai"),
])
def test_more_hosted_providers(monkeypatch, name, host):
    monkeypatch.setenv("LLM_API_KEY", "k")
    inner = get_llm_client(name, types.SimpleNamespace(llm_api_key="k")).inner
    assert host in str(inner.client.base_url) and inner.provider_name == name


def test_ollama_needs_no_key():
    inner = get_llm_client("ollama", types.SimpleNamespace(llm_api_key=None)).inner
    assert "11434" in str(inner.client.base_url)


def test_custom_endpoint(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://my-gateway.example.com/v1")
    inner = get_llm_client(CUSTOM_PROVIDER, types.SimpleNamespace(llm_api_key="k")).inner
    assert "my-gateway.example.com" in str(inner.client.base_url)


def test_custom_endpoint_requires_base_url():
    with pytest.raises(ValueError, match="LLM_BASE_URL"):
        get_llm_client(CUSTOM_PROVIDER, types.SimpleNamespace(llm_api_key="k"))


def test_known_provider_helper():
    assert is_known_provider("google") and is_known_provider("openrouter")
    assert is_known_provider(CUSTOM_PROVIDER) and not is_known_provider("nope")


# ── discovery helper + endpoint ──────────────────────────────────────────────

def test_discover_models_lists_chat_models(monkeypatch):
    monkeypatch.setattr(llm_models, "_build_client", lambda p, c, base_url=None: FakeClient(GEMINI))
    out = llm_models.discover_models("google", api_key="k")
    assert out["error"] is None and out["listable"]
    assert "gemini-3.8-flash" in out["models"] and "text-embedding-004" not in out["models"]


def test_discover_models_never_raises_and_masks_key(monkeypatch):
    class Bad(FakeClient):
        def list_models(self):
            raise PermissionError("401 invalid key sk-SECRET123")
    monkeypatch.setattr(llm_models, "_build_client", lambda p, c, base_url=None: Bad([]))
    out = llm_models.discover_models("openai", api_key="sk-SECRET123")
    assert out["models"] == [] and "sk-SECRET123" not in out["error"] and "***" in out["error"]


def test_discover_models_reports_config_errors(monkeypatch):
    out = llm_models.discover_models("openai_compatible", api_key="k")     # no base url
    assert out["models"] == [] and "LLM_BASE_URL" in out["error"]


def test_discover_passes_base_url(monkeypatch):
    seen = {}
    def fake_build(p, c, base_url=None):
        seen["base_url"] = base_url
        return FakeClient(["m1"])
    monkeypatch.setattr(llm_models, "_build_client", fake_build)
    llm_models.discover_models("openai_compatible", api_key="k", base_url="https://x/v1")
    assert seen["base_url"] == "https://x/v1"


async def _call_endpoint(user):
    from routers.llm import list_server_models
    return await list_server_models(user=user)


def test_llm_models_endpoint_requires_admin():
    import asyncio
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        asyncio.run(_call_endpoint({"role": "member", "is_superuser": 0}))
    assert e.value.status_code == 403


def test_llm_models_endpoint_flags_retired_model(monkeypatch):
    import asyncio
    import config as cfgmod
    monkeypatch.setattr(cfgmod.config.agent, "model_provider", "google")
    monkeypatch.setattr(cfgmod.config.agent, "model_name", "gemini-1.5-pro")
    monkeypatch.setattr(llm_models, "_build_client", lambda p, c, base_url=None: FakeClient(GEMINI))
    out = asyncio.run(_call_endpoint({"role": "owner", "is_superuser": 0}))
    assert out["current_model_available"] is False
    assert out["suggested_model"] and out["suggested_model"] in out["models"]


# ── rate-limit fallback ──────────────────────────────────────────────────────

class Limited(Exception):
    status_code = 429


class LimitedClient(LLMClient):
    def __init__(self, limited):
        self.limited, self.calls = set(limited), []

    def chat_completion(self, model, *a, **k):
        self.calls.append(model)
        if model in self.limited:
            raise Limited("429 RESOURCE_EXHAUSTED quota exceeded")
        return f"ok:{model}"

    def list_models(self):
        return []


def test_rate_limit_detection():
    assert llm_models.is_rate_limited(Limited("x"))
    assert llm_models.is_rate_limited(Exception("Rate limit exceeded (429): quota"))
    assert not llm_models.is_rate_limited(Exception("invalid api key"))


def test_falls_back_to_backup_model_on_429(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "backup-a,backup-b")
    inner = LimitedClient({"main", "backup-a"})
    c = AdaptiveLLMClient(inner, "google")
    assert c.chat_completion("main", []) == "ok:backup-b"
    assert inner.calls == ["main", "backup-a", "backup-b"]


def test_limited_model_skipped_during_cooldown(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "backup-a")
    inner = LimitedClient({"main"})
    c = AdaptiveLLMClient(inner, "google")
    c.chat_completion("main", [])
    inner.calls.clear()
    assert c.chat_completion("main", []) == "ok:backup-a"
    assert inner.calls == ["backup-a"]          # main not retried


def test_non_rate_limit_error_is_not_swallowed(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "backup-a")

    class Boom(LimitedClient):
        def chat_completion(self, model, *a, **k):
            raise ValueError("invalid api key")
    with pytest.raises(ValueError):
        AdaptiveLLMClient(Boom(set()), "google").chat_completion("main", [])


def test_raises_when_everything_limited(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "backup-a")
    inner = LimitedClient({"main", "backup-a"})
    with pytest.raises(Limited):
        AdaptiveLLMClient(inner, "google").chat_completion("main", [])


def test_cross_provider_fallback(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "")
    monkeypatch.setenv("LLM_FALLBACK_PROVIDER", "groq")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "llama-x")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    other = LimitedClient(set())
    monkeypatch.setattr(llm_models, "_build_client", lambda prov, cfg, **kw: other)
    cfg = types.SimpleNamespace(llm_api_key="k")
    c = AdaptiveLLMClient(LimitedClient({"main"}), "google", cfg)
    assert c.chat_completion("main", []) == "ok:llama-x"


def test_auto_fallback_uses_groq_when_its_key_is_set(monkeypatch):
    for k in ("LLM_FALLBACK_PROVIDER", "LLM_FALLBACK_MODEL", "DEEPSEEK_API_KEY",
              "DASHSCOPE_API_KEY", "QWEN_API_KEY", "MISTRAL_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")
    built = {}
    other = LimitedClient(set())

    def build(prov, cfg, **kw):
        built["prov"], built["key"] = prov, cfg.llm_api_key
        return other
    monkeypatch.setattr(llm_models, "_build_client", build)
    cfg = types.SimpleNamespace(llm_api_key="gemini-universal-key")
    c = AdaptiveLLMClient(LimitedClient({"main"}), "google", cfg)
    assert c.chat_completion("main", []) == "ok:llama-3.3-70b-versatile"
    assert built == {"prov": "groq", "key": "gsk-test"}      # never the Gemini key


def test_no_auto_fallback_without_keys(monkeypatch):
    for k in ("LLM_FALLBACK_PROVIDER", "LLM_FALLBACK_MODEL", "GROQ_API_KEY", "DEEPSEEK_API_KEY",
              "DASHSCOPE_API_KEY", "QWEN_API_KEY", "MISTRAL_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "")
    with pytest.raises(Limited):
        AdaptiveLLMClient(LimitedClient({"main"}), "google").chat_completion("main", [])


def test_overloaded_errors_are_recognised_as_transient():
    from llm_models import is_overloaded, is_transient
    class E(Exception):
        def __init__(self, m, code=None):
            super().__init__(m); self.status_code = code
    assert is_overloaded(E("The model is overloaded. Please try again later.", 503))
    assert is_overloaded(E("503 UNAVAILABLE"))
    assert is_transient(E("429 quota"))
    assert not is_transient(E("invalid api key", 401))
    assert not is_transient(E("bad request: temperature out of range", 400))
