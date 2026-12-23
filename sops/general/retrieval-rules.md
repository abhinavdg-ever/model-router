# Retrieval SOP: general rules (every EHR)

Applies to every request, before the EHR's own SOP. Where the EHR SOP says more about a point, it wins.

## 1. Request scope

1.1 "All medical records", "all records", "complete medical record" or "entire medical record": include every
clinical document type in section 4 for the dates in section 2. Exclude only what section 5 excludes.

1.2 A request that names a HEDIS measure (TRC, CBP, BPD, GSD): include the document types that measure needs
(section 3), plus progress notes for the same dates. Exclude other types unless the note asks for them.

1.3 Any other request: include the document types the service note names, and nothing else.

1.4 Special instructions for a patient narrow or widen that patient's request; they win over sections 1.1 to 1.3.

## 2. Dates of service

2.1 A request date range, when given, is the range for every included type. It wins over the wording of the
note, such as "YTD".

2.2 Without a request date range, a range in the service note is the range. "YTD", "year to date", "to date",
"through present" or "current": it ends today. Otherwise it ends on 31 December of the last year the note names.

2.3 A year alone ("2025 records") is 1 January to 31 December of that year.

2.4 The patient's dates of service are the visits the requester knows of. With an "all records" request over a
range, they are inside that range and do not narrow it. When the note asks for specific visits or dates of
service, give those dates as separate dates, never as a range.

2.5 A measure named in the note also has a measurement year: 1 January to 31 December of that measure's year,
not after today. Measure evidence (section 3) is taken from the measurement year.

2.6 Documents dated outside the range are excluded, reason "outside the dates of service".

## 3. Measures

| Measure | Required document types |
|---|---|
| TRC (Transitions of Care) | Admission notes, discharge summary, discharge instructions, medication reconciliation, progress notes |
| GSD (Glycemic Status) | Laboratory reports with HbA1c or GMI results |
| CBP (Controlling High Blood Pressure) | Blood pressure readings (vitals), progress notes |
| BPD (Blood Pressure Control for Diabetes) | Blood pressure readings (vitals), progress notes |

3.1 When a required type is not in the record, say so in needs_review: "No discharge summary in the record",
"No HbA1c or GMI result found", and so on.

3.2 When the note says to send all progress notes if required items are missing, include progress notes for the
whole range and list the missing items in needs_review.

## 4. Clinical document types and LOINC codes

| Document type | LOINC |
|---|---|
| Progress note (office, telehealth, clinic, follow-up visit) | 11506-3 |
| History and physical | 34117-2 |
| Admission note | 83805-2 |
| Hospital admission history and physical | 47039-3 |
| Discharge summary | 18842-5 |
| Hospital discharge instructions | 8653-8 |
| Hospital discharge medications | 10183-2 |
| Medication history / medication list | 10160-0 |
| Medication summary | 56445-0 |
| Consult note | 11488-4 |
| Referral note | 57133-1 |
| Emergency department note (physician) | 28568-4 |
| Emergency department note (nurse) | 57053-1 |
| Emergency department note | 34111-5 |
| Outpatient note | 34108-1 |
| Nursing narrative note | 28623-7 |
| Transfer summary | 18761-7 |
| Procedure note | 28570-0 |
| Surgical operation note | 11504-8 |
| Laboratory report | 11502-2 |
| Diagnostic imaging study | 18748-4 |
| Patient education note | 34895-3 |
| Wound care progress note | 89821-3 |

Results recorded as values rather than documents:

| Result | LOINC |
|---|---|
| Hemoglobin A1c | 4548-4, 17856-6, 4549-2, 17855-8 |
| Glucose management indicator (GMI) | 97506-0 |
| Blood pressure panel, systolic, diastolic | 85354-9, 8480-6, 8462-4 |

4.1 The demographic or biographical sheet (the patient's face sheet) is always included.

## 5. Always excluded

5.1 Billing statements, invoices, claims, payment and insurance correspondence.

5.2 Records-request correspondence: request letters, fax cover sheets, transmittals, authorizations and
release-of-information forms.

5.3 Blank pages and duplicates of a document already included.

5.4 Documents of another patient. Anything with a different patient's name or date of birth goes to needs_review.

## 6. When the SOPs do not settle it

Ask in needs_review, in one short question. Never assume a date range, a measure or a document type the note
does not give.
