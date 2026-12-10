"""Tests for the OpenAI-compatible providers: deepseek, qwen, mistral."""
import types
import pytest

import llm_client
from llm_models import AdaptiveLLMClient
from llm_client import (
    get_llm_client, OpenAIClientWrapper, OPENAI_COMPATIBLE_PROVIDERS,
    compatible_provider_key,
)

PROVIDER_ENVS = [
    "LLM_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "QWEN_API_KEY",
    "MISTRAL_API_KEY", "GROQ_API_KEY", "DEEPSEEK_BASE_URL", "QWEN_BASE_URL",
    "MISTRAL_BASE_URL", "GROQ_BASE_URL",
]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in PROVIDER_ENVS:
        monkeypatch.delenv(k, raising=False)


def build(provider, config):
    """get_llm_client wraps the real client; tests inspect the inner one."""
    c = get_llm_client(provider, config)
    assert isinstance(c, AdaptiveLLMClient)
    return c.inner


def cfg(**kw):
    return types.SimpleNamespace(llm_api_key=kw.get("llm_api_key"))


@pytest.mark.parametrize("provider,env,host", [
    ("deepseek", "DEEPSEEK_API_KEY", "api.deepseek.com"),
    ("qwen", "DASHSCOPE_API_KEY", "dashscope-intl.aliyuncs.com"),
    ("qwen", "QWEN_API_KEY", "dashscope-intl.aliyuncs.com"),
    ("mistral", "MISTRAL_API_KEY", "api.mistral.ai"),
    ("groq", "GROQ_API_KEY", "api.groq.com"),
])
def test_builds_openai_compatible_client_from_provider_env(monkeypatch, provider, env, host):
    monkeypatch.setenv(env, "test-key")
    client = build(provider, cfg())
    assert isinstance(client, OpenAIClientWrapper)
    assert client.provider_name == provider
    assert host in str(client.client.base_url)
    assert client.client.api_key == "test-key"


@pytest.mark.parametrize("provider", ["deepseek", "qwen", "mistral", "groq"])
def test_universal_llm_api_key_is_accepted(monkeypatch, provider):
    client = build(provider, cfg(llm_api_key="universal"))
    assert client.client.api_key == "universal"


@pytest.mark.parametrize("provider", ["deepseek", "qwen", "mistral", "groq"])
def test_missing_key_raises_clear_error(provider):
    with pytest.raises(ValueError, match=provider):
        build(provider, cfg())


def test_base_url_override(monkeypatch):
    monkeypatch.setenv("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "k")
    client = build("qwen", cfg())
    assert "//dashscope.aliyuncs.com" in str(client.client.base_url)


def test_plain_openai_still_uses_default_endpoint(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    client = build("openai", cfg())
    assert client.provider_name == "openai"
    assert "api.openai.com" in str(client.client.base_url)


def test_unknown_provider_lists_new_ones():
    with pytest.raises(ValueError) as e:
        build("nope", cfg())
    for name in ("deepseek", "qwen", "mistral", "groq"):
        assert name in str(e.value)


def test_compatible_provider_key_lookup(monkeypatch):
    assert compatible_provider_key("qwen") == ""
    monkeypatch.setenv("QWEN_API_KEY", "q")
    assert compatible_provider_key("qwen") == "q"
    monkeypatch.setenv("DASHSCOPE_API_KEY", "d")      # preferred name wins
    assert compatible_provider_key("qwen") == "d"


def test_registry_has_https_base_urls():
    assert {"deepseek", "qwen", "mistral", "groq"} <= set(OPENAI_COMPATIBLE_PROVIDERS)
    for name, spec in OPENAI_COMPATIBLE_PROVIDERS.items():
        # only a local server may use plain http
        assert spec["base_url"].startswith("https://") or name == "ollama"


def test_completion_is_attributed_to_the_provider(monkeypatch):
    """A request goes through the SDK and usage is tracked under the real provider."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    client = build("deepseek", cfg())

    msg = types.SimpleNamespace(role="assistant", content="hi", tool_calls=None)
    resp = types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=msg)],
        usage=types.SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    )
    seen = {}
    monkeypatch.setattr(client.client.chat.completions, "create",
                        lambda **kw: seen.update(kw) or resp)
    tracked = {}
    monkeypatch.setattr(llm_client, "_track", lambda *a: tracked.update(args=a))

    out = client.chat_completion("deepseek-chat", [{"role": "user", "content": "yo"}],
                                 observability_tags=["org:7"])
    assert out.choices[0].message.content == "hi"
    assert seen["model"] == "deepseek-chat"
    assert tracked["args"][2] == "deepseek"        # provider recorded, not "openai"


# ── config validation ────────────────────────────────────────────────────────

def _agent_cfg(monkeypatch, provider, **env):
    import config as c
    monkeypatch.setenv("LLM_PROVIDER", provider)
    monkeypatch.delenv("SKIP_KEY_VALIDATION", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return c.AgentConfig()


@pytest.mark.parametrize("provider,env", [
    ("deepseek", "DEEPSEEK_API_KEY"), ("qwen", "DASHSCOPE_API_KEY"), ("mistral", "MISTRAL_API_KEY"),
    ("groq", "GROQ_API_KEY"),
])
def test_config_requires_a_key_for_new_providers(monkeypatch, provider, env):
    import config as c
    with pytest.raises(c.MissingConfigurationError):
        _agent_cfg(monkeypatch, provider).validate()
    _agent_cfg(monkeypatch, provider, **{env: "k"}).validate()          # provider-specific key ok
    monkeypatch.delenv(env)
    _agent_cfg(monkeypatch, provider, LLM_API_KEY="k").validate()       # universal key ok
