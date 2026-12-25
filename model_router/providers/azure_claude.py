"""Claude (claude-* deployments) through the Anthropic Messages API on Azure AI Foundry."""
from __future__ import annotations

import json
from typing import Any

from model_router.common.config import RouterConfig
from model_router.common.schemas import Usage
from model_router.providers.base import ProviderRequest, ProviderResponse, as_int, split_notice

TOOL = "respond"


class AzureClaude:
    name = "azure-claude"
    key_header = "x-api-key"

    def build(self, req: ProviderRequest, cfg: RouterConfig) -> tuple[str, dict, dict]:
        url = cfg.azure_endpoint.rstrip("/") + "/anthropic/v1/messages"
        instructions, notice = split_notice(req.system)
        system: list[dict[str, Any]] = []
        if instructions:
            system.append({"type": "text", "text": instructions})
        if req.documents_block:
            system.append({"type": "text", "text": req.documents_block, "cache_control": {"type": "ephemeral"}})
        if notice:
            system.append({"type": "text", "text": notice})
        body: dict[str, Any] = {
            "model": req.model,
            "max_tokens": req.max_tokens,
            "messages": [{"role": m.role, "content": _content(m.content, req.images) if req.images and i == req.image_turn else m.content}
                         for i, m in enumerate(req.messages)],
        }
        if system:
            body["system"] = system
        if req.temperature is not None and "temperature" not in req.dropped_params:
            body["temperature"] = req.temperature
        if req.schema:
            name, schema, description = req.schema
            body["tools"] = [{"name": TOOL, "description": description or f"Reply with a {name} object.",
                              "input_schema": schema}]
            body["tool_choice"] = {"type": "tool", "name": TOOL}
        return url, {"Content-Type": "application/json", "anthropic-version": cfg.anthropic_version}, body

    def parse(self, body: dict) -> ProviderResponse:
        blocks = body.get("content") or []
        tool = next((b for b in blocks if b.get("type") == "tool_use"), None)
        data = tool.get("input") if tool and isinstance(tool.get("input"), dict) else None
        text = json.dumps(data) if data is not None else "".join(
            b.get("text", "") for b in blocks if b.get("type") == "text")
        stop = body.get("stop_reason")
        u = body.get("usage") or {}
        fresh = as_int(u.get("input_tokens"))
        read = as_int(u.get("cache_read_input_tokens"))
        write = as_int(u.get("cache_creation_input_tokens"))
        out = as_int(u.get("output_tokens"))
        usage = Usage(input_tokens=fresh + read + write, cached_tokens=read, cache_write_tokens=write,
                      output_tokens=out, total_tokens=fresh + read + write + out)
        return ProviderResponse(text=text, data=data, finish_reason=stop, truncated=stop == "max_tokens",
                                refusal=(text or "refusal") if stop == "refusal" else None, usage=usage,
                                response_id=body.get("id"), reported_model=body.get("model"))


def _content(text: str, images: list[Any]) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    for image in images:
        parts.append({"type": "text", "text": f"Reference image: {image.title}"})
        parts.append({"type": "image", "source": {"type": "base64", "media_type": image.media_type, "data": image.data}})
    return parts + [{"type": "text", "text": text}]
