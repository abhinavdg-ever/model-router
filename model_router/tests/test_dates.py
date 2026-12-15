from datetime import date

import pytest

from model_router.redaction.dates import find_dates

D = date(1980, 3, 14)


@pytest.mark.parametrize("text", ["1980-03-14", "1980/03/14", "14/03/1980", "03/14/1980", "14-03-80", "3.14.1980",
                                  "14 Mar 1980", "14-Mar-80", "Mar 14, 1980", "March 14 1980", "14th March 1980",
                                  "March 14th, 1980", "14 of March 1980", "19800314", "Sept 14, 1980".replace("Sept", "Mar")])
def test_formats(text):
    found = find_dates(f"x {text} y")
    assert len(found) == 1 and D in found[0].candidates
    assert f"x {text} y"[found[0].start:found[0].end] == text


def test_ambiguous_day_month_gives_both():
    (m,) = find_dates("03/04/1980")
    assert m.candidates == {date(1980, 3, 4), date(1980, 4, 3)}


def test_two_digit_year_gives_both_centuries():
    (m,) = find_dates("14-Mar-80")
    assert m.candidates == {date(1980, 3, 14), date(2080, 3, 14)}


@pytest.mark.parametrize("text", ["May 3", "4548-4", "12742400", "1274 2400", "13/13/2020", "Age 62", "03/1980"])
def test_not_dates(text):
    assert find_dates(text) == []


def test_several_dates_in_order():
    found = find_dates("seen 2026-11-02, born 14/03/1980")
    assert [f.start for f in found] == sorted(f.start for f in found) and len(found) == 2
