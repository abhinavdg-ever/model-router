"""A JSON Schema from an HTTP caller turned into a Pydantic class, so it can be a response_model.

Covers what structured output uses: objects, arrays, strings (with date and date-time formats),
numbers, integers, booleans, null, enum, const, anyOf/oneOf, type lists and local $ref. Recursive
schemas are refused.
"""
from __future__ import annotations

import keyword
import re
from datetime import date, datetime
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, create_model

MAX_MODELS = 64
SCALARS: dict[str, Any] = {"integer": int, "number": float, "boolean": bool, "null": type(None)}


class SchemaError(ValueError):
    pass


def _class_name(text: str) -> str:
    name = re.sub(r"\W", "_", text).strip("_") or "Response"
    return name if name[0].isalpha() else f"M_{name}"


def _field_name(prop: str) -> str:
    name = re.sub(r"\W", "_", prop)
    if not name or name[0].isdigit() or name.startswith("_") or keyword.iskeyword(name) or hasattr(BaseModel, name):
        name = f"f_{name.lstrip('_')}"
    return name


class _Builder:
    def __init__(self, schema: dict[str, Any]) -> None:
        self.defs = schema.get("$defs") or schema.get("definitions") or {}
        self.models: dict[str, type[BaseModel]] = {}
        self.building: set[str] = set()
        self.count = 0

    def type_of(self, node: Any, name: str) -> Any:
        if not isinstance(node, dict) or not node:
            return Any
        if "$ref" in node:
            return self._ref(node["$ref"])
        for key in ("anyOf", "oneOf"):
            if key in node:
                options = tuple(self.type_of(o, f"{name}_{i}") for i, o in enumerate(node[key]))
                return Union[options] if len(options) > 1 else options[0]
        if "enum" in node:
            return Literal[tuple(node["enum"])]
        if "const" in node:
            return Literal[node["const"]]
        kind = node.get("type")
        if isinstance(kind, list):
            options = tuple(self.type_of({**node, "type": k}, name) for k in kind)
            return Union[options] if len(options) > 1 else options[0]
        if kind == "object" or "properties" in node:
            return self._object(node, name)
        if kind == "array":
            return list[self.type_of(node.get("items", {}), f"{name}_item")]
        if kind == "string":
            return {"date": date, "date-time": datetime}.get(node.get("format", ""), str)
        return SCALARS.get(kind, Any)

    def _ref(self, ref: str) -> Any:
        if not ref.startswith(("#/$defs/", "#/definitions/")):
            raise SchemaError(f"only local $ref is supported, not {ref}")
        key = ref.rsplit("/", 1)[-1]
        if key in self.models:
            return self.models[key]
        if key in self.building:
            raise SchemaError("recursive schemas are not supported")
        if key not in self.defs:
            raise SchemaError(f"$ref {ref} not found")
        self.building.add(key)
        try:
            built = self.type_of(self.defs[key], key)
        finally:
            self.building.discard(key)
        if isinstance(built, type) and issubclass(built, BaseModel):
            self.models[key] = built
        return built

    def _object(self, node: dict[str, Any], name: str) -> Any:
        props = node.get("properties") or {}
        if not props:
            return dict[str, Any]
        self.count += 1
        if self.count > MAX_MODELS:
            raise SchemaError(f"schema has more than {MAX_MODELS} objects")
        required = set(node.get("required") or [])
        fields: dict[str, Any] = {}
        for prop, sub in props.items():
            py_type = self.type_of(sub, f"{name}_{prop}")
            extra = {"alias": prop} if _field_name(prop) != prop else {}
            description = sub.get("description") if isinstance(sub, dict) else None
            if prop in required:
                fields[_field_name(prop)] = (py_type, Field(..., description=description, **extra))
            else:
                default = sub.get("default") if isinstance(sub, dict) else None
                fields[_field_name(prop)] = (Optional[py_type], Field(default, description=description, **extra))
        model = create_model(_class_name(node.get("title") or name),
                             __config__=ConfigDict(extra="forbid", populate_by_name=True, protected_namespaces=()),
                             __doc__=node.get("description"), **fields)
        return model


def model_from_schema(schema: dict[str, Any]) -> type[BaseModel]:
    """The root must be an object with properties."""
    if not isinstance(schema, dict) or not (schema.get("type") == "object" or "properties" in schema):
        raise SchemaError("response_schema must be a JSON Schema object with properties")
    built = _Builder(schema).type_of(schema, schema.get("title") or "Response")
    if not (isinstance(built, type) and issubclass(built, BaseModel)):
        raise SchemaError("response_schema must describe an object with properties")
    return built
