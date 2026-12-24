"""The retrieval bot's JSON: bot_format.json templates filled with one patient's answer."""
from types import SimpleNamespace as Doc

import pytest

from inclusion_api.bot_format import BotFormatError, fill

VISIT = Doc(document_type="Visit Notes", tabs=["Visit Notes"], category="Visit notes", subtypes=["Progress Note", "ED"],
            exclude_keywords=["Consent"], special_instructions=None)
IMAGING = Doc(document_type="Imaging Reports", tabs=["Imaging Reports"], category="Reports", subtypes=["Mammogram"],
              exclude_keywords=["Order", "Consent"], special_instructions="Most recent 1 only")
LAB = Doc(document_type="Lab Reports", tabs=["Lab Reports"], category="Reports", subtypes=[],
          exclude_keywords=["Order"], special_instructions=None)


def test_placeholders_fill_lists_by_category_and_leave_the_rest():
    template = {"ID": "", "password": "", "chase_id": "{chase_id}", "url": "https://example.test/",
                "Notes": ["{subtypes:Visit notes}"], "Reports": ["{tabs:REPORTS}"], "All": ["{tabs}"],
                "Keywords": ["{exclude_keywords:Reports}"], "Mixed": ["fixed", "{subtypes}"],
                "Special": ["{special_instructions}"], "Range": {"From Date": "{dos_from}"}, "n": 3}
    out = fill(template, {"chase_id": "C1", "dos_from": "01/02/2026"}, [VISIT, IMAGING, LAB], "x/bot_format.json")
    assert out == {"ID": "", "password": "", "chase_id": "C1", "url": "https://example.test/",
                   "Notes": ["Progress Note", "ED"], "Reports": ["Imaging Reports", "Lab Reports"],
                   "All": ["Visit Notes", "Imaging Reports", "Lab Reports"], "Keywords": ["Order", "Consent"],
                   "Mixed": ["fixed", "Progress Note", "ED", "Mammogram"],
                   "Special": ["Imaging Reports: Most recent 1 only"], "Range": {"From Date": "01/02/2026"}, "n": 3}


def test_an_unknown_placeholder_names_the_file():
    with pytest.raises(BotFormatError, match="x/bot_format.json: unknown placeholder {password}"):
        fill({"password": "{password}"}, {}, [], "x/bot_format.json")

