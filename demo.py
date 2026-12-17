"""Try model_router from outside the package.

    python demo.py                                  # offline: redaction only, nothing is sent
    python demo.py --live                           # + real calls (uses model_router/router_config.json)
    python demo.py --live --gpt gpt-4o --claude claude-haiku-4-5
    python demo.py --text "Records for Abhinav - Ph: 8105674887" --phi '{"firstname": "Abhinav"}'

Every example below is synthetic. Copy the calls into your own code.
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from typing import Literal

from pydantic import BaseModel

from model_router import Doc, KnownPHI, router_detect, router_run
from model_router.common.envfile import load_env_file


# ---- response models (examples: change the fields to fit your workflow)

class DocumentSpec(BaseModel):
    type: str                                    # "Laboratory report", "Discharge summary"
    loinc: str | None = None
    resource: Literal["DocumentReference", "Observation", "DiagnosticReport"]
    date_from: date | None = None
    date_to: date | None = None
    reason: str


class RecordRequest(BaseModel):
    """Records to fetch for one patient."""
    patient_ref: str                             # a placeholder such as "[NAME_1]"
    contact_ref: str | None = None               # a placeholder such as "[PHONE_1]"
    documents: list[DocumentSpec]


class PhiMention(BaseModel):
    placeholder: str
    whose: Literal["patient", "relative", "clinician", "unknown"]
    context: str


class PhiPresence(BaseModel):
    """Whether the attached document contains a date of birth, and whose."""
    has_dob: bool
    mentions: list[PhiMention]


SOP = ("Record retrieval SOP: for 'all records' requests, fetch laboratory reports (DiagnosticReport), "
       "discharge summaries and progress notes (DocumentReference) with their LOINC document codes.")
DISCHARGE = ("SMITH, JOHN (MRN 48213) DOB 14-Mar-1980. Admitted 2026-10-02 under Dr. Mehta for DKA. "
             "Wife Anita at 98450 12345.")


def show(title: str, data: object) -> None:
    print(f"\n=== {title}")
    print(data if isinstance(data, str) else json.dumps(data, indent=2, default=str))


def offline(text: str | None, phi_json: str | None) -> None:
    """router_detect: local only, no model call, free."""
    samples = [(text, phi_json)] if text else [
        ("Get all Medical records for Abhinav - Ph: 8105674887", None),
        ("Patient: Maria J. Gonzalez DOB: 03/14/1980 MRN: 0012742400", None),
        (DISCHARGE, '{"firstname": "John", "lastname": "Smith", "dob": "1980-03-14", "mrn": "0048213"}'),
        ("Metformin 500 mg, LOINC 4548-4, CPT 83036, GSD measure", None),
    ]
    for note, phi in samples:
        known = KnownPHI.from_request(json.loads(phi)) if phi else None
        d = router_detect(note, known)
        show("redact (offline)", {"input": note, "sent": d.text, "counts": d.counts})


def live(gpt: str, claude: str) -> None:
    # 1. the smallest call: plain text, no patient data
    res = router_run(
        gpt,
        system="You are a clinical coding assistant.",
        user="Which LOINC code is HbA1c?",
    )
    print(f"\n=== 1. plain text ({gpt})")
    print(res.ok)                 # True
    print(res.text)               # 4548-4
    print(res.usage.total_tokens) # e.g. 38
    print(res.cost.usd)           # e.g. 0.00012
    print(res.redaction.counts)   # {}  (nothing to remove)

    # 2. structured answer from a service note; SOP in documents (not redacted, cached)
    res = router_run(gpt, system="Turn the service note into a list of records to fetch. Follow the SOP.",
                     user="Get all Medical records for Abhinav - Ph: 8105674887",
                     documents=[Doc(title="Record retrieval SOP", content=SOP)],
                     response_model=RecordRequest)
    show(f"2. structured RecordRequest ({gpt})", res.to_dict())
    show("   found_phi() - real values, this machine only", res.found_phi())

    # 3. a patient file in attachments (always redacted), Claude, typed answer
    res = router_run(claude, system="Answer questions about the attached document.",
                     user="In this document, tell me if there is a DOB and whose it is.",
                     attachments=[Doc(title="upload.txt", content="Name: John Smith DOB: 14/03/1980 Admitted "
                                      "2026-10-02 under Dr. Mehta. Email jsmith@example.com")],
                     response_model=PhiPresence)
    show(f"3. structured PhiPresence ({claude})", res.parsed.model_dump() if res.ok else res.to_dict())
    print("   sent:", res.redaction.sent[-1]["content"] if res.redaction.sent else "(nothing)")

    # 4. request details as KnownPHI, real names put back locally
    res = router_run(claude, system="Summarise clinical documents for a care coordinator.",
                     user="Summarise this discharge summary in 3 bullets.",
                     attachments=[Doc(title="discharge.txt", content=DISCHARGE)],
                     phi=KnownPHI.from_request({"firstname": "John", "lastname": "Smith", "dob": "1980-03-14",
                                                "mrn": "0048213"}),
                     restore_phi=True, max_tokens=300)
    show(f"4. summary with restore_phi ({claude})", res.text if res.ok else res.to_dict())
    print("   what Azure saw:", res.redaction.sent[-1]["content"] if res.redaction.sent else "(nothing)")
    print(f"   tokens {res.usage.total_tokens}, cost {res.cost.usd}, {res.latency_ms} ms")


def main() -> None:
    load_env_file()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--live", action="store_true", help="also call the models (needs router_config.json)")
    p.add_argument("--gpt", default="gpt-4o", help="GPT deployment name")
    p.add_argument("--claude", default="claude-haiku-4-5", help="Claude deployment name")
    p.add_argument("--text", help="redact this text instead of the samples")
    p.add_argument("--phi", help="request details as JSON, e.g. '{\"firstname\": \"Abhinav\"}'")
    args = p.parse_args()
    offline(args.text, args.phi)
    if args.live:
        live(args.gpt, args.claude)


if __name__ == "__main__":
    main()
