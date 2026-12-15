# Model Router: Overview and Usage Guide

How the model router works, in plain words.

## Part 1 · Basics

What the router is, and the words this guide uses.

### Overview

router_run() is one Python function. It takes your question, removes
patient identifiers on your machine, asks a GPT or Claude model on
Azure, and returns a checked answer.

- **Private:** name, DOB, phone, MRN, email and SSN never leave your
  machine.

- **Safe:** it never crashes your code. Problems come back in
  result.error.

- **Typed:** the answer comes back in the Pydantic shape you ask for.

### The big picture

<img src="./media/image1.png" style="width:6in;height:4.44643in"
alt="model_router · 4 layers, one boundary" />

model_router · 4 layers, one boundary

Only redacted text goes to Azure. Real values stay on your machine and
come back to you through found_phi().

### Words you will see

| Word              | What it means here                                                                                                                                                                    |
|-------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| PHI               | Protected health information: anything that identifies a patient                                                                                                                      |
| Redaction         | Replacing PHI with labels before text leaves your machine                                                                                                                             |
| Placeholder       | The label that replaces a value, such as \[NAME_1\] or \[DOB_1\]. The type is in the name, so the model still knows what kind of thing was there                                      |
| Vault             | The locked drawer: a private list matching each placeholder to its real value. It lives only in memory and only for one call                                                          |
| Detector          | One checker that looks for PHI in its own way, for example by regex or by name lists                                                                                                  |
| Span              | "Characters 28 to 35 look like a name." What a detector reports                                                                                                                       |
| Leak check        | A second look after redaction to confirm no known value slipped through                                                                                                               |
| Fail closed       | If anything about redaction goes wrong, send nothing at all                                                                                                                           |
| KnownPHI          | Patient identifiers from the request details: first name, given name, DOB, MRN, phone, email. Every field is optional. Whatever is present is always caught, in any spelling or order |
| Documents         | Reference material such as SOPs. Not redacted, because it has no patient data                                                                                                         |
| Attachments       | Patient files or record text. Always redacted                                                                                                                                         |
| Deployment        | A model you have set up on your Azure resource, called by name, such as gpt-4o                                                                                                        |
| Pydantic model    | A Python class that describes the exact shape of the answer you want                                                                                                                  |
| Structured output | Asking the model to reply in that exact shape, then checking it                                                                                                                       |
| Tokens            | The units models count text in. You pay per token                                                                                                                                     |

## Part 2 · How it works inside

How a request moves through the 4 layers, and how redaction decides what
to remove.

### One request, step by step

Here is what happens to the note Get all Medical records for Abhinav -
Ph: 8105674887.

1.  **You call** router_run("gpt-4o", system=..., user=note,
    documents=\[sop\], response_model=RecordRequest).

2.  **The prompt is assembled.** Your instructions and the SOP go first,
    because that part is the same every time and can be cached, which is
    cheaper. The note goes last.

3.  **The checkers read the note.** One spots Ph: 8105674887 as a phone
    number. Another spots Abhinav as a name, because it is on a
    first-name list, follows "records for", and sits next to a phone
    number.

4.  **Labels go in.** The note becomes Get all Medical records for
    \[NAME_1\] - Ph: \[PHONE_1\]. The vault notes \[NAME_1\] = Abhinav
    and \[PHONE_1\] = 8105674887.

5.  **Safety net.** The router checks the new text once more. If any
    known value were still there, it would stop here and send nothing.

6.  **The model is called** on Azure. gpt-\* names go to the OpenAI
    endpoint, claude-\* names go to the Claude endpoint. Busy or flaky
    responses are retried automatically.

7.  **The answer is checked** against RecordRequest. If it does not fit,
    the router asks the model once more and shows it what was wrong.

8.  **You get the result.** result.parsed is a ready-to-use
    RecordRequest, with patient_ref="\[NAME_1\]" and a list of documents
    to fetch.

9.  **You look up the real values** with result.found_phi(), which
    returns {"name": \["Abhinav"\], "phone": \["8105674887"\]}. You use
    them to search your EHR. They never went to Azure.

### Kinds of requests and which layer handles them

Every request goes through the same 4 layers. What changes is which
inputs you pass and which checkers find something.

| Layer                 | Job                                                                               | Lives in                                      |
|-----------------------|-----------------------------------------------------------------------------------|-----------------------------------------------|
| 1\. Prompt            | Puts instructions, SOPs, history, attachments and the question in the right order | prompt.py                                     |
| 2\. Redaction         | Finds PHI with 5 checkers, swaps in placeholders, double-checks, or stops         | redaction/                                    |
| 3\. Provider          | Talks to Azure OpenAI or Claude, retries, counts tokens and cost                  | providers/, common/http.py, common/pricing.py |
| 4\. Structured answer | Turns the reply into your Pydantic object, asks once more if it does not fit      | structured.py                                 |

The 5 checkers in layer 2: **D1** known PHI you passed in · **D2**
labels and patterns (DOB:, MRN:, Ph:, Dr., email, SSN) · **D3** Phileas
· **D4** spaCy name finder · **D5** name lists with context.

#### The request types

| \#  | Kind                         | Example request                                                              | What you pass                                                                            | Who catches the PHI                                                              | What comes back                                                        |
|-----|------------------------------|------------------------------------------------------------------------------|------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------|------------------------------------------------------------------------|
| 1   | Fetch records from a note    | Get all Medical records for Abhinav - Ph: 8105674887                         | user, documents=\[retrieval SOP\], response_model=RecordRequest                          | D2: phone. D5: Abhinav                                                           | List of documents to fetch, with patient_ref="\[NAME_1\]"              |
| 2   | Ask about PHI in a file      | In this document, tell me if there is a DOB + file text                      | user, attachments=\[file\], response_model=PhiPresence                                   | D2: DOB: 14/03/1980. D4: names in the file                                       | has_dob=True, where it is. Real DOB via found_phi()                    |
| 3   | Coding question, no patient  | Which LOINC code is HbA1c?                                                   | user only                                                                                | Nobody: nothing to remove                                                        | Plain text 4548-4                                                      |
| 4   | Summarise a patient document | Summarise this discharge summary in 5 bullets + summary text                 | user, attachments=\[summary\], phi=KnownPHI.from_request(details)                        | D1: every form of the patient's name, DOB, MRN. D2: Dr. Mehta. D4: other names   | Text with placeholders, or real names if restore_phi=True              |
| 5   | Measure gap check            | Does this member meet GSD for 2025? List what is missing + record extract    | documents=\[GSD measure spec\], attachments=\[extract\], phi=..., response_model=GapPlan | D1 + D2 in the extract. The spec is not touched                                  | GapPlan with missing records and LOINC codes                           |
| 6   | Pull fields out of a note    | Extract every lab result with value, unit and date + note                    | attachments=\[note\], response_model=LabList                                             | D1, D2, D3 as needed. Service dates kept                                         | LabList of typed rows                                                  |
| 7   | Follow-up question           | And what about his eye exam? after an earlier turn                           | history=\[...\], user                                                                    | Same vault for history and the new question, so \[NAME_1\] means the same person | Answer that continues the conversation                                 |
| 8   | Draft a letter               | Write a reminder letter to Mrs. Priya Nair, DOB 1975-07-02, for her eye exam | user, restore_phi=True                                                                   | D2: Mrs. Priya Nair (title), DOB 1975-07-02 (label)                              | Letter written with \[NAME_1\], and real name put back on your machine |

#### Three requests traced through the layers

**Type 1: Get all Medical records for Abhinav - Ph: 8105674887**

| Layer      | What happens                                                                                                                                                                                                                     |
|------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Prompt     | System + retrieval SOP (cached prefix), then the note                                                                                                                                                                            |
| Redaction  | D2 finds 8105674887 after Ph:. D4 spaCy may miss the single first name. D5 finds Abhinav: on the first-name list, after "records for", 6 characters from a phone. Sent: Get all Medical records for \[NAME_1\] - Ph: \[PHONE_1\] |
| Provider   | gpt-4o, so /openai/v1/chat/completions with a strict JSON schema                                                                                                                                                                 |
| Structured | Reply validated as RecordRequest. You call found_phi() to search the EHR                                                                                                                                                         |

**Type 4: summarise a discharge summary, with
KnownPHI(first_name="John", last_name="Smith", dob=1980-03-14,
mrn="0048213")**

Attachment text: SMITH, JOHN (MRN 48213) DOB 14-Mar-1980. Admitted
2026-10-02 under Dr. Mehta. Wife Anita at 98450 12345.

| Layer      | What happens                                                                                                                                                                                                                                                                                                                                 |
|------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Prompt     | System, then the attachment wrapped as \<attachment\>, then Summarise in 5 bullets                                                                                                                                                                                                                                                           |
| Redaction  | D1: SMITH, JOHN (reversed order), 48213 (leading zeros ignored), 14-Mar-1980 (DOB in another format). D2: Dr. Mehta (title), 98450 12345 (phone). D4: Anita (spaCy person). 2026-10-02 kept, as it is not the DOB. Sent: \[NAME_1\] (MRN \[MRN_1\]) DOB \[DOB_1\]. Admitted 2026-10-02 under Dr. \[NAME_2\]. Wife \[NAME_3\] at \[PHONE_1\]. |
| Provider   | claude-sonnet-4-5, so /anthropic/v1/messages, plain text                                                                                                                                                                                                                                                                                     |
| Structured | None, so result.text holds the bullets with placeholders                                                                                                                                                                                                                                                                                     |

**Type 3: Which LOINC code is HbA1c?**

| Layer      | What happens                                                                                             |
|------------|----------------------------------------------------------------------------------------------------------|
| Prompt     | System + question                                                                                        |
| Redaction  | All 5 checkers run and find nothing. LOINC, HbA1c are on the allowlist. Text sent as is; counts is empty |
| Provider   | Any model                                                                                                |
| Structured | None, so result.text is 4548-4                                                                           |

### How redaction works, simply

Five checkers read the same text, and each marks what it thinks is PHI.
A referee decides which marks win, and the winners are swapped for
placeholders. A final check confirms nothing slipped through.

| Checker                | How it looks                                                                                                       | Good at                               | Example it catches                                                          |
|------------------------|--------------------------------------------------------------------------------------------------------------------|---------------------------------------|-----------------------------------------------------------------------------|
| D1 Known PHI           | Matches the identifiers in the request details (whichever are present), in every common spelling, order and format | The patient, every time               | GONZALEZ, MARIA, 14-Mar-1980 for DOB 1980-03-14, 1274 2400 for MRN 12742400 |
| D2 Labels and patterns | Regex that keys on labels and shapes                                                                               | Anything labelled, plus email and SSN | DOB: 03/14/1980, UHID: HYD-0048213, Dr. Rao, a@b.com, 123-45-6789           |
| D3 Phileas             | Phileas's pattern filters (you already use it)                                                                     | Phones, emails, IDs in odd formats    | +91-81056-74887                                                             |
| D4 spaCy name finder   | A small language model that spots person names                                                                     | Names in normal sentences             | spoke with her daughter Anita                                               |
| D5 Name lists          | Looks up first and last names, but only with a clue nearby                                                         | Short notes and single first names    | records for Abhinav - Ph: ...                                               |

**The only model involved** is spaCy's small English model
(en_core_web_sm, about 12 MB, CPU only). It is used just for D4.
Everything else is matching and lookups. Nothing in redaction calls an
LLM or the internet.

**Who wins when checkers disagree.** Stronger evidence wins: D1 beats
D2, which beats D3, which beats D5, which beats D4. Bigger matches beat
smaller ones. Next-door pieces of one name are joined, so Maria J.
Gonzalez becomes one \[NAME_1\], not three.

**Same thing, same label.** In one call, every mention of a person gets
the same placeholder, across the question, attachments and history. The
model can still tell that "he" in the attachment and the patient in the
question are the same person.

**Request details.** Each request carries optional patient fields such
as firstname and givenname. D1 matches every name part on its own and in
any order. With firstname=Abhinav, givenname=Kumar, it catches Abhinav,
Abhinav Kumar, KUMAR, ABHINAV and A. Kumar anywhere in the note or
attachments. A missing field is skipped, and the other checkers still
run.

**What is kept on purpose:** service dates, ages, ZIP codes, addresses,
LOINC / CPT / ICD / NPI codes, and drug names. Models need these to do
the work.

**The safety net.** After the swap, D1 runs again on the new text. It
also looks for known MRNs and phones with all spaces and dashes removed.
If anything is found, or anything crashed, the call stops with
kind=redaction, and nothing is sent.

**Known gaps.** A lowercase or unusual name with no clue nearby can slip
past. To close that gap, pass relatives' names in KnownPHI when you have
them.

### Redaction methodology

Redaction runs in 8 fixed steps on every part of the call that is
redacted: the user message, attachments and history. The original text
is never edited until step 6. Everything before that only records
positions.

#### The 8 steps

1.  **Prepare.** Normalise a copy of the text for matching (Unicode
    NFKC, unified dashes and quotes) while keeping a map back to the
    original positions. Build the D1 matchers from the request details:
    name parts and their combinations, the DOB in every date format, the
    phone as its last 10 digits, and the MRN without zeros or dashes.

2.  **Detect.** Run the 5 checkers independently on the same text. Each
    returns spans: start, end, kind (name, dob, phone, mrn, email, ssn),
    source checker and priority. No checker sees another's results.

3.  **Resolve.** Sort all spans by priority (D1 100, D2 80, D3 60, D5
    50, D4 40), then by length. Accept a span only if it does not
    overlap one already accepted.

4.  **Merge.** Join neighbouring name spans of the same person when only
    spaces, a comma or an initial separate them, so Abhinav K. Kumar is
    one span.

5.  **Label.** Ask the vault for each span's placeholder. The same value
    gets the same label everywhere in the call. Labels are numbered by
    first appearance: \[NAME_1\], \[NAME_2\].

6.  **Replace.** Swap spans for labels from the end of the text to the
    start, so earlier positions stay valid. Labels such as DOB: and
    titles such as Dr. stay in place.

7.  **Verify.** Run D1 again on the redacted text. Then strip spaces,
    dashes and brackets and search for each known MRN and phone. Any
    hit, or any error in steps 1–7, stops the call with kind=redaction,
    and nothing is sent.

8.  **Report.** Record counts by kind and the exact text sent. The vault
    stays private in memory and is used only by found_phi() and
    restore_phi.

#### How each checker decides

| Checker                | Input           | Method                                                                                                                                                                 | Decision rule                                                                                                                           |
|------------------------|-----------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------|
| D1 Known PHI           | Request details | Exact match after normalising: case, spacing, punctuation, leading zeros, date format, phone digits                                                                    | Any match is PHI                                                                                                                        |
| D2 Labels and patterns | The text alone  | Precompiled regex for labels (DOB, MRN, UHID, Ph, Patient:), titles (Dr., Mrs., Shri), email, SSN, Aadhaar and phone shapes; a date parser for values after DOB labels | Labelled value or exact pattern shape is PHI; the label itself is kept                                                                  |
| D3 Phileas             | The text alone  | Phileas filters for phone, email, SSN and identifiers; its dates, ages and ZIP codes are ignored                                                                       | Phileas span is PHI                                                                                                                     |
| D4 spaCy               | The text alone  | en_core_web_sm named-entity recognition, PERSON only                                                                                                                   | Kept only if it passes filters: no digits, not a short all-caps acronym, not on the medical allowlist                                   |
| D5 Name lists          | The text alone  | Capitalised word found in first- or last-name lists and not a common English word                                                                                      | Kept only with a clue: another name word next to it, a context word before it (for, patient, son of), or other PHI within 40 characters |

#### The five checkers in detail

Each checker works alone and only reports positions. The referee in step
3 decides which reports win.

##### D1: Known PHI (priority 100)

D1 finds the identifiers the request details gave, in any form they take
in the text. It is the most reliable checker, because it knows what it
is looking for.

How it works:

1.  **Names.** Titles and suffixes are removed (Mr, Dr, Jr, Sr, II). The
    name fields are split into parts. D1 searches for each part as a
    whole word, ignoring case, and for every combination in any order,
    with optional commas, extra spaces and middle initials. Parts that
    are also common English words (Will, May, Grace, Rose, King) match
    only when capitalised. All forms map to the same \[NAME_1\].

2.  **DOB.** A date finder reads every date in the text, in any of these
    shapes: 1980-03-14, 14/03/1980, 03/14/1980, 14-03-80, 14 Mar 1980,
    March 14, 1980, 14th March 1980, 19800314. Each date is parsed.
    Ambiguous ones such as 03/04/1980 are tried both ways. A date equal
    to the DOB becomes \[DOB_1\]. Other dates are left alone.

3.  **Phone.** The known phone is reduced to its last 10 digits. D1
    matches those digits with any spaces, dashes, dots or brackets
    between them, and with an optional +91, +1 or 0 in front.

4.  **MRN.** The known MRN is uppercased, with dashes, spaces and
    leading zeros removed. D1 matches it with or without those.

5.  **Email.** An exact match, ignoring case.

| Request details                    | Caught in the text                               | Left alone                  |
|------------------------------------|--------------------------------------------------|-----------------------------|
| firstname Abhinav, givenname Kumar | Abhinav, ABHINAV KUMAR, Kumar, Abhinav, A. Kumar | Abhinv (misspelt)           |
| dob 1980-03-14                     | 14/03/1980, March 14, 1980, 14-Mar-80            | 2026-10-02 (another date)   |
| phone 8105674887                   | +91 81056 74887, 081056-74887, (810) 567-4887    | 810567 (part of the number) |
| mrn 0048213                        | 48213, 0048213, 00-48213                         | 4821 (different number)     |

##### D2: Labels and patterns (priority 80)

D2 finds PHI by its label or its shape, with no request details needed.
It keeps the label and replaces only the value, so the model still knows
what the value was.

How it works:

1.  **Labelled DOB.** DOB, D.O.B., Date of Birth, Birth date or born
    (on) followed by a date within a few characters. The date becomes
    \[DOB_n\].

2.  **Labelled MRN and IDs.** MRN, Medical Record No, Patient ID, Member
    ID, Subscriber ID, UHID, IP No, Reg No, followed by a value of 3+
    characters that contains a digit. More labels can be added in
    config.

3.  **Labelled names.** Patient:, Pt:, Name:, Member:, Guardian:,
    Mother:, Father:, Spouse:, NOK:, Emergency contact: (the colon or
    dash is required), then 1–4 capitalised words on the same line. The
    capture stops at words such as DOB, MRN, Age, Sex, Phone.

4.  **Titles.** Mr, Mrs, Ms, Miss, Dr, Prof, Shri, Smt, Kumari, then 1–2
    capitalised words.

5.  **Phones.** Any number shape with 10–13 digits, with or without +91
    and separators. After Ph, Tel, Mobile, Mob, Cell or Contact No, 7+
    digits are enough.

6.  **Email, SSN, Aadhaar.** name@domain, 123-45-6789, 1234 5678 9012.

7.  **Custom patterns.** Your own regex per kind in config, for example
    an in-house MRN format.

| Text                                          | Sent                                    |
|-----------------------------------------------|-----------------------------------------|
| DOB: 02/07/1975                               | DOB: \[DOB_1\]                          |
| UHID: HYD-0048213                             | UHID: \[MRN_1\]                         |
| Patient: Priya Nair Age 49                    | Patient: \[NAME_1\] Age 49              |
| Seen by Dr. Rao                               | Seen by Dr. \[NAME_1\]                  |
| Mob 98450 12345, a.k@example.com, 123-45-6789 | Mob \[PHONE_1\], \[EMAIL_1\], \[SSN_1\] |
| HbA1c 7.9 on 2026-10-02, LOINC 4548-4         | unchanged                               |

##### D3: Phileas (priority 60)

Phileas is the open-source PHI filter you already use. It acts as a
second opinion for phones, emails, SSNs and identifiers in unusual
formats that D2's patterns may not cover.

How it works:

1.  The text is passed to Phileas with a policy that turns on only
    phone, email, SSN and identifier filters. Its date, age, ZIP and
    address filters are ignored, so service dates and addresses are
    kept.

2.  The router takes Phileas's **positions and types**, never its
    rewritten text, and turns them into spans like every other checker.

3.  If Phileas is not installed, or returns no positions, D3 is skipped
    with a warning and D2 covers those kinds. With require_phileas:
    true, that becomes a redaction error instead.

| Text                              | Sent                                       |
|-----------------------------------|--------------------------------------------|
| +91-810-567-4887 ext 2            | \[PHONE_1\] ext 2                          |
| contact: abhinav\[at\]example.com | contact: \[EMAIL_1\] (if Phileas flags it) |

##### D4: spaCy name finder (priority 40)

D4 is the only machine-learning model. It finds person names in ordinary
sentences, where there is no label or title.

How it works:

1.  spaCy's small English model en_core_web_sm (about 12 MB, CPU) is
    loaded once per process. Parts of the pipeline that are not needed
    are switched off to save time.

2.  It tags named entities. Only PERSON entities are used.

3.  Each one must pass filters, or it is dropped: no digits; not a
    single word under 3 letters; not an all-caps word of 4 letters or
    fewer (GSD, HBA); not made only of allowlist words (drug, test and
    measure names).

4.  If name_engine is spacy_sm and the model cannot load, the call stops
    with kind=redaction. Detection is never silently weaker than
    configured.

| Text                                          | Sent                                               |
|-----------------------------------------------|----------------------------------------------------|
| Spoke with her daughter Anita about follow-up | Spoke with her daughter \[NAME_1\] about follow-up |
| Referred by Rahul Verma last week             | Referred by \[NAME_1\] last week                   |
| Started Lantus and Metformin                  | unchanged (allowlist)                              |
| spoke with anita                              | unchanged (lowercase is usually missed)            |

##### D5: Name lists (priority 50)

D5 catches short, free-text names that spaCy often misses, such as a
single first name in a service note. It is a lookup in word lists, not a
model.

How it works:

1.  Three lists are loaded once: first names and last names (US and
    Indian), plus the 5,000 most common English words.

2.  A word is a candidate if it is capitalised, has 2+ letters, is on a
    name list, and is not a common English word or an allowlist term.

3.  A candidate counts only with one piece of evidence: another
    candidate next to it (Abhinav Sharma); a context word before it
    (for, of, patient, member, records for, son of, named); or other PHI
    (phone, MRN, DOB, email) within 40 characters on the same line.

4.  Neighbouring candidates are merged into one name.

| Text                                                 | Sent                                 | Why                                |
|------------------------------------------------------|--------------------------------------|------------------------------------|
| Get all Medical records for Abhinav - Ph: 8105674887 | ... for \[NAME_1\] - Ph: \[PHONE_1\] | after records for, next to a phone |
| Call Sharma at 98450 12345                           | Call \[NAME_1\] at \[PHONE_1\]       | phone within 40 characters         |
| Sharma reviewed the chart                            | unchanged                            | no evidence nearby                 |
| Grace period ends Friday                             | unchanged                            | Grace is a common English word     |

#### Worked trace

Request details: {"firstname": "Abhinav", "givenname": "Kumar"}.

Text: Patient: Abhinav Kumar (DOB 14/03/1980), Ph: 8105674887. Seen by
Dr. Mehta on 2026-10-02 for HbA1c 7.9.

| Text found    | Checkers that flagged it              | Winner (step 3) | Result      |
|---------------|---------------------------------------|-----------------|-------------|
| Abhinav Kumar | D1, D2 (Patient:), D4, D5             | D1              | \[NAME_1\]  |
| 14/03/1980    | D2 (after DOB)                        | D2              | \[DOB_1\]   |
| 8105674887    | D2 (after Ph:), D3                    | D2              | \[PHONE_1\] |
| Mehta         | D2 (after Dr.), D4                    | D2              | \[NAME_2\]  |
| 2026-10-02    | Date parser only; not a DOB, no label | none            | kept        |
| HbA1c, 7.9    | none (allowlist, not PHI)             | none            | kept        |

Sent: Patient: \[NAME_1\] (DOB \[DOB_1\]), Ph: \[PHONE_1\]. Seen by Dr.
\[NAME_2\] on 2026-10-02 for HbA1c 7.9.

Step 7 then searches the sent text for Abhinav, Kumar and their
variants, finds none, and the call goes ahead.

## Part 3 · Folder structure

The package is one folder you copy into a project. Callers import only
from model_router. The main flow sits at the top level. Shared building
blocks (HTTP, auth, pricing, config, logging, shared types) live in
common/. Redaction and the provider adapters each have their own folder.

model_router/  
├── \_\_init\_\_.py  
├── \_\_main\_\_.py  
├── api.py  
├── router.py  
├── prompt.py  
├── structured.py  
├── common/ \# shared by every layer  
│ ├── config.py  
│ ├── schemas.py  
│ ├── http.py  
│ ├── auth.py  
│ ├── pricing.py  
│ └── logging.py  
├── redaction/  
│ ├── \_\_init\_\_.py  
│ ├── spans.py  
│ ├── vault.py  
│ ├── dates.py  
│ ├── leak.py  
│ ├── detectors/  
│ │ ├── base.py  
│ │ ├── known.py  
│ │ ├── context.py  
│ │ ├── phileas_det.py  
│ │ ├── names_ner.py  
│ │ └── gazetteer.py  
│ └── data/  
│ ├── first_names.txt  
│ ├── last_names.txt  
│ ├── common_words.txt  
│ └── allowlist.txt  
├── providers/  
│ ├── base.py  
│ ├── azure_openai.py  
│ └── azure_claude.py  
├── router_config.example.json  
├── requirements.txt  
└── tests/  
├── test_common.py  
├── test_redaction_known.py  
├── test_redaction_context.py  
├── test_redaction_pipeline.py  
├── test_dates.py  
├── test_structured.py  
├── test_router.py  
├── bench_redaction.py  
└── fixtures/notes/

| Path                               | Layer        | What it does                                                                                                                   |
|------------------------------------|--------------|--------------------------------------------------------------------------------------------------------------------------------|
| \_\_init\_\_.py                    | Entry        | Exports router_run, arouter_run, router_detect, ModelRouter, KnownPHI, Doc, Message, LLMResult                                 |
| \_\_main\_\_.py                    | Entry        | Command line: connection, check, redact, cost, run. Prints JSON, exits 0 or 1                                                  |
| api.py                             | Entry        | router_run() and arouter_run(), backed by one shared ModelRouter created on first use                                          |
| router.py                          | Entry        | ModelRouter: runs the 4 layers in order, sums tokens and cost across attempts, turns every failure into a result               |
| prompt.py                          | 1 Prompt     | Orders instructions, documents, history, attachments and the question; marks the cacheable prefix; adds the placeholder notice |
| structured.py                      | 4 Structured | Pydantic class to JSON schema, validates the reply, builds the one repair request                                              |
| common/config.py                   | Shared       | Loads router_config.json and environment overrides; rejects unknown keys; safe() hides secrets                                 |
| common/schemas.py                  | Shared       | KnownPHI (with from_request), Doc, Message, Usage, Cost, RedactionReport, ErrorInfo, LLMResult                                 |
| common/http.py                     | Shared       | Sends requests, retries 429 / 5xx / network errors, maps status codes to error kinds; connection check                         |
| common/auth.py                     | Shared       | API-key header or Entra ID bearer token                                                                                        |
| common/pricing.py                  | Shared       | Works out cost from tokens and the price table                                                                                 |
| common/logging.py                  | Shared       | summary() text and the model_router logger; never logs raw PHI                                                                 |
| redaction/\_\_init\_\_.py          | 2 Redaction  | Redactor and RedactionSession: runs the 8 steps for one call                                                                   |
| redaction/spans.py                 | 2 Redaction  | The Span record, overlap resolution, merging name pieces, right-to-left replacement                                            |
| redaction/vault.py                 | 2 Redaction  | Placeholder vault: same value, same label; restore() and found_phi() data                                                      |
| redaction/dates.py                 | 2 Redaction  | Finds and parses dates in all formats, including ambiguous day/month                                                           |
| redaction/leak.py                  | 2 Redaction  | Step 7 safety net: re-runs D1 and the digits-only search on the redacted text                                                  |
| redaction/detectors/base.py        | 2 Redaction  | The Detector interface every checker follows                                                                                   |
| redaction/detectors/known.py       | 2 Redaction  | D1: request-detail values in every spelling, order and format                                                                  |
| redaction/detectors/context.py     | 2 Redaction  | D2: labels, titles, phone, email, SSN, Aadhaar and custom patterns                                                             |
| redaction/detectors/phileas_det.py | 2 Redaction  | D3: calls Phileas and converts its findings to spans                                                                           |
| redaction/detectors/names_ner.py   | 2 Redaction  | D4: spaCy en_core_web_sm person names, with filters                                                                            |
| redaction/detectors/gazetteer.py   | 2 Redaction  | D5: name-list lookup with context evidence                                                                                     |
| redaction/data/\*.txt              | 2 Redaction  | First names, last names, common English words, medical allowlist                                                               |
| providers/base.py                  | 3 Provider   | ProviderRequest, ProviderResponse and the Provider interface                                                                   |
| providers/azure_openai.py          | 3 Provider   | Builds and reads /openai/v1/chat/completions calls, strict JSON schema                                                         |
| providers/azure_claude.py          | 3 Provider   | Builds and reads /anthropic/v1/messages calls, schema as a forced tool                                                         |
| router_config.example.json         | Setup        | Template config; copy to router_config.json and keep it out of git                                                             |
| requirements.txt                   | Setup        | pydantic, httpx, phileas, spacy; azure-identity optional                                                                       |
| tests/                             | Tests        | One test file per folder, plus test_router.py end to end; bench_redaction.py measures speed                                    |

**Import rule.** common/ imports nothing else from the package, so every
other part can use it. redaction/ and providers/ use common/ but never
each other. Only common/http.py makes network calls.

## Part 4 · Using the router

Inputs, a first call, typed answers, worked examples, errors and the
rules to follow.

### Inputs at a glance

router_run() needs only 3 inputs: model, system and user. Everything
else is optional and falls back to a default from router_config.json.

| Input          | Required | Default                  | What it is for                                                                                                                       |
|----------------|----------|--------------------------|--------------------------------------------------------------------------------------------------------------------------------------|
| model          | Yes      | —                        | Deployment name, such as gpt-4o or claude-sonnet-4-5. claude-\* goes to Claude                                                       |
| system         | Yes      | —                        | Instructions for the model. Not redacted                                                                                             |
| user           | Yes      | —                        | The service note or question. Redacted                                                                                               |
| documents      | No       | none                     | SOPs, policies, measure specs. Not redacted, cached                                                                                  |
| attachments    | No       | none                     | Patient files or record text. Always redacted                                                                                        |
| phi            | No       | none                     | KnownPHI.from_request(details): first name, given name, DOB, MRN, phone, email, each optional                                        |
| response_model | No       | none (plain text)        | Pydantic class the answer must match                                                                                                 |
| history        | No       | none                     | Earlier turns of a conversation. Redacted                                                                                            |
| temperature    | No       | config temperature (0)   | How varied the wording is; 0 is the most consistent. Pass None to not send it; it is dropped automatically for models that refuse it |
| max_tokens     | No       | config max_tokens (1024) | Longest answer allowed. Raise it if res.truncated is true                                                                            |
| timeout_s      | No       | config timeout_s (60)    | Seconds to wait for Azure per attempt                                                                                                |
| restore_phi    | No       | False                    | Put real values back into the answer on your machine                                                                                 |
| redact_system  | No       | False                    | Also redact the system prompt                                                                                                        |

The smallest valid call: router_run("gpt-4o", system="Be brief.",
user="What is HbA1c?"). Adding temperature=0.2, max_tokens=300 overrides
the defaults for that call only.

### Your first call

Setup takes three commands and two settings.

pip install -r model_router/requirements.txt  
python -m spacy download en_core_web_sm  
cp model_router/router_config.example.json
model_router/router_config.json \# set azure_endpoint and
azure_api_key  
python -m model_router connection \# should print {"connected": true,
...}

Try redaction alone first. It is free and offline:

python -m model_router redact "Get all Medical records for Abhinav - Ph:
8105674887"  
\# {"text": "Get all Medical records for \[NAME_1\] - Ph: \[PHONE_1\]",
"counts": {"name": 1, "phone": 1}}

Then a real call:

from model_router import router_run  
  
res = router_run(  
"gpt-4o",  
system="You are a clinical coding assistant.",  
user="Which LOINC code is HbA1c?",  
)  
  
print(res.ok) \# True  
print(res.text) \# 4548-4  
print(res.usage.total_tokens) \# e.g. 38  
print(res.cost.usd) \# e.g. 0.00012  
print(res.redaction.counts) \# {} (nothing to remove)

How to read any result:

- res.ok first. If false, look at res.error.kind (next section).

- res.parsed when you passed a response_model, otherwise res.text.

- res.redaction.sent shows exactly what Azure saw. Use it to check
  redaction.

- res.found_phi() gives you the real values that were removed, on your
  machine only.

- Log res.to_dict(). It never contains real PHI.

### Getting a typed answer back

You describe the answer as a Pydantic class, and result.parsed comes
back as an instance of it, already checked. You never parse JSON
yourself.

from pydantic import BaseModel  
from typing import Literal  
  
class Lab(BaseModel):  
name: str \# "HbA1c"  
loinc: str \| None  
value: float  
unit: str  
taken_on: date  
  
class LabList(BaseModel):  
labs: list\[Lab\]

What the router does with it:

1.  Turns the class into a JSON schema and sends it to the model. OpenAI
    models get it as a strict response format. Claude models get it as a
    tool they must use.

2.  Checks the reply against the class. A wrong type, a missing field or
    an unknown value fails the check.

3.  If the check fails, sends the errors back to the model once and asks
    for a corrected reply.

4.  Still wrong: result.ok is false and error.kind is format. You still
    see the raw reply in result.text, and the cost is still counted.

Tips: keep fields simple, use Literal\[...\] for fixed choices, and use
str \| None for things that may be missing. For any field that might
hold an identifier, call it \*\_ref and expect a placeholder in it.
Never put patient data in field descriptions, because the schema is sent
as is.

### Response models used in this guide

These are the classes passed as response_model throughout the guide.
They are examples: copy them into your code and change the fields to fit
your workflow.

**RecordRequest**: turn a service note into records to fetch (request
type 1).

class DocumentSpec(BaseModel):  
type: str \# "Laboratory report", "Discharge summary"  
loinc: str \| None = None  
resource: Literal\["DocumentReference", "Observation",
"DiagnosticReport"\]  
date_from: date \| None = None  
date_to: date \| None = None  
reason: str  
  
class RecordRequest(BaseModel):  
patient_ref: str \# placeholder, e.g. "\[NAME_1\]"  
contact_ref: str \| None = None \# placeholder, e.g. "\[PHONE_1\]"  
documents: list\[DocumentSpec\]

**PhiPresence**: report whether a file contains PHI such as a DOB
(request type 2).

class PhiMention(BaseModel):  
placeholder: str \# "\[DOB_1\]"  
whose: Literal\["patient", "relative", "clinician", "unknown"\]  
context: str  
  
class PhiPresence(BaseModel):  
has_dob: bool  
mentions: list\[PhiMention\]

**GapPlan**: list the records missing for a quality measure (request
type 5).

class GapRecord(BaseModel):  
what: str \# "HbA1c result"  
loinc: str \| None = None  
resource: Literal\["DocumentReference", "Observation"\]  
required: bool  
  
class GapPlan(BaseModel):  
measure: str \# "GSD"  
date_from: date  
date_to: date  
records: list\[GapRecord\]

**LabList**: pull lab results out of a note (request type 6).

class Lab(BaseModel):  
name: str \# "HbA1c"  
loinc: str \| None = None  
value: float  
unit: str  
taken_on: date  
  
class LabList(BaseModel):  
labs: list\[Lab\]

All four need from datetime import date, from typing import Literal and
from pydantic import BaseModel.

### Examples: what goes in, what comes out

Each example shows the exact call, what Azure received, and the result
as res.to_dict() prints it. Token counts and costs are illustrative.
Prices used: gpt-4o \$2.50 / \$10 and Claude Sonnet \$3 / \$15 per
million input / output tokens.

#### 1. Fetch records from a service note

**Input**

from datetime import date  
from typing import Literal  
from pydantic import BaseModel  
from model_router import router_run, Doc  
  
\# Response format  
class DocumentSpec(BaseModel):  
type: str \# "Laboratory report", "Discharge summary"  
loinc: str \| None = None  
resource: Literal\["DocumentReference", "Observation",
"DiagnosticReport"\]  
date_from: date \| None = None  
date_to: date \| None = None  
reason: str  
  
class RecordRequest(BaseModel):  
patient_ref: str \# placeholder, e.g. "\[NAME_1\]"  
contact_ref: str \| None = None \# placeholder, e.g. "\[PHONE_1\]"  
documents: list\[DocumentSpec\]  
  
\# Call  
res = router_run(  
"gpt-4o",  
system="Turn the service note into a list of records to fetch. Follow
the SOP.",  
user="Get all Medical records for Abhinav - Ph: 8105674887",  
documents=\[Doc(title="Record retrieval SOP", content=sop_text)\],  
response_model=RecordRequest,  
temperature=0,  
)

**Response**

{  
"ok": true,  
"model": "gpt-4o",  
"provider": "azure-openai",  
"parsed": {  
"patient_ref": "\[NAME_1\]",  
"contact_ref": "\[PHONE_1\]",  
"documents": \[  
{"type": "Laboratory report", "loinc": "11502-2", "resource":
"DiagnosticReport", "date_from": null, "date_to": null, "reason": "All
records requested"},  
{"type": "Discharge summary", "loinc": "18842-5", "resource":
"DocumentReference", "date_from": null, "date_to": null, "reason": "All
records requested"},  
{"type": "Progress note", "loinc": "11506-3", "resource":
"DocumentReference", "date_from": null, "date_to": null, "reason": "All
records requested"}  
\]  
},  
"finish_reason": "stop",  
"truncated": false,  
"usage": {"input_tokens": 1450, "cached_tokens": 0, "output_tokens":
190, "total_tokens": 1640},  
"cost": {"usd": 0.005525, "input_usd": 0.003625, "output_usd": 0.0019,
"note": null},  
"redaction": {  
"enabled": true,  
"counts": {"name": 1, "phone": 1},  
"total": 2,  
"sent": \[  
{"role": "system", "content": "Turn the service note into ...
\<documents\>...SOP...\</documents\>\n\nIdentifiers were replaced with
typed placeholders ..."},  
{"role": "user", "content": "Get all Medical records for \[NAME_1\] -
Ph: \[PHONE_1\]"}  
\]  
},  
"attempts": 1,  
"latency_ms": 1840,  
"error": null  
}

res.found_phi() returns {"name": \["Abhinav"\], "phone":
\["8105674887"\]}, on your machine only.

#### 2. Ask whether a file contains a DOB

**Input**

from typing import Literal  
from pydantic import BaseModel  
from model_router import router_run, Doc  
  
\# Response format  
class PhiMention(BaseModel):  
placeholder: str \# "\[DOB_1\]"  
whose: Literal\["patient", "relative", "clinician", "unknown"\]  
context: str \# short quote around it, placeholders only  
  
class PhiPresence(BaseModel):  
has_dob: bool  
mentions: list\[PhiMention\]  
  
\# Call  
file_text = "Name: John Smith DOB: 14/03/1980 Admitted 2026-10-02 under
Dr. Mehta. Email jsmith@example.com"  
  
res = router_run(  
"gpt-4o",  
system="Answer questions about the attached document.",  
user="In this document, tell me if there is a DOB and whose it is.",  
attachments=\[Doc(title="upload.txt", content=file_text)\],  
response_model=PhiPresence,  
)

**Response**

{  
"ok": true,  
"model": "gpt-4o",  
"provider": "azure-openai",  
"parsed": {  
"has_dob": true,  
"mentions": \[{"placeholder": "\[DOB_1\]", "whose": "patient",
"context": "Name: \[NAME_1\] DOB: \[DOB_1\]"}\]  
},  
"usage": {"input_tokens": 812, "cached_tokens": 0, "output_tokens": 41,
"total_tokens": 853},  
"cost": {"usd": 0.00244, "input_usd": 0.00203, "output_usd": 0.00041,
"note": null},  
"redaction": {  
"enabled": true,  
"counts": {"name": 2, "dob": 1, "email": 1},  
"total": 4,  
"sent": \[  
{"role": "system", "content": "Answer questions about the attached
document.\n\nIdentifiers were replaced ..."},  
{"role": "user", "content": "\<attachment index=\\1\\
title=\\upload.txt\\\>Name: \[NAME_1\] DOB: \[DOB_1\] Admitted
2026-10-02 under Dr. \[NAME_2\]. Email \[EMAIL_1\]\</attachment\>\n\nIn
this document, tell me if there is a DOB and whose it is."}  
\]  
},  
"attempts": 1,  
"error": null  
}

res.found_phi()\["dob"\] returns \["1980-03-14"\]. The admission date
2026-10-02 was sent as written because it is not a DOB.

#### 3. A coding question with no patient data

**Input**

res = router_run("gpt-4o", system="You are a clinical coding assistant.
Answer with the code only.", user="Which LOINC code is HbA1c?")

**Response**

{  
"ok": true,  
"model": "gpt-4o",  
"provider": "azure-openai",  
"text": "4548-4",  
"parsed": null,  
"usage": {"input_tokens": 30, "cached_tokens": 0, "output_tokens": 8,
"total_tokens": 38},  
"cost": {"usd": 0.000155, "note": null},  
"redaction": {"enabled": true, "counts": {}, "total": 0},  
"attempts": 1,  
"error": null  
}

#### 4. Summarise a patient document and put real names back

**Input**

res = router_run(  
"claude-sonnet-4-5",  
system="Summarise clinical documents for a care coordinator.",  
user="Summarise this discharge summary in 3 bullets.",  
attachments=\[Doc(title="discharge.txt", content="SMITH, JOHN (MRN
48213) DOB 14-Mar-1980. Admitted 2026-10-02 under Dr. Mehta for DKA.
Wife Anita at 98450 12345.")\],  
phi=KnownPHI.from_request({"firstname": "John", "lastname": "Smith",
"dob": "1980-03-14", "mrn": "0048213"}),  
restore_phi=True,  
)

**Response**

{  
"ok": true,  
"model": "claude-sonnet-4-5",  
"provider": "azure-claude",  
"text": "- John Smith was admitted on 2026-10-02 with DKA under Dr.
Mehta.\n- ...\n- Contact: wife Anita, 98450 12345.",  
"finish_reason": "end_turn",  
"usage": {"input_tokens": 640, "cached_tokens": 0, "output_tokens": 160,
"total_tokens": 800},  
"cost": {"usd": 0.00432, "note": null},  
"redaction": {  
"enabled": true,  
"counts": {"name": 3, "mrn": 1, "dob": 1, "phone": 1},  
"total": 6,  
"sent": \[{"role": "user", "content": "\<attachment ...\>\[NAME_1\] (MRN
\[MRN_1\]) DOB \[DOB_1\]. Admitted 2026-10-02 under Dr. \[NAME_2\] for
DKA. Wife \[NAME_3\] at \[PHONE_1\].\</attachment\>\n\nSummarise this
discharge summary in 3 bullets."}\]  
},  
"attempts": 1,  
"error": null  
}

The model wrote \[NAME_1\], \[NAME_2\] and the other placeholders.
restore_phi=True swapped the real values back into text after the reply
arrived. redaction.sent still shows what Azure saw. Only log to_dict()
from calls without restore_phi, or log redaction and usage only, because
the restored text holds real PHI.

#### 5. When it fails

**Redaction failed (spaCy model not installed): nothing was sent**

{  
"ok": false,  
"model": "gpt-4o",  
"text": "",  
"parsed": null,  
"usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},  
"cost": {"usd": 0.0},  
"redaction": {"enabled": true, "counts": {}, "total": 0, "error":
"names_ner: OSError"},  
"attempts": 0,  
"error": {"kind": "redaction", "message": "names_ner: OSError",
"http_status": null}  
}

**Reply did not fit the Pydantic class, even after the retry: you were
billed for both tries**

{  
"ok": false,  
"model": "claude-haiku-4-5",  
"text": "{\\patient_ref\\: \\\[NAME_1\]\\, \\documents\\: \\all\\}",  
"parsed": null,  
"usage": {"input_tokens": 2210, "output_tokens": 64, "total_tokens":
2274},  
"attempts": 2,  
"error": {"kind": "format", "message": "reply did not match
RecordRequest", "http_status": 200,  
"details": {"errors": \[{"loc": \["documents"\], "type": "list_type",
"msg": "Input should be a valid list"}\]}}  
}

### When something goes wrong

The router never throws an exception at you during a call. It returns
ok=False and an error kind that tells you what to do.

| error.kind   | What it means                                                             | What to do                                                                              |
|--------------|---------------------------------------------------------------------------|-----------------------------------------------------------------------------------------|
| redaction    | PHI removal failed or a value slipped through. Nothing was sent           | Fix the cause (missing spaCy model, bad input). Never turn redaction off to get past it |
| format       | The reply did not fit your Pydantic class, even after one retry           | Simplify the class, or raise max_tokens if res.truncated                                |
| rate_limited | Azure is busy, still after automatic retries                              | Wait and try again, or slow down                                                        |
| unreachable  | Network or timeout                                                        | Try again later; check VPN or proxy                                                     |
| not_deployed | No model with that name on your resource                                  | Check the deployment name in Azure                                                      |
| auth_error   | Key or sign-in refused                                                    | Check azure_api_key or the Entra role                                                   |
| bad_request  | Azure rejected the request (content filter, bad parameter)                | Read error.message                                                                      |
| config       | Something missing in the config, or redaction turned off with attachments | Fix router_config.json                                                                  |
| error        | Anything else                                                             | Read error.message                                                                      |

When the model did answer but the call still failed (for example
format), res.text, res.usage and res.cost are still filled in, because
you were billed.

### Five rules to remember

1.  **Patient files go in attachments, SOPs go in documents.** Only
    attachments are redacted.

2.  **Keep PHI out of system and out of your Pydantic class.** Those are
    sent as written.

3.  **Pass the request details as KnownPHI.** Use
    KnownPHI.from_request(details). Every field is optional, and
    whatever is present is caught in every form.

4.  **Get real identifiers from found_phi(),** never from the model's
    reply.

5.  **Log res.to_dict(), never the original text.** And never switch
    redaction off to make an error go away.
