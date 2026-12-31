"""
LLM Client — Multi-Provider Abstraction Layer

Supports:
  - OpenAI          (provider="openai")
  - Azure OpenAI    (provider="azure_openai")
  - Anthropic Claude(provider="anthropic")
  - Google Gemini   (provider="google")
  - HuggingFace     (provider="huggingface")
  - DeepSeek / Qwen / Mistral / Groq (OpenAI-compatible)

All providers expose the same LLMClient interface so the rest of the
application is completely provider-agnostic.
"""

from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
import time
import json
import logging
import os
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Optional dependency imports
# ---------------------------------------------------------------------------

try:
    import google.generativeai as genai
    from google.ai.generativelanguage_v1beta.types import content
    from utils import clean_llm_json_content, clean_proto_data
    HAS_GOOGLE = True
except ImportError:
    HAS_GOOGLE = False

try:
    from huggingface_hub import InferenceClient
    HAS_HF = True
except ImportError:
    HAS_HF = False

try:
    from openai import OpenAI, AzureOpenAI
    HAS_OPENAI = True
except ImportError:
    HAS_OPENAI = False

try:
    import anthropic
    HAS_ANTHROPIC = True
except ImportError:
    HAS_ANTHROPIC = False

try:
    from langfuse import Langfuse
    HAS_LANGFUSE = True
except ImportError:
    HAS_LANGFUSE = False

# ---------------------------------------------------------------------------
# Native usage tracker (always available — no external service required)
# ---------------------------------------------------------------------------

try:
    from usage_tracker import record_usage as _record_usage
    HAS_USAGE_TRACKER = True
except ImportError:
    HAS_USAGE_TRACKER = False


def _extract_org_id(tags: Optional[List[str]]) -> Optional[int]:
    """Pull org_id from observability_tags like ['org:42', ...]."""
    if not tags:
        return None
    for tag in tags:
        if tag.startswith("org:"):
            try:
                return int(tag.split(":", 1)[1])
            except (ValueError, IndexError):
                pass
    return None


def _track(
    org_id: Optional[int],
    model: str,
    provider: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> None:
    """Record usage to native tracker if available and org_id is known."""
    if HAS_USAGE_TRACKER and org_id:
        try:
            _record_usage(
                org_id=org_id,
                model=model,
                provider=provider,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
        except Exception:
            pass  # Never let tracking break inference


# ---------------------------------------------------------------------------
# Langfuse (observability)
# ---------------------------------------------------------------------------

langfuse = None
if HAS_LANGFUSE:
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")
    host = os.getenv("LANGFUSE_HOST", "http://localhost:3000")
    if public_key and secret_key:
        langfuse = Langfuse(public_key=public_key, secret_key=secret_key, host=host)

from logging_config import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Standardized response types (shared across all providers)
# ---------------------------------------------------------------------------

@dataclass
class ToolCallFunction:
    name: str
    arguments: str  # JSON string


@dataclass
class ToolCall:
    id: str
    function: ToolCallFunction
    type: str = "function"


@dataclass
class Message:
    role: str
    content: str
    tool_calls: Optional[List[ToolCall]] = None


@dataclass
class CompletionChoice:
    message: Message


@dataclass
class CompletionResponse:
    choices: List[CompletionChoice]
    #: Token usage (object with prompt_tokens / completion_tokens / total_tokens)
    #: when the provider reports it — used for cost budgets.
    usage: Optional[Any] = None

    def __post_init__(self):
        # every completed model call proves the provider is reachable right now
        global LAST_LLM_OK
        LAST_LLM_OK = time.time()


#: epoch seconds of the last successful model response (read by /system/connectivity)
LAST_LLM_OK: float = 0.0


def _usage(prompt: int = 0, completion: int = 0) -> Any:
    from types import SimpleNamespace
    prompt, completion = int(prompt or 0), int(completion or 0)
    return SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion,
                           total_tokens=prompt + completion)


# ---------------------------------------------------------------------------
# Abstract base
# ---------------------------------------------------------------------------

class LLMClient(ABC):
    @abstractmethod
    def chat_completion(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: str = "auto",
        max_tokens: int = 1024,
        observability_tags: Optional[List[str]] = None,
    ) -> CompletionResponse:
        pass

    def list_models(self) -> List[str]:
        """IDs of the chat models this account can use ([] if the provider can't list them)."""
        return []


# ---------------------------------------------------------------------------
# OpenAI client
# ---------------------------------------------------------------------------

class OpenAIClientWrapper(LLMClient):
    """Supports any OpenAI-compatible endpoint (OpenAI, local vLLM, etc.)."""

    def __init__(self, api_key: str, base_url: Optional[str] = None,
                 provider_name: str = "openai"):
        if not HAS_OPENAI:
            raise ImportError("openai package not installed. Run: pip install openai")
        self.provider_name = provider_name
        self.client = OpenAI(api_key=api_key, base_url=base_url)

    def chat_completion(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: str = "auto",
        max_tokens: int = 1024,
        observability_tags: Optional[List[str]] = None,
    ) -> CompletionResponse:
        generation = None
        if langfuse:
            generation = langfuse.start_observation(
                name=f"{self.provider_name}-completion-{model}",
                as_type="generation",
                model=model,
                input=messages,
                metadata={"provider": self.provider_name},
                tags=observability_tags,
            )

        kwargs: Dict[str, Any] = dict(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
        )
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = tool_choice

        response = self.client.chat.completions.create(**kwargs)

        tool_calls = self._parse_tool_calls(response.choices[0].message.tool_calls or [])

        if generation:
            generation.update(output={
                "role": response.choices[0].message.role,
                "content": response.choices[0].message.content,
                "tool_calls": [{"id": tc.id, "function": {"name": tc.function.name, "arguments": tc.function.arguments}} for tc in tool_calls],
            })
            generation.end()

        # Native usage tracking
        if response.usage:
            _track(
                _extract_org_id(observability_tags), model, self.provider_name,
                response.usage.prompt_tokens, response.usage.completion_tokens,
            )

        return CompletionResponse(choices=[
            CompletionChoice(message=Message(
                role=response.choices[0].message.role,
                content=response.choices[0].message.content or "",
                tool_calls=tool_calls if tool_calls else None,
            ))
        ], usage=_usage(response.usage.prompt_tokens, response.usage.completion_tokens) if response.usage else None)

    def _parse_tool_calls(self, raw_calls) -> List[ToolCall]:
        result = []
        for tc in raw_calls:
            result.append(ToolCall(
                id=tc.id,
                function=ToolCallFunction(
                    name=tc.function.name,
                    arguments=tc.function.arguments,
                )
            ))
        return result

    def list_models(self) -> List[str]:
        return [m.id for m in self.client.models.list()]


# ---------------------------------------------------------------------------
# Azure OpenAI client
# ---------------------------------------------------------------------------

class AzureOpenAIClientWrapper(LLMClient):
    """
    Azure OpenAI — organizations bring their own Azure endpoint.
    The 'model' parameter maps to the Azure *deployment name*.
    """

    def __init__(self, api_key: str, endpoint: str, api_version: str):
        if not HAS_OPENAI:
            raise ImportError("openai package not installed. Run: pip install openai")
        self.client = AzureOpenAI(
            api_key=api_key,
            azure_endpoint=endpoint,
            api_version=api_version,
        )

    def chat_completion(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: str = "auto",
        max_tokens: int = 1024,
        observability_tags: Optional[List[str]] = None,
    ) -> CompletionResponse:
        generation = None
        if langfuse:
            generation = langfuse.start_observation(
                name=f"azure-openai-completion-{model}",
                as_type="generation",
                model=model,
                input=messages,
                metadata={"provider": "azure_openai"},
                tags=observability_tags,
            )

        kwargs: Dict[str, Any] = dict(
            model=model,  # Azure: deployment name
            messages=messages,
            max_tokens=max_tokens,
        )
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = tool_choice

        response = self.client.chat.completions.create(**kwargs)

        tool_calls = self._parse_tool_calls(response.choices[0].message.tool_calls or [])

        if generation:
            generation.update(output={
                "role": response.choices[0].message.role,
                "content": response.choices[0].message.content,
                "tool_calls": [{"id": tc.id, "function": {"name": tc.function.name, "arguments": tc.function.arguments}} for tc in tool_calls],
            })
            generation.end()

        # Native usage tracking
        if response.usage:
            _track(
                _extract_org_id(observability_tags), model, "azure_openai",
                response.usage.prompt_tokens, response.usage.completion_tokens,
            )

        return CompletionResponse(choices=[
            CompletionChoice(message=Message(
                role=response.choices[0].message.role,
                content=response.choices[0].message.content or "",
                tool_calls=tool_calls if tool_calls else None,
            ))
        ], usage=_usage(response.usage.prompt_tokens, response.usage.completion_tokens) if response.usage else None)

    def _parse_tool_calls(self, raw_calls) -> List[ToolCall]:
        result = []
        for tc in raw_calls:
            result.append(ToolCall(
                id=tc.id,
                function=ToolCallFunction(
                    name=tc.function.name,
                    arguments=tc.function.arguments,
                )
            ))
        return result


# ---------------------------------------------------------------------------
# Anthropic Claude client
# ---------------------------------------------------------------------------

class AnthropicClientWrapper(LLMClient):
    """
    Anthropic Claude — translates OpenAI message/tool format to Anthropic's API.
    Supports Claude 3.5 Sonnet, Claude 3 Opus, Haiku, etc.
    """

    def __init__(self, api_key: str):
        if not HAS_ANTHROPIC:
            raise ImportError("anthropic package not installed. Run: pip install anthropic")
        self.client = anthropic.Anthropic(api_key=api_key)

    def list_models(self) -> List[str]:
        return [m.id for m in self.client.models.list(limit=100)]

    def chat_completion(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: str = "auto",
        max_tokens: int = 1024,
        observability_tags: Optional[List[str]] = None,
    ) -> CompletionResponse:
        generation = None
        if langfuse:
            generation = langfuse.start_observation(
                name=f"anthropic-completion-{model}",
                as_type="generation",
                model=model,
                input=messages,
                metadata={"provider": "anthropic"},
                tags=observability_tags,
            )

        # Separate system message from conversation
        system_prompt = ""
        conversation: List[Dict] = []
        for msg in messages:
            if msg["role"] == "system":
                system_prompt = msg.get("content", "")
            elif msg["role"] == "tool":
                # OpenAI tool result → Anthropic tool_result block
                conversation.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": msg.get("tool_call_id", ""),
                        "content": msg.get("content", ""),
                    }]
                })
            elif msg["role"] == "assistant" and msg.get("tool_calls"):
                # Assistant message with tool calls
                content_blocks = []
                if msg.get("content"):
                    content_blocks.append({"type": "text", "text": msg["content"]})
                for tc in msg["tool_calls"]:
                    args = tc["function"]["arguments"]
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            args = {}
                    content_blocks.append({
                        "type": "tool_use",
                        "id": tc["id"],
                        "name": tc["function"]["name"],
                        "input": args,
                    })
                conversation.append({"role": "assistant", "content": content_blocks})
            else:
                conversation.append({"role": msg["role"], "content": msg.get("content", "")})

        # Convert OpenAI tool schema to Anthropic format
        anthropic_tools = None
        if tools:
            anthropic_tools = []
            for tool in tools:
                if tool["type"] != "function":
                    continue
                f = tool["function"]
                anthropic_tools.append({
                    "name": f["name"],
                    "description": f.get("description", ""),
                    "input_schema": f.get("parameters", {"type": "object", "properties": {}}),
                })

        kwargs: Dict[str, Any] = dict(
            model=model,
            max_tokens=max_tokens,
            messages=conversation,
        )
        if system_prompt:
            kwargs["system"] = system_prompt
        if anthropic_tools:
            kwargs["tools"] = anthropic_tools

        response = self.client.messages.create(**kwargs)

        # Parse response — Anthropic uses content blocks
        content_text = ""
        tool_calls: List[ToolCall] = []

        for block in response.content:
            if block.type == "text":
                content_text += block.text
            elif block.type == "tool_use":
                tool_calls.append(ToolCall(
                    id=block.id,
                    function=ToolCallFunction(
                        name=block.name,
                        arguments=json.dumps(block.input),
                    )
                ))

        if generation:
            generation.update(output={
                "role": "assistant",
                "content": content_text,
                "tool_calls": [{"id": tc.id, "function": {"name": tc.function.name, "arguments": tc.function.arguments}} for tc in tool_calls],
            })
            generation.end()

        # Native usage tracking — Anthropic uses input_tokens / output_tokens
        if hasattr(response, "usage") and response.usage:
            _track(
                _extract_org_id(observability_tags), model, "anthropic",
                getattr(response.usage, "input_tokens", 0),
                getattr(response.usage, "output_tokens", 0),
            )

        return CompletionResponse(choices=[
            CompletionChoice(message=Message(
                role="assistant",
                content=content_text,
                tool_calls=tool_calls if tool_calls else None,
            ))
        ], usage=_usage(getattr(response.usage, 'input_tokens', 0), getattr(response.usage, 'output_tokens', 0)) if getattr(response, 'usage', None) else None)


# ---------------------------------------------------------------------------
# Google Gemini client (existing — preserved as-is)
# ---------------------------------------------------------------------------

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
# Accepted by Gemini 3 in place of a real signature (documented escape hatch).
_SKIP_SIGNATURE = "skip_thought_signature_validator"
_thought_signatures: Dict[str, str] = {}      # tool_call id -> signature (bounded)


class GeminiOpenAICompatClient(OpenAIClientWrapper):
    """
    Gemini 3 models require every function call in the history to carry the
    `thought_signature` the model returned, otherwise the API answers
    "400 Function call is missing a thought_signature".  The legacy
    google-generativeai SDK cannot carry that field, so Gemini 3 goes through
    Google's OpenAI-compatible endpoint, where it travels as
    tool_calls[].extra_content.google.thought_signature.
    """

    def __init__(self, api_key: str):
        super().__init__(api_key=api_key, base_url=GEMINI_OPENAI_BASE_URL,
                         provider_name="google")

    @staticmethod
    def _with_signatures(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for m in messages:
            if m.get("role") == "assistant" and m.get("tool_calls"):
                m = dict(m)
                calls = []
                for tc in m["tool_calls"]:
                    tc = dict(tc)
                    sig = _thought_signatures.get(tc.get("id", ""), _SKIP_SIGNATURE)
                    tc["extra_content"] = {"google": {"thought_signature": sig}}
                    calls.append(tc)
                m["tool_calls"] = calls
            out.append(m)
        return out

    def chat_completion(self, model, messages, *args, **kwargs):
        model = model.split("/", 1)[-1]          # "models/gemini-3..." -> "gemini-3..."
        return super().chat_completion(model, self._with_signatures(messages), *args, **kwargs)

    def _parse_tool_calls(self, raw_calls) -> List[ToolCall]:
        for tc in raw_calls:
            extra = getattr(tc, "model_extra", None) or {}
            sig = ((extra.get("extra_content") or {}).get("google") or {}).get("thought_signature")
            if sig and tc.id:
                if len(_thought_signatures) > 2000:
                    _thought_signatures.clear()
                _thought_signatures[tc.id] = sig
        return super()._parse_tool_calls(raw_calls)


def _is_gemini3(model: str) -> bool:
    return model.split("/", 1)[-1].lower().startswith("gemini-3")


class GoogleGeminiClient(LLMClient):
    def __init__(self, api_key: str):
        if not HAS_GOOGLE:
            raise ImportError("google-generativeai not installed")
        genai.configure(api_key=api_key)
        self.model = None
        self._api_key = api_key
        self._compat: Optional[GeminiOpenAICompatClient] = None

    def list_models(self) -> List[str]:
        out = []
        for m in genai.list_models():
            if "generateContent" in (getattr(m, "supported_generation_methods", None) or []):
                out.append(m.name.split("/", 1)[-1])
        return out
        self.chat = None

    def _convert_messages(self, messages: List[Dict]) -> List[Dict]:
        """Convert OpenAI format messages to Gemini format."""
        gemini_history = []
        system_instruction = None

        for msg in messages:
            role = msg["role"]
            content = msg.get("content", "")

            if role == "system":
                system_instruction = content
                continue

            if role == "user":
                gemini_history.append({"role": "user", "parts": [content]})
            elif role == "assistant":
                parts = []
                if content:
                    parts.append(content)

                if "tool_calls" in msg and msg["tool_calls"]:
                    for tc in msg["tool_calls"]:
                        args_raw = tc["function"]["arguments"]
                        if isinstance(args_raw, str):
                            try:
                                args_dict = json.loads(args_raw)
                            except json.JSONDecodeError:
                                args_dict = {}
                        else:
                            args_dict = args_raw

                        fc = genai.protos.FunctionCall(
                            name=tc["function"]["name"],
                            args=clean_proto_data(args_dict)
                        )
                        parts.append(genai.protos.Part(function_call=fc))

                gemini_history.append({"role": "model", "parts": parts})

            elif role == "tool":
                response_part = genai.protos.Part(
                    function_response=genai.protos.FunctionResponse(
                        name=msg.get("name"),
                        response={"result": content}
                    )
                )
                gemini_history.append({"role": "user", "parts": [response_part]})

        return system_instruction, gemini_history

    def _convert_tools(self, tools: List[Dict]) -> Any:
        """Convert OpenAI tool schema to Gemini tool config."""
        if not tools:
            return None

        function_declarations = []
        for tool in tools:
            if tool["type"] != "function":
                continue

            f = tool["function"]
            decl = {
                "name": f["name"],
                "description": f.get("description", ""),
                "parameters": self._sanitize_schema(f.get("parameters", {}))
            }
            function_declarations.append(decl)

        return function_declarations

    def _sanitize_schema(self, schema: Dict[str, Any]) -> Dict[str, Any]:
        """Convert OpenAI JSON schema to Gemini-compatible schema (uppercase types)."""
        if not isinstance(schema, dict):
            return schema

        new_schema = schema.copy()
        if "type" in new_schema:
            val = new_schema["type"]
            if isinstance(val, str):
                new_schema["type"] = val.upper()

        if "properties" in new_schema:
            new_props = {}
            for k, v in new_schema["properties"].items():
                new_props[k] = self._sanitize_schema(v)
            new_schema["properties"] = new_props

        if "items" in new_schema:
            new_schema["items"] = self._sanitize_schema(new_schema["items"])

        return new_schema

    def chat_completion(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: str = "auto",
        max_tokens: int = 1024,
        observability_tags: Optional[List[str]] = None,
    ) -> CompletionResponse:
        if _is_gemini3(model) and HAS_OPENAI:
            if self._compat is None:
                self._compat = GeminiOpenAICompatClient(self._api_key)
            return self._compat.chat_completion(
                model, messages, tools, tool_choice, max_tokens, observability_tags)

        system_instruction, history = self._convert_messages(messages)

        gemini_tools = self._convert_tools(tools)

        model_instance = genai.GenerativeModel(
            model_name=model,
            tools=gemini_tools,
            system_instruction=system_instruction
        )

        if not history:
            raise ValueError("No messages to process")

        last_msg = history[-1]
        chat_history = history[:-1]
        chat = model_instance.start_chat(history=chat_history)

        generation = None
        if langfuse:
            generation = langfuse.start_observation(
                name=f"google-completion-{model}",
                as_type="generation",
                model=model,
                input=messages,
                metadata={"provider": "google"},
                tags=observability_tags,
            )

        import time
        from google.api_core import exceptions as google_exceptions

        retry_count = 0
        max_retries = 3
        backoff_factor = 2
        response = None

        while retry_count <= max_retries:
            try:
                response = chat.send_message(last_msg["parts"])
                break
            except google_exceptions.ResourceExhausted as e:
                retry_count += 1
                if retry_count > max_retries:
                    logger.error(f"Gemini API rate limit exceeded after {max_retries} retries: {e}")
                    from exceptions import ModelAPIError
                    raise ModelAPIError(f"Rate limit exceeded (429): {str(e)}")
                wait_time = backoff_factor ** retry_count
                logger.warning(f"Gemini API rate limit hit. Retrying in {wait_time}s... ({retry_count}/{max_retries})")
                time.sleep(wait_time)
            except Exception as e:
                err_str = str(e)
                logger.error(f"Gemini API error (type={type(e).__name__}): {err_str}", exc_info=True)
                from exceptions import ModelAPIError
                raise ModelAPIError(err_str)

        if response is None:
            raise RuntimeError("Failed to get a response from Gemini API after retries.")

        content_text = ""
        tool_calls: List[ToolCall] = []

        raw_parts = []
        try:
            raw_parts = list(response.parts)
        except Exception as e:
            logger.error(f"Error accessing response parts: {e}")

        for part in raw_parts:
            if part.text:
                content_text += part.text
            if part.function_call:
                try:
                    args_dict = dict(part.function_call.args)
                except Exception:
                    args_dict = {}

                tool_calls.append(ToolCall(
                    id="call_" + part.function_call.name,
                    function=ToolCallFunction(
                        name=part.function_call.name,
                        arguments=json.dumps(clean_proto_data(args_dict))
                    )
                ))

        if generation:
            output_data = {
                "role": "assistant",
                "content": content_text,
                "tool_calls": [
                    {"id": tc.id, "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in tool_calls
                ]
            }
            generation.update(output=output_data)
            generation.end()

        # Native usage tracking — Gemini uses usage_metadata
        try:
            usage_meta = getattr(response, "usage_metadata", None)
            if usage_meta:
                _track(
                    _extract_org_id(observability_tags), model, "google",
                    getattr(usage_meta, "prompt_token_count", 0),
                    getattr(usage_meta, "candidates_token_count", 0),
                )
        except Exception:
            pass

        return CompletionResponse(choices=[
            CompletionChoice(message=Message(
                role="assistant",
                content=content_text,
                tool_calls=tool_calls if tool_calls else None,
            ))
        ], usage=_usage(getattr(getattr(response, 'usage_metadata', None), 'prompt_token_count', 0), getattr(getattr(response, 'usage_metadata', None), 'candidates_token_count', 0)) if getattr(response, 'usage_metadata', None) else None)


# ---------------------------------------------------------------------------
# HuggingFace client (existing — preserved as-is)
# ---------------------------------------------------------------------------

class HuggingFaceClientWrapper(LLMClient):
    def __init__(self, token: str):
        if not HAS_HF:
            raise ImportError("huggingface_hub not installed")
        self.client = InferenceClient(token=token)

    def chat_completion(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: str = "auto",
        max_tokens: int = 1024,
        observability_tags: Optional[List[str]] = None,
    ) -> CompletionResponse:
        generation = None
        if langfuse:
            generation = langfuse.start_observation(
                name=f"hf-completion-{model}",
                as_type="generation",
                model=model,
                input=messages,
                metadata={"provider": "huggingface"},
                tags=observability_tags,
            )

        response = self.client.chat_completion(
            model=model,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            max_tokens=max_tokens
        )

        if generation:
            msg = response.choices[0].message
            generation.update(output={
                "role": msg.role,
                "content": msg.content,
                "tool_calls": [
                    {"id": tc.id, "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in (msg.tool_calls or [])
                ]
            })
            generation.end()

        tool_calls: List[ToolCall] = []
        if response.choices[0].message.tool_calls:
            for tc in response.choices[0].message.tool_calls:
                tool_calls.append(ToolCall(
                    id=tc.id,
                    function=ToolCallFunction(
                        name=tc.function.name,
                        arguments=json.dumps(tc.function.arguments) if isinstance(tc.function.arguments, dict) else tc.function.arguments
                    )
                ))

        return CompletionResponse(choices=[
            CompletionChoice(message=Message(
                role=response.choices[0].message.role,
                content=response.choices[0].message.content,
                tool_calls=tool_calls if tool_calls else None,
            ))
        ])


# ---------------------------------------------------------------------------
# Factory — get_llm_client()
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# OpenAI-compatible providers (served through OpenAIClientWrapper + base_url)
# ---------------------------------------------------------------------------
# name -> (default base URL, provider-specific key env vars, base-URL env var)
# The base URL can be overridden per deployment, e.g. QWEN_BASE_URL for the
# mainland-China DashScope region (https://dashscope.aliyuncs.com/compatible-mode/v1).
OPENAI_COMPATIBLE_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "key_envs": ("DEEPSEEK_API_KEY",),
        "base_url_env": "DEEPSEEK_BASE_URL",
    },
    "qwen": {
        "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "key_envs": ("DASHSCOPE_API_KEY", "QWEN_API_KEY"),
        "base_url_env": "QWEN_BASE_URL",
    },
    "mistral": {
        "base_url": "https://api.mistral.ai/v1",
        "key_envs": ("MISTRAL_API_KEY",),
        "base_url_env": "MISTRAL_BASE_URL",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "key_envs": ("GROQ_API_KEY",),
        "base_url_env": "GROQ_BASE_URL",
    },
    "xai": {
        "base_url": "https://api.x.ai/v1",
        "key_envs": ("XAI_API_KEY",),
        "base_url_env": "XAI_BASE_URL",
    },
    "openrouter": {   # one key -> hundreds of models from many vendors
        "base_url": "https://openrouter.ai/api/v1",
        "key_envs": ("OPENROUTER_API_KEY",),
        "base_url_env": "OPENROUTER_BASE_URL",
    },
    "together": {
        "base_url": "https://api.together.xyz/v1",
        "key_envs": ("TOGETHER_API_KEY",),
        "base_url_env": "TOGETHER_BASE_URL",
    },
    "fireworks": {
        "base_url": "https://api.fireworks.ai/inference/v1",
        "key_envs": ("FIREWORKS_API_KEY",),
        "base_url_env": "FIREWORKS_BASE_URL",
    },
    "cerebras": {
        "base_url": "https://api.cerebras.ai/v1",
        "key_envs": ("CEREBRAS_API_KEY",),
        "base_url_env": "CEREBRAS_BASE_URL",
    },
    "ollama": {       # local server, no key needed
        "base_url": "http://localhost:11434/v1",
        "key_envs": ("OLLAMA_API_KEY",),
        "base_url_env": "OLLAMA_BASE_URL",
        "key_optional": True,
    },
}

# Any other OpenAI-compatible service (vLLM, LiteLLM, LM Studio, a new vendor, ...):
#   LLM_PROVIDER=openai_compatible, LLM_BASE_URL=https://host/v1, LLM_API_KEY=...
CUSTOM_PROVIDER = "openai_compatible"


def is_known_provider(provider: str) -> bool:
    return (provider in OPENAI_COMPATIBLE_PROVIDERS or provider == CUSTOM_PROVIDER
            or provider in ("openai", "azure_openai", "anthropic", "google", "huggingface"))


def compatible_provider_key(provider: str) -> str:
    """Return the provider-specific API key from the environment ('' if unset)."""
    spec = OPENAI_COMPATIBLE_PROVIDERS[provider]
    for env in spec["key_envs"]:
        if os.getenv(env):
            return os.getenv(env, "")
    return ""


def _build_client(provider: str, config, base_url: Optional[str] = None) -> LLMClient:
    """
    Build and return an LLMClient for the given provider.

    Supported providers
    -------------------
    openai        — OpenAI API (OPENAI_API_KEY)
    azure_openai  — Azure OpenAI (LLM_API_KEY + AZURE_OPENAI_ENDPOINT + AZURE_OPENAI_API_VERSION)
    anthropic     — Anthropic Claude (LLM_API_KEY or ANTHROPIC_API_KEY)
    google        — Google Gemini (GOOGLE_API_KEY or LLM_API_KEY)
    huggingface   — HuggingFace Inference API (HF_TOKEN)
    deepseek      — DeepSeek (LLM_API_KEY or DEEPSEEK_API_KEY)
    qwen          — Alibaba Qwen via DashScope (LLM_API_KEY, DASHSCOPE_API_KEY or QWEN_API_KEY)
    mistral       — Mistral AI (LLM_API_KEY or MISTRAL_API_KEY)
    groq          — Groq-hosted open models (LLM_API_KEY or GROQ_API_KEY)
    """
    api_key = getattr(config, "llm_api_key", None) or os.getenv("LLM_API_KEY", "")

    if provider == "openai":
        key = api_key or os.getenv("OPENAI_API_KEY", "")
        if not key:
            raise ValueError("OPENAI_API_KEY or LLM_API_KEY is required for provider=openai")
        return OpenAIClientWrapper(api_key=key)

    elif provider == "azure_openai":
        key = api_key or os.getenv("AZURE_OPENAI_API_KEY", "")
        endpoint = getattr(config, "azure_openai_endpoint", None) or os.getenv("AZURE_OPENAI_ENDPOINT", "")
        api_version = getattr(config, "azure_openai_api_version", None) or os.getenv("AZURE_OPENAI_API_VERSION", "2024-08-01-preview")
        if not key:
            raise ValueError("LLM_API_KEY or AZURE_OPENAI_API_KEY is required for provider=azure_openai")
        if not endpoint:
            raise ValueError("AZURE_OPENAI_ENDPOINT is required for provider=azure_openai")
        return AzureOpenAIClientWrapper(api_key=key, endpoint=endpoint, api_version=api_version)

    elif provider == "anthropic":
        key = api_key or os.getenv("ANTHROPIC_API_KEY", "")
        if not key:
            raise ValueError("LLM_API_KEY or ANTHROPIC_API_KEY is required for provider=anthropic")
        return AnthropicClientWrapper(api_key=key)

    elif provider == "google":
        key = getattr(config, "google_api_key", None) or api_key or os.getenv("GOOGLE_API_KEY", "")
        if not key:
            raise ValueError("GOOGLE_API_KEY or LLM_API_KEY is required for provider=google")
        return GoogleGeminiClient(api_key=key)

    elif provider == "huggingface":
        return HuggingFaceClientWrapper(token=config.hf_token)

    elif provider in OPENAI_COMPATIBLE_PROVIDERS:
        spec = OPENAI_COMPATIBLE_PROVIDERS[provider]
        key = api_key or compatible_provider_key(provider)
        if not key and spec.get("key_optional"):
            key = "not-needed"          # local servers ignore the key, the SDK requires one
        if not key:
            envs = " or ".join(("LLM_API_KEY",) + tuple(spec["key_envs"]))
            raise ValueError(f"{envs} is required for provider={provider}")
        base_url = base_url or os.getenv(spec["base_url_env"]) or spec["base_url"]
        return OpenAIClientWrapper(api_key=key, base_url=base_url, provider_name=provider)

    elif provider == CUSTOM_PROVIDER:
        base_url = base_url or os.getenv("LLM_BASE_URL", "")
        if not base_url:
            raise ValueError("LLM_BASE_URL is required for provider=openai_compatible")
        if not api_key:
            api_key = "not-needed"
        return OpenAIClientWrapper(api_key=api_key, base_url=base_url, provider_name=provider)

    else:
        raise ValueError(
            f"Unknown provider: '{provider}'. "
            f"Supported: openai, azure_openai, anthropic, google, huggingface, "
            f"{CUSTOM_PROVIDER}, " + ", ".join(OPENAI_COMPATIBLE_PROVIDERS)
        )

def get_llm_client(provider: str, config) -> LLMClient:
    """
    Build the client for *provider* and wrap it so a retired / renamed model is
    replaced automatically with the closest model the account can use.
    """
    from llm_models import AdaptiveLLMClient
    return AdaptiveLLMClient(_build_client(provider, config), provider, config)


def simple_completion(messages: List[Dict[str, Any]], max_tokens: int = 1800,
                      model: Optional[str] = None) -> str:
    """
    One-shot text completion using the platform's configured provider/model
    (LLM_PROVIDER / LLM_MODEL_NAME / provider keys), including backup models.
    Raises a friendly ModelAPIError-style message upstream; returns stripped text.
    """
    from config import get_agent_config
    cfg = get_agent_config()
    client = get_llm_client(cfg.model_provider, cfg)
    resp = client.chat_completion(model=model or cfg.model_name, messages=messages,
                                  max_tokens=max_tokens)
    return (resp.choices[0].message.content or "").strip()
