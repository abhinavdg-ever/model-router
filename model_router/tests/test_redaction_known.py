"""D1: request-detail PHI in every spelling, order and format."""
from datetime import date

import pytest

from model_router.common.schemas import KnownPHI
from model_router.redaction.detectors.known import KnownDetector

D1 = KnownDetector()


def found(text, **phi):
    return [text[s.start:s.end] for s in D1.detect(text, KnownPHI(**phi))]


@pytest.mark.parametrize("text", ["Abhinav", "ABHINAV KUMAR", "Kumar, Abhinav", "kumar abhinav", "A. Kumar",
                                  "Abhinav K. Kumar"])
def test_name_variants(text):
    assert found(f"Note: {text} seen.", first_name="Abhinav", given_name="Kumar") == [text]


def test_misspelling_not_matched():
    assert found("Abhinv seen", first_name="Abhinav") == []


def test_parts_inside_words_not_matched():
    assert found("Raoul and Kumaran", first_name="Rao", last_name="Kumar") == []


def test_honorifics_and_suffixes_stripped():
    spans = found("Dr. Smith Jr reviewed", first_name="Dr. John", last_name="Smith Jr")
    assert spans == ["Smith"]


def test_common_word_parts_only_title_or_upper():
    assert found("We will call. Will Smith called. WILL came.", first_name="Will") == ["Will", "WILL"]


def test_other_names_are_separate_people():
    spans = D1.detect("Anita and John", KnownPHI(first_name="John", other_names=["Anita Rao"]))
    assert {s.key for s in spans} == {"name:p0", "name:p1"}


@pytest.mark.parametrize("text", ["14/03/1980", "03/14/1980", "March 14, 1980", "14-Mar-80", "1980-03-14",
                                  "19800314"])
def test_dob_any_format(text):
    assert found(f"DOB {text}.", dob=date(1980, 3, 14)) == [text]


def test_other_dates_kept():
    assert found("Admitted 2026-10-02", dob=date(1980, 3, 14)) == []


@pytest.mark.parametrize("text", ["+91 81056 74887", "081056-74887", "(810) 567-4887", "810.567.4887",
                                  "+1 810 567 4887", "8105674887"])
def test_phone_variants(text):
    assert found(f"call {text} now", phone="8105674887") == [text]


def test_phone_part_not_matched():
    assert found("code 810567 and 81056748871", phone="8105674887") == []


@pytest.mark.parametrize("text", ["48213", "0048213", "00-48213", "4821-3"])
def test_mrn_variants(text):
    assert found(f"MRN {text}.", mrn="0048213") == [text]


def test_mrn_different_number_kept():
    assert found("ref 4821 and 482130", mrn="0048213") == []


def test_email_and_other_exact():
    assert found("mail A.K@Example.com or x", email="a.k@example.com") == ["A.K@Example.com"]
    assert found("policy POL-778 ok", other=["pol-778"]) == ["POL-778"]


def test_empty_phi_finds_nothing():
    assert D1.detect("Abhinav 8105674887", None) == [] and D1.detect("Abhinav", KnownPHI()) == []
