"""Pydantic response models <-> JSON schemas, validation and the repair message."""
from __future__ import annotations

import copy
import inspect
import json
import re
from typing import Any

from pydantic import BaseModel, ValidationError

DROP_KEYS = ("default", "examples", "discriminator")
REPAIR = ("Your previous reply did not match the required schema. Errors: {errors}. "
          "Reply again with only the corrected object.")


def schema_name(model: type[BaseModel]) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", model.__name__)[:64]


def schema_description(model: type[BaseModel]) -> str:
    doc = model.__dict__.get("__doc__")
    return inspect.cleandoc(doc) if doc else ""


def base_schema(model: type[BaseModel]) -> dict[str, Any]:
    """model_json_schema() with $ref/$defs inlined; a $ref is left only for recursive models."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})
    kept: dict[str, Any] = {}

    def inline(node: Any, stack: tuple[str, ...]) -> Any:
        if isinstance(node, list):
            return [inline(x, stack) for x in node]
        if not isinstance(node, dict):
            return node
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            name = ref.split("/")[-1]
            if name in stack:   # recursive: keep the reference
                if name not in kept:
                    kept[name] = None
                    kept[name] = inline(copy.deepcopy(defs[name]), stack)
                return {k: v for k, v in node.items()}
            resolved = inline(copy.deepcopy(defs[name]), stack + (name,))
            extra = {k: inline(v, stack) for k, v in node.items() if k != "$ref"}
            return {**resolved, **extra}
        return {k: inline(v, stack) for k, v in node.items()}

    out = inline(schema, (model.__name__,) if model.__name__ in defs else ())
    if kept:
        out["$defs"] = kept
    return out


def _walk(node: Any, fn, root: bool = True) -> None:
    """Call fn on every schema node (not on property-name maps)."""
    if not isinstance(node, dict):
        return
    fn(node, root)
    for key in ("properties", "$defs"):
        for child in (node.get(key) or {}).values():
            _walk(child, fn, False)
    for key in ("items", "additionalProperties", "not"):
        if isinstance(node.get(key), dict):
            _walk(node[key], fn, False)
    for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
        for child in node.get(key) or []:
            _walk(child, fn, False)


def _is_object(node: dict[str, Any]) -> bool:
    return node.get("type") == "object" or "properties" in node


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Azure OpenAI strict mode: closed objects, every property required, no defaults."""
    schema = base_schema(model)

    def fix(node: dict[str, Any], root: bool) -> None:
        for key in DROP_KEYS:
            node.pop(key, None)
        if not root:
            node.pop("title", None)
        if "const" in node:
            node["enum"] = [node.pop("const")]
        if _is_object(node):
            node["additionalProperties"] = False
            node["required"] = list((node.get("properties") or {}).keys())

    _walk(schema, fix)
    return schema


def tool_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Claude tool input_schema: the base schema with closed objects."""
    schema = base_schema(model)

    def fix(node: dict[str, Any], root: bool) -> None:
        if _is_object(node):
            node["additionalProperties"] = False

    _walk(schema, fix)
    return schema


def validate(model: type[BaseModel], text: str, data: dict[str, Any] | None) -> tuple[Any, list[dict[str, Any]]]:
    """(parsed, []) or (None, errors). data is Claude's tool input; otherwise text is parsed."""
    if data is None:
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, TypeError) as e:
            return None, [{"type": "json_invalid", "loc": [], "msg": f"Invalid JSON: {e.msg if hasattr(e, 'msg') else e}"}]
    try:
        return model.model_validate(data), []
    except ValidationError as e:
        return None, e.errors(include_input=False, include_url=False)


def repair_message(errors: list[dict[str, Any]]) -> str:
    compact = json.dumps(errors, separators=(",", ":"), default=str)
    return REPAIR.format(errors=compact)
