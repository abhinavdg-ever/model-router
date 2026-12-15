"""Overlap, merge, vault, leak check, fail closed, and the fixture notes."""
import json
from pathlib import Path

import pytest

from model_router.common.config import RedactionConfig
from model_router.common.schemas import KnownPHI
from model_router.redaction import RedactionError, Redactor
from model_router.redaction.detectors import known as known_mod
from model_router.redaction.spans import Span, merge, resolve
from model_router.redaction.vault import Vault

NOTES = Path(__file__).parent / "fixtures" / "notes"


def load_note(path):
    text = path.read_text(encoding="utf-8")
    phi = json.loads(text.split("=== phi\n")[1].split("\n=== input")[0])
    note = text.split("=== input\n")[1].split("\n=== expected")[0]
    expected = text.split("=== expected\n")[1].rstrip("\n")
    return KnownPHI.from_request(phi, {"other_names": "other_names"}), note, expected


NOTE_FILES = sorted(p for p in NOTES.glob("*.txt") if not p.name.startswith("._"))


def test_at_least_twenty_notes():
    assert len(NOTE_FILES) >= 20


@pytest.mark.parametrize("path", NOTE_FILES, ids=lambda p: p.stem)
def test_fixture_notes(redactor, path):
    phi, note, expected = load_note(path)
    assert redactor.session(phi).redact(note) == expected


# ---- spans

def S(start, end, prio, kind="name", key="k"):
    return Span(start, end, kind, key, prio, "t")


def test_resolve_priority_then_length():
    got = resolve([S(0, 5, 40, "phone"), S(0, 3, 80, "phone"), S(2, 9, 80, "phone"), S(20, 25, 60, "phone")])
    assert [(s.start, s.end) for s in got] == [(2, 9), (20, 25)]


def test_resolve_widens_name_with_list_evidence_only():
    got = resolve([S(0, 7, 100, key="name:p0"), S(0, 13, 50, key="name:abhinav kumar")])
    assert [(s.start, s.end, s.key) for s in got] == [(0, 13, "name:p0")]
    got = resolve([S(0, 7, 100, key="name:p0"), S(0, 13, 40, key="ner")])
    assert [(s.start, s.end) for s in got] == [(0, 7)]


def test_merge_same_key_across_initial():
    text = "Maria J. Gonzalez"
    got = merge([S(0, 5, 100, key="name:p0"), S(9, 17, 100, key="name:p0")], text)
    assert [(s.start, s.end) for s in got] == [(0, 17)]
    assert len(merge([S(0, 5, 100, key="a"), S(9, 17, 100, key="b")], text)) == 2


# ---- vault

def test_vault_same_key_same_placeholder_and_restore():
    v = Vault()
    assert v.placeholder("name", "name:p0", "Abhinav") == "[NAME_1]"
    assert v.placeholder("phone", "phone:1", "810") == "[PHONE_1]"
    assert v.placeholder("name", "name:p0", "ABHINAV") == "[NAME_1]"
    assert v.placeholder("name", "name:x", "Rao") == "[NAME_2]"
    assert v.restore("[NAME_1] and [NAME_2] at [PHONE_1]") == "Abhinav and Rao at 810"
    assert v.found() == {"name": ["Abhinav", "Rao"], "phone": ["810"]}
    assert "Abhinav" not in repr(v) and "Abhinav" not in str(v)


def test_placeholder_format():
    assert Vault("<<{KIND}-{n}>>").placeholder("dob", "dob:x", "1") == "<<DOB-1>>"


# ---- session

def test_same_person_same_placeholder_across_parts(redactor):
    s = redactor.session(KnownPHI(first_name="Maria", last_name="Gonzalez"))
    a = s.redact("Records for Maria Gonzalez")
    b = s.redact("GONZALEZ, MARIA admitted")
    assert "[NAME_1]" in a and b.startswith("[NAME_1]")


def test_name_found_in_one_part_removed_from_all(redactor):
    s = redactor.session(None)
    s.prime(["Abhinav seen today", "Records for Abhinav"])
    assert s.redact("Abhinav seen today") == "[NAME_1] seen today"


def test_counts(redactor):
    s = redactor.session(None)
    s.redact("Send results to a.k@example.com, SSN 123-45-6789, b@c.org")
    assert dict(s.counts) == {"email": 2, "ssn": 1} and s.total == 3


def test_detect_reports_spans_not_values(redactor):
    d = redactor.detect("Get all Medical records for Abhinav - Ph: 8105674887")
    assert d.counts == {"name": 1, "phone": 1} and sorted(d.kinds) == ["name", "phone"]
    assert "Abhinav" not in d.model_dump_json().replace(d.text, "")


# ---- leak check and fail closed

def test_leak_check_fails_closed_when_d1_misses(redactor, monkeypatch):
    phi = KnownPHI(first_name="Zorblax")   # not on any list, so only D1 would find it
    real = known_mod.KnownDetector.detect
    calls = {"n": 0}

    def flaky(self, text, p):
        calls["n"] += 1
        return [] if calls["n"] == 1 else real(self, text, p)   # miss during detection, catch in leak check
    monkeypatch.setattr(known_mod.KnownDetector, "detect", flaky)
    with pytest.raises(RedactionError) as e:
        redactor.session(phi).redact("note about zorblax today")
    assert e.value.kinds == ["name"] and "zorblax" not in str(e.value).lower()


def test_leak_check_digits_only_search(redactor, monkeypatch):
    monkeypatch.setattr(known_mod.KnownDetector, "detect", lambda self, text, p: [])
    with pytest.raises(RedactionError) as e:
        redactor.session(KnownPHI(phone="8105674887")).redact("x 81-05-67-48-87 y")
    assert e.value.kinds == ["phone"]


def test_detector_exception_names_detector_only(redactor, monkeypatch):
    from model_router.redaction.detectors import context
    monkeypatch.setattr(context.ContextDetector, "detect", lambda self, t, p: 1 / 0)
    with pytest.raises(RedactionError) as e:
        redactor.session(None).redact("Patient Abhinav")
    assert "context" in str(e.value) and "ZeroDivisionError" in str(e.value) and "Abhinav" not in str(e.value)


def test_spacy_missing_is_a_redaction_error(monkeypatch):
    from model_router.redaction.detectors import names_ner
    monkeypatch.setattr(names_ner, "_nlp", None)

    def boom(*a, **k):
        raise OSError("no model")
    import spacy
    monkeypatch.setattr(spacy, "load", boom)
    r = Redactor(RedactionConfig(name_engine="spacy_sm"))
    with pytest.raises(RedactionError, match="names_ner"):
        r.session(None).redact("Spoke with Anita")


def test_name_engine_none_skips_spacy():
    r = Redactor(RedactionConfig(name_engine="none"))
    assert all(d.name != "names_ner" for d in r.detectors)


def test_unicode_dashes_and_spaces(redactor):
    out = redactor.session(KnownPHI(phone="8105674887")).redact("call 810–567–4887 now")
    assert out == "call [PHONE_1] now"
