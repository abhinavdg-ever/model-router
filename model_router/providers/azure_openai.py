"""Azure OpenAI (gpt-* and any non-claude deployment) on an Azure AI Foundry resource."""
from __future__ import annotations

from typing import Any

from model_router.common.config import RouterConfig
from model_router.common.schemas import Usage
from model_router.providers.base import ProviderRequest, ProviderResponse, as_int, split_notice


class AzureOpenAI:
    name = "azure-openai"
    key_header = "api-key"

    def build(self, req: ProviderRequest, cfg: RouterConfig) -> tuple[str, dict, dict]:
        url = cfg.azure_endpoint.rstrip("/") + "/openai/v1/chat/completions"
        instructions, notice = split_notice(req.system)
        system = "\n\n".join(p for p in (instructions, req.documents_block or "", notice or "") if p)
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}] if system else []
        messages += [{"role": m.role, "content": _content(m.content, req.images) if req.images and i == req.image_turn else m.content}
                     for i, m in enumerate(req.messages)]
        body: dict[str, Any] = {"model": req.model, "messages": messages}
        if "max_completion_tokens" in req.dropped_params:
            body["max_tokens"] = req.max_tokens
        else:
            body["max_completion_tokens"] = req.max_tokens
        reasoning = req.reasoning_effort and "reasoning_effort" not in req.dropped_params
        if reasoning:
            body["reasoning_effort"] = req.reasoning_effort
        elif req.temperature is not None and "temperature" not in req.dropped_params:
            body["temperature"] = req.temperature   # reasoning deployments take no temperature
        if req.schema:
            name, schema, description = req.schema
            spec: dict[str, Any] = {"name": name, "schema": schema, "strict": True}
            if description:
                spec["description"] = description
            body["response_format"] = {"type": "json_schema", "json_schema": spec}
        return url, {"Content-Type": "application/json"}, body

    def parse(self, body: dict) -> ProviderResponse:
        choice = (body.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        finish = choice.get("finish_reason")
        u = body.get("usage") or {}
        prompt = as_int(u.get("prompt_tokens"))
        completion = as_int(u.get("completion_tokens"))
        cached = as_int((u.get("prompt_tokens_details") or {}).get("cached_tokens"))
        reasoning = as_int((u.get("completion_tokens_details") or {}).get("reasoning_tokens"))
        usage = Usage(input_tokens=prompt, cached_tokens=cached, output_tokens=completion, reasoning_tokens=reasoning,
                      total_tokens=prompt + completion)
        return ProviderResponse(text=message.get("content") or "", data=None, finish_reason=finish,
                                truncated=finish == "length", refusal=message.get("refusal") or None, usage=usage,
                                response_id=body.get("id"), reported_model=body.get("model"))


def _content(text: str, images: list[Any]) -> list[dict[str, Any]]:
    """The user turn with the reference pictures before it, each named."""
    parts: list[dict[str, Any]] = []
    for image in images:
        parts.append({"type": "text", "text": f"Reference image: {image.title}"})
        parts.append({"type": "image_url", "image_url": {"url": f"data:{image.media_type};base64,{image.data}"}})
    return parts + [{"type": "text", "text": text}]
