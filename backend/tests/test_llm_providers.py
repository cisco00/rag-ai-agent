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


def test_gemini3_history_carries_thought_signatures():
    import llm_client as lc
    lc._thought_signatures.clear()
    lc._thought_signatures["call_1"] = "REAL"
    msgs = [{"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "f", "arguments": "{}"}},
                {"id": "call_2", "type": "function", "function": {"name": "g", "arguments": "{}"}}]}]
    out = lc.GeminiOpenAICompatClient._with_signatures(msgs)
    sigs = [tc["extra_content"]["google"]["thought_signature"] for tc in out[1]["tool_calls"]]
    assert sigs == ["REAL", "skip_thought_signature_validator"]
    assert "extra_content" not in msgs[1]["tool_calls"][0]        # input not mutated


def test_gemini3_routed_through_compat_endpoint(monkeypatch):
    import llm_client as lc
    assert lc._is_gemini3("models/gemini-3.8-flash")
    assert not lc._is_gemini3("gemini-2.5-flash")
    seen = {}
    monkeypatch.setattr(lc.OpenAIClientWrapper, "chat_completion",
                        lambda self, model, messages, *a, **k: seen.update(model=model) or "ok")
    c = lc.GeminiOpenAICompatClient.__new__(lc.GeminiOpenAICompatClient)
    assert c.chat_completion("models/gemini-3.8-flash", [{"role": "user", "content": "x"}]) == "ok"
    assert seen["model"] == "gemini-3.8-flash"


def test_nl_to_sql_endpoints_use_agent_config():
    """Regression: notebooks/connectors read model_provider from AppConfig (AttributeError)."""
    import pathlib
    import config
    agent = config.get_agent_config()
    assert hasattr(agent, "model_provider") and hasattr(agent, "model_name")
    assert not hasattr(config.get_config(), "model_provider")
    root = pathlib.Path(__file__).resolve().parent.parent
    for rel in ("routers/notebooks.py", "routers/connectors.py"):
        src = (root / rel).read_text()
        assert "get_agent_config()" in src and "get_config()" not in src, rel


def test_simple_completion_uses_platform_provider(monkeypatch):
    import types
    import llm_client as lc
    import config
    seen = {}

    class Fake:
        def chat_completion(self, model, messages, max_tokens=0, **k):
            seen.update(model=model, max_tokens=max_tokens)
            msg = types.SimpleNamespace(content="  hello ")
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

    monkeypatch.setattr(lc, "get_llm_client", lambda prov, cfg: Fake())
    monkeypatch.setattr(config, "get_agent_config",
                        lambda: types.SimpleNamespace(model_provider="google", model_name="m-1"))
    assert lc.simple_completion([{"role": "user", "content": "x"}], max_tokens=50) == "hello"
    assert seen == {"model": "m-1", "max_tokens": 50}


def test_analytics_routers_do_not_require_openai_key():
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    for rel in ("routers/cross_analysis.py", "routers/analytics_interpret.py"):
        src = (root / rel).read_text()
        assert "OPENAI_API_KEY" not in src and "simple_completion" in src, rel
