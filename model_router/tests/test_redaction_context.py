"""D2 labels and patterns, D3 Phileas, D4 spaCy, D5 name lists."""
import pytest

from model_router.common.config import RedactionConfig
from model_router.redaction.detectors.context import ContextDetector
from model_router.redaction.detectors.gazetteer import GazetteerDetector
from model_router.redaction.detectors.names_ner import NamesNerDetector, chunks
from model_router.redaction.detectors.phileas_det import PhileasDetector

D2 = ContextDetector()


def kinds(detector, text):
    return [(s.kind, text[s.start:s.end]) for s in sorted(detector.detect(text, None), key=lambda s: s.start)]


@pytest.mark.parametrize("text,value", [
    ("DOB: 03/14/1980", "03/14/1980"), ("D.O.B. 14-Mar-1980", "14-Mar-1980"),
    ("Date of Birth - 1980-03-14", "1980-03-14"), ("born on 14 March 1980", "14 March 1980"),
])
def test_labelled_dob(text, value):
    assert ("dob", value) in kinds(D2, text)


@pytest.mark.parametrize("text,value", [("MRN: 0012742400", "0012742400"), ("UHID: HYD-0048213", "HYD-0048213"),
                                        ("Member ID 9XK2210", "9XK2210"), ("IP No. 22/4471", "22/4471")])
def test_labelled_mrn(text, value):
    assert ("mrn", value) in kinds(D2, text)


def test_mrn_label_needs_a_digit():
    assert all(k != "mrn" for k, _ in kinds(D2, "MRN: pending"))


@pytest.mark.parametrize("text,value", [
    ("Patient: Maria J. Gonzalez DOB: x", "Maria J. Gonzalez"), ("Pt: RAO, SURESH | Age 62", "RAO, SURESH"),
    ("Name - Priya Nair Age 49", "Priya Nair"), ("Mother: Lakshmi", "Lakshmi"),
])
def test_labelled_names(text, value):
    assert ("name", value) in kinds(D2, text)


@pytest.mark.parametrize("text", ["Patient: Unknown", "Name: N/A", "Patient: The"])
def test_labelled_name_empty_values(text):
    assert all(k != "name" for k, _ in kinds(D2, text))


def test_titles_keep_the_title():
    assert ("name", "Rao") in kinds(D2, "Will review with Dr. Rao on May 3")
    assert ("name", "Priya Nair") in kinds(D2, "Mrs. Priya Nair, DOB")


def test_titles_switch():
    d = ContextDetector(RedactionConfig(redact_titled_names=False))
    assert all(k != "name" for k, _ in kinds(d, "Dr. Rao"))


@pytest.mark.parametrize("text,value", [("Ph: 8105674887", "8105674887"), ("Mob 98450 12345", "98450 12345"),
                                        ("call +91 81056 74887", "+91 81056 74887"), ("Tel: 567-4887", "567-4887"),
                                        ("(810) 567-4887", "(810) 567-4887")])
def test_phones(text, value):
    assert ("phone", value) in kinds(D2, text)


def test_bare_digits_switch():
    assert kinds(ContextDetector(RedactionConfig(phone_bare_digits=False)), "id 8105674887") == []


def test_email_ssn_aadhaar():
    got = kinds(D2, "a.k@example.com SSN 123-45-6789 Aadhaar 1234 5678 9012")
    assert ("email", "a.k@example.com") in got and ("ssn", "123-45-6789") in got and ("id", "1234 5678 9012") in got
    assert all(k != "id" for k, _ in kinds(ContextDetector(RedactionConfig(redact_aadhaar=False)), "1234 5678 9012"))


def test_custom_patterns_group_one():
    d = ContextDetector(RedactionConfig(extra_patterns={"mrn": [r"\bACC-(\d{6})\b"]}))
    assert ("mrn", "123456") in kinds(d, "ref ACC-123456")


@pytest.mark.parametrize("text", ["Metformin 500 mg, LOINC 4548-4, CPT 83036, GSD measure", "Age 62, ZIP 94110",
                                  "HbA1c 7.9 on 2026-10-02"])
def test_clinical_text_untouched(text):
    assert kinds(D2, text) == []


# ---- D3

def test_phileas_spans_mapped():
    text = "Call 555-123-4567, a.k@example.com, SSN 123-45-6789"
    got = kinds(PhileasDetector(), text)
    assert ("phone", "555-123-4567") in got and ("email", "a.k@example.com") in got and ("ssn", "123-45-6789") in got


def test_phileas_missing_is_skipped_or_error(monkeypatch):
    d = PhileasDetector()
    d.available = False
    assert d.detect("8105674887", None) == []
    strict = PhileasDetector(RedactionConfig(require_phileas=True))
    strict.available = False
    with pytest.raises(RuntimeError):
        strict.detect("8105674887", None)


# ---- D4

def test_spacy_person_names(redactor):
    got = kinds(NamesNerDetector(), "Spoke with her daughter Anita about follow-up. Referred by Rahul Verma.")
    assert ("name", "Anita") in got and ("name", "Rahul Verma") in got


def test_spacy_filters_allowlist_and_short_caps(redactor):
    assert kinds(NamesNerDetector(), "Started Lantus and Metformin. GSD measure.") == []


def test_chunks_on_paragraphs():
    text = ("a" * 60 + "\n\n") * 5
    parts = chunks(text, size=130)
    assert "".join(p for _, p in parts) == text and all(len(p) <= 130 for _, p in parts)
    assert all(text[o:o + len(p)] == p for o, p in parts)


# ---- D5

D5 = GazetteerDetector()


@pytest.mark.parametrize("text,value", [
    ("Get all Medical records for Abhinav - Ph: 8105674887", "Abhinav"),
    ("Call Sharma at 98450 12345", "Sharma"), ("son of Suresh", "Suresh"), ("Abhinav Sharma came", "Abhinav Sharma"),
])
def test_gazetteer_with_evidence(text, value):
    assert ("name", value) in kinds(D5, text)


@pytest.mark.parametrize("text", ["Sharma reviewed the chart", "Grace period ends Friday", "abhinav for x"])
def test_gazetteer_without_evidence(text):
    assert kinds(D5, text) == []


@pytest.mark.parametrize("text,value", [
    ("Records for Jane Roe, DOB 03/04/1950", "Jane Roe"),           # surname not on any list
    ("Records for Jane Roe", "Jane Roe"),
    ("Records for JANE ROE, MRN 12345", "JANE ROE"),
    ("Records for Jane O'Neil-Diaz, DOB 03/04/1950", "Jane O'Neil-Diaz"),
    ("Records for Jane Fox.", "Jane Fox"),                          # common word, but the phrase ends
    ("Records for Jane Smith", "Jane Smith"),                       # common word that is also a surname
])
def test_gazetteer_takes_the_word_after_a_first_name(text, value):
    assert ("name", value) in kinds(D5, text)


@pytest.mark.parametrize("text,value", [
    ("Records for Jane Metformin 500 mg", "Jane"),                  # allowlisted term
    ("Records for Jane mentioned pain", "Jane"),                    # not capitalised
    ("Records for Jane Presented with pain", "Jane"),               # common word mid-sentence
])
def test_gazetteer_leaves_the_next_word_alone(text, value):
    assert ("name", value) in kinds(D5, text)


def test_unlisted_surname_is_redacted_end_to_end(redactor):
    out = redactor.session().redact("Records for Jane Roe, DOB 03/04/1950, Ph: 555-201-3344")
    assert "Roe" not in out and "Jane" not in out


@pytest.mark.parametrize("text", ["Summarise", "Translate", "Review"])
def test_spacy_lone_word_is_not_a_name(redactor, text):
    assert kinds(NamesNerDetector(), text) == []


def test_spacy_lone_listed_name_still_counts(redactor):
    assert kinds(NamesNerDetector(), "Gonzalez") == [("name", "Gonzalez")]


def test_an_allowed_phrase_is_kept_but_its_words_still_count_as_names(redactor):
    from model_router.tests.conftest import redact
    assert redact(redactor, "T9 | Quick View | Take demo") == "T9 | Quick View | Take demo"
