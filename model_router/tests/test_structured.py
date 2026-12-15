from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from model_router.structured import (base_schema, repair_message, schema_description, schema_name, strict_schema,
                                     tool_schema, validate)


class DocumentSpec(BaseModel):
    type: str
    loinc: str | None = None
    resource: Literal["DocumentReference", "Observation", "DiagnosticReport"]
    date_from: date | None = None
    date_to: date | None = None
    reason: str


class RecordRequest(BaseModel):
    """Records to fetch for one patient."""
    patient_ref: str
    contact_ref: str | None = None
    documents: list[DocumentSpec]


class Tree(BaseModel):
    name: str
    children: list["Tree"] = []


class Fixed(BaseModel):
    kind: Literal["x"] = Field("x", examples=["x"])


def _all_nodes(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _all_nodes(v)
    elif isinstance(node, list):
        for v in node:
            yield from _all_nodes(v)


def test_base_schema_inlines_defs():
    s = base_schema(RecordRequest)
    assert "$defs" not in s and "$ref" not in json_text(s)
    assert s["properties"]["documents"]["items"]["properties"]["resource"]["enum"]


def json_text(s):
    import json
    return json.dumps(s)


def test_recursive_model_keeps_ref():
    s = base_schema(Tree)
    assert "$ref" in json_text(s) and "$defs" in s


def test_strict_schema_rules():
    s = strict_schema(RecordRequest)
    for node in _all_nodes(s):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])
        assert "default" not in node and "examples" not in node
    assert "title" in s and "title" not in s["properties"]["patient_ref"]
    assert "properties" in s["properties"]["documents"]["items"]   # a property named "type" survives


def test_const_becomes_enum():
    s = strict_schema(Fixed)
    node = s["properties"]["kind"]
    assert "const" not in json_text(s) and node.get("enum") == ["x"]


def test_tool_schema_closed_objects():
    s = tool_schema(RecordRequest)
    assert s["additionalProperties"] is False
    assert s["properties"]["documents"]["items"]["additionalProperties"] is False


def test_name_and_description():
    class Bad_Name_With_Spaces(BaseModel):
        x: int
    assert schema_name(RecordRequest) == "RecordRequest"
    assert schema_name(Bad_Name_With_Spaces) == "Bad_Name_With_Spaces"
    assert schema_description(RecordRequest) == "Records to fetch for one patient."
    assert schema_description(Tree) == ""


def test_validate_and_repair_message():
    ok, errs = validate(RecordRequest, '{"patient_ref": "[NAME_1]", "documents": []}', None)
    assert ok.patient_ref == "[NAME_1]" and errs == []
    bad, errs = validate(RecordRequest, '{"patient_ref": "[NAME_1]", "documents": "all"}', None)
    assert bad is None and errs[0]["loc"] == ("documents",)
    assert "input" not in errs[0]
    _, errs = validate(RecordRequest, "not json", None)
    assert errs[0]["type"] == "json_invalid"
    ok, _ = validate(RecordRequest, "", {"patient_ref": "p", "documents": []})
    assert ok.patient_ref == "p"
    msg = repair_message([{"type": "list_type", "loc": ["documents"], "msg": "Input should be a valid list"}])
    assert msg.startswith("Your previous reply did not match the required schema. Errors: [{")
    assert msg.endswith("Reply again with only the corrected object.")
