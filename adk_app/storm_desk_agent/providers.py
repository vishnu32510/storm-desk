"""Multi-provider discovery & Google ADK BaseLlm adapter (Gemini, Groq, local Ollama).

- Gemini: uses Google ADK's native Gemini backend (`GEMINI_API_KEY` / `GOOGLE_API_KEY`).
- Groq:   enabled automatically when `GROQ_API_KEY` is set in `.env`, via `OpenAICompatLlm`.
- Ollama: enabled automatically when a fast health ping to `OLLAMA_BASE_URL/api/tags`
          succeeds, listing the actual locally installed models via `OpenAICompatLlm`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any, AsyncGenerator

import httpx
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

logger = logging.getLogger("storm_desk.llm")

GEMINI_FREE_MODELS: list[dict[str, str]] = [
    {"id": "gemini-3.1-flash-lite", "label": "Gemini 3.1 Flash-Lite (500 RPD)"},
    {"id": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash-Lite (500 RPD)"},
    {"id": "gemini-3-flash-preview", "label": "Gemini 3 Flash Preview (20 RPD)"},
    {"id": "gemini-3.6-flash", "label": "Gemini 3.6 Flash (20 RPD)"},
    {"id": "gemini-3.8-flash", "label": "Gemini 3.8 Flash (20 RPD)"},
    {"id": "gemini-helium", "label": "Gemini Helium (20 RPD)"},
    {"id": "gemini-4-hydrogen", "label": "Gemini 4 Hydrogen (20 RPD)"},
]

GROQ_FREE_MODELS: list[dict[str, str]] = [
    {"id": "openai/gpt-oss-120b", "label": "GPT-OSS 120B (128K)"},
    {"id": "openai/gpt-oss-20b", "label": "GPT-OSS 20B (128K)"},
    {"id": "qwen/qwen3.8-27b", "label": "Qwen 3.8 27B (128K)"},
]


def _default_gemini_model() -> str:
    return (
        os.getenv("GEMINI_AGENT_MODEL", "").strip()
        or os.getenv("GEMINI_QA_MODEL", "").strip()
        or os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()
    )


def _default_groq_model() -> str:
    return os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()


def _ollama_base_url() -> str:
    return os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip().rstrip("/")


def _default_ollama_model() -> str:
    return os.getenv("OLLAMA_MODEL", "qwen2.5:14b").strip()


def _ensure_model_in_list(models: list[dict[str, str]], model_id: str) -> list[dict[str, str]]:
    if not model_id or any(m["id"] == model_id for m in models):
        return models
    return [{"id": model_id, "label": f"{model_id} (.env default)"}, *models]


def ping_ollama_models(base_url: str | None = None, timeout: float = 0.6) -> list[dict[str, str]]:
    """Ping local Ollama `/api/tags` quickly and return installed models (or [] if unreachable)."""
    url = (base_url or _ollama_base_url()).rstrip("/")
    if not url:
        return []
    try:
        resp = httpx.get(f"{url}/api/tags", timeout=timeout)
        if resp.status_code != 200:
            return []
        data = resp.json()
        raw_models = data.get("models") or []
        models: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in raw_models:
            name = str(item.get("name") or item.get("model") or "").strip()
            if name and name not in seen:
                seen.add(name)
                models.append({"id": name, "label": name})
        return models
    except Exception:
        return []


def discover_providers(*, check_ollama: bool = True) -> dict[str, Any]:
    """Return available LLM providers, their models, and `.env` defaults."""
    providers: list[dict[str, Any]] = []

    if os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip():
        default_gem = _default_gemini_model()
        providers.append(
            {
                "id": "gemini",
                "label": "Gemini (Free Tier)",
                "default_model": default_gem,
                "models": _ensure_model_in_list(list(GEMINI_FREE_MODELS), default_gem),
            }
        )

    if os.getenv("GROQ_API_KEY", "").strip():
        default_groq = _default_groq_model()
        providers.append(
            {
                "id": "groq",
                "label": "Groq (Free Tier)",
                "default_model": default_groq,
                "models": _ensure_model_in_list(list(GROQ_FREE_MODELS), default_groq),
            }
        )

    if check_ollama:
        ollama_models = ping_ollama_models()
        if ollama_models:
            env_ollama = _default_ollama_model()
            installed_ids = {m["id"] for m in ollama_models}
            default_ol = env_ollama if env_ollama in installed_ids else ollama_models[0]["id"]
            providers.append(
                {
                    "id": "ollama",
                    "label": "Ollama (Local)",
                    "base_url": _ollama_base_url(),
                    "default_model": default_ol,
                    "models": ollama_models,
                }
            )

    env_provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    available_ids = {p["id"] for p in providers}
    if env_provider in available_ids:
        chosen_provider = env_provider
    elif providers:
        chosen_provider = providers[0]["id"]
    else:
        chosen_provider = "offline"

    chosen_model = next(
        (p["default_model"] for p in providers if p["id"] == chosen_provider),
        "heuristic",
    )

    return {
        "default_provider": chosen_provider,
        "default_model": chosen_model,
        "providers": providers,
    }


def _schema_to_json(schema: Any) -> dict[str, Any]:
    """Convert google.genai Schema objects into OpenAI JSON Schema dicts."""
    if schema is None:
        return {"type": "object", "properties": {}}
    if isinstance(schema, dict):
        return schema

    out: dict[str, Any] = {}
    raw_type = getattr(schema, "type", None)
    if raw_type is not None:
        t_str = str(raw_type).split(".")[-1].lower()
        type_map = {
            "string": "string",
            "integer": "integer",
            "number": "number",
            "boolean": "boolean",
            "array": "array",
            "object": "object",
        }
        out["type"] = type_map.get(t_str, "string")

    desc = getattr(schema, "description", None)
    if desc:
        out["description"] = desc

    enum_vals = getattr(schema, "enum", None)
    if enum_vals:
        out["enum"] = list(enum_vals)

    items = getattr(schema, "items", None)
    if items is not None:
        out["items"] = _schema_to_json(items)

    props = getattr(schema, "properties", None)
    if props:
        out["properties"] = {k: _schema_to_json(v) for k, v in props.items()}

    required = getattr(schema, "required", None)
    if required:
        out["required"] = list(required)

    if "type" not in out:
        out["type"] = "object"
    return out


def _extract_openai_tools(llm_request: LlmRequest) -> list[dict[str, Any]]:
    tools_out: list[dict[str, Any]] = []
    cfg = llm_request.config
    raw_tools = getattr(cfg, "tools", None) if cfg is not None else None
    if not raw_tools:
        return tools_out

    for tool in raw_tools:
        decls = getattr(tool, "function_declarations", None) or []
        for decl in decls:
            params = _schema_to_json(getattr(decl, "parameters", None))
            tools_out.append(
                {
                    "type": "function",
                    "function": {
                        "name": decl.name,
                        "description": getattr(decl, "description", "") or "",
                        "parameters": params,
                    },
                }
            )
    return tools_out


def _extract_system_instruction(llm_request: LlmRequest) -> str:
    cfg = llm_request.config
    sys_inst = getattr(cfg, "system_instruction", None) if cfg is not None else None
    if not sys_inst:
        return ""
    if isinstance(sys_inst, str):
        return sys_inst
    if isinstance(sys_inst, list):
        parts: list[str] = []
        for item in sys_inst:
            if isinstance(item, str):
                parts.append(item)
            elif getattr(item, "text", None):
                parts.append(item.text)
        return "\n".join(parts)
    if getattr(sys_inst, "parts", None):
        return "\n".join(p.text for p in sys_inst.parts if getattr(p, "text", None))
    return str(sys_inst)


def _contents_to_openai_messages(llm_request: LlmRequest) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    sys_text = _extract_system_instruction(llm_request)
    if sys_text:
        messages.append({"role": "system", "content": sys_text})

    # Track pending call IDs by function name so Gemini-originated turns without IDs match cleanly
    pending_ids_by_name: dict[str, list[str]] = {}

    for content in llm_request.contents or []:
        role = getattr(content, "role", "user") or "user"
        parts = getattr(content, "parts", None) or []

        text_chunks: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        tool_responses: list[dict[str, Any]] = []

        for part in parts:
            if getattr(part, "thought", False):
                continue
            if getattr(part, "text", None):
                text_chunks.append(part.text)
            fc = getattr(part, "function_call", None)
            if fc is not None:
                call_id = getattr(fc, "id", None) or f"call_{uuid.uuid4().hex[:10]}"
                pending_ids_by_name.setdefault(fc.name, []).append(call_id)
                tool_calls.append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": fc.name,
                            "arguments": json.dumps(dict(fc.args or {}), ensure_ascii=False),
                        },
                    }
                )
            fr = getattr(part, "function_response", None)
            if fr is not None:
                raw_id = getattr(fr, "id", None)
                if raw_id:
                    call_id = raw_id
                elif pending_ids_by_name.get(fr.name):
                    call_id = pending_ids_by_name[fr.name].pop(0)
                else:
                    call_id = f"call_{uuid.uuid4().hex[:10]}"
                tool_responses.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": fr.name,
                        "content": json.dumps(fr.response, ensure_ascii=False),
                    }
                )

        if tool_responses:
            messages.extend(tool_responses)
        elif role == "model":
            msg: dict[str, Any] = {
                "role": "assistant",
                "content": "\n".join(text_chunks) if text_chunks else None,
            }
            if tool_calls:
                msg["tool_calls"] = tool_calls
            messages.append(msg)
        else:
            if text_chunks:
                messages.append({"role": "user", "content": "\n".join(text_chunks)})

    return messages


def _retry_wait_seconds(resp: httpx.Response, attempt: int) -> float:
    header = resp.headers.get("retry-after")
    if header:
        try:
            return max(0.5, min(float(header), 10.0))
        except ValueError:
            pass
    return min(1.5 * (2**attempt), 8.0)


class OpenAICompatLlm(BaseLlm):
    """Lightweight Google ADK BaseLlm adapter for OpenAI-compatible APIs (Groq & Ollama)."""

    provider_name: str
    endpoint_url: str
    api_key: str = ""
    timeout_s: float = 60.0
    max_retries: int = 3

    async def generate_content_async(
        self,
        llm_request: LlmRequest,
        stream: bool = False,
    ) -> AsyncGenerator[LlmResponse, None]:
        messages = _contents_to_openai_messages(llm_request)
        tools = _extract_openai_tools(llm_request)

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.0,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        data: dict[str, Any] = {}
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            for attempt in range(self.max_retries + 1):
                t_req = time.perf_counter()
                logger.info(
                    "[LLM -> HTTP] via=adk provider=%s model=%s endpoint=%s attempt=%d",
                    self.provider_name,
                    self.model,
                    self.endpoint_url,
                    attempt + 1,
                )
                resp = await client.post(self.endpoint_url, headers=headers, json=payload)
                req_ms = round((time.perf_counter() - t_req) * 1000, 1)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    wait_s = _retry_wait_seconds(resp, attempt)
                    logger.warning(
                        "[LLM !! RETRY] via=adk provider=%s model=%s status=%d wait=%.1fs",
                        self.provider_name,
                        self.model,
                        resp.status_code,
                        wait_s,
                    )
                    await asyncio.sleep(wait_s)
                    continue
                resp.raise_for_status()
                data = resp.json()
                tc_count = len(((data.get("choices") or [{}])[0]).get("message", {}).get("tool_calls") or [])
                logger.info(
                    "[LLM <- HTTP] via=adk provider=%s model=%s status=%d tool_calls=%d duration=%.1fms",
                    self.provider_name,
                    self.model,
                    resp.status_code,
                    tc_count,
                    req_ms,
                )
                break

        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}

        parts: list[types.Part] = []
        content_text = message.get("content")
        if isinstance(content_text, str) and content_text.strip():
            parts.append(types.Part.from_text(text=content_text))

        for tc in message.get("tool_calls") or []:
            fn = tc.get("function") or {}
            fn_name = fn.get("name", "")
            raw_args = fn.get("arguments", "{}")
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
            except json.JSONDecodeError:
                parsed_args = {}
            part = types.Part(
                function_call=types.FunctionCall(
                    id=tc.get("id") or f"call_{uuid.uuid4().hex[:10]}",
                    name=fn_name,
                    args=parsed_args,
                )
            )
            parts.append(part)

        raw_usage = data.get("usage") or {}
        usage_meta = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=int(raw_usage.get("prompt_tokens") or 0),
            candidates_token_count=int(raw_usage.get("completion_tokens") or 0),
            total_token_count=int(raw_usage.get("total_tokens") or 0),
        )

        yield LlmResponse(
            content=types.Content(role="model", parts=parts),
            usage_metadata=usage_meta,
            partial=False,
            turn_complete=True,
        )


def build_adk_model(provider: str, model: str) -> str | BaseLlm:
    """Return a Google ADK native model string (Gemini) or `OpenAICompatLlm` (Groq/Ollama)."""
    p = provider.strip().lower()
    m = model.strip()
    if p == "gemini":
        if not (os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()):
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        return m
    if p == "groq":
        api_key = os.getenv("GROQ_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GROQ_API_KEY is not configured.")
        return OpenAICompatLlm(
            model=m,
            provider_name="groq",
            endpoint_url="https://api.groq.com/openai/v1/chat/completions",
            api_key=api_key,
            timeout_s=45.0,
        )
    if p == "ollama":
        base_url = _ollama_base_url()
        return OpenAICompatLlm(
            model=m,
            provider_name="ollama",
            endpoint_url=f"{base_url}/v1/chat/completions",
            api_key="ollama",
            timeout_s=90.0,
        )
    raise ValueError(f"Unsupported LLM provider: {provider!r}")
