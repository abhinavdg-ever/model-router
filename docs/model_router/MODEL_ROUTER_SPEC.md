# Model Router: Implementation Specification

Dec 15, 2026 @Abhinav

Build instructions for Claude Code. Implement `model_router` exactly as specified here; where this document says MUST, there is a test for it.

## 1. Scope and rules

`model_router` is a Python package copied into projects. Its entry point `router_run()` removes PHI locally, calls a GPT or Claude deployment on one Azure AI Foundry resource, and returns a validated Pydantic object with token counts and cost.

**Goals**

- One call takes a model, system prompt and user prompt. Optional inputs: SOP documents, patient attachments, a Pydantic response model, known PHI from the request details, history, `temperature`, `max_tokens`.
- Name, DOB, phone, MRN, email and SSN are always removed before anything is sent. No setting turns any of them off.
- Redaction is rule-based plus one small model (spaCy `en_core_web_sm`). No Presidio, no GLiNER, no LLM.
- Fail closed: if redaction errors or a known value survives, nothing is sent.
- Never raises after construction. Every failure is `result.ok == False` with `result.error.kind`.
- `gpt-*` and `claude-*` deployments behave the same, including structured output.

**Non-goals**

- Full HIPAA Safe Harbor de-identification. Service dates, ages, ZIP codes and addresses are kept.
- Streaming, caller-defined tools, image input.
- Re-identifying PHI anywhere but the caller's machine.

**Rules for the implementation**

- Python 3.11+. Type hints everywhere. No module over about 300 lines.
- Dependencies: `pydantic>=2.7`, `httpx`, `phileas`, `spacy` + `en_core_web_sm`. `azure-identity` is optional and imported lazily. Ask before adding anything else.
- Follow the build order in section 10. Write each part's tests before the part.
- Every MUST in this document is an acceptance criterion with a test.

## 2. Package layout

The main flow sits at the top level. Shared utilities live in `common/`. Redaction and provider adapters each have their own folder.

```
model_router/
  __init__.py              # exports router_run, arouter_run, router_detect, ModelRouter, KnownPHI, Doc, Message, LLMResult
  __main__.py              # CLI: connection | check | redact | cost | run
  api.py                   # router_run / arouter_run / router_detect; lazy thread-safe singleton
  router.py                # ModelRouter: orchestrates one call, never raises
  prompt.py                # PromptParts: system, documents block, history, attachments, user; cache markers
  structured.py            # Pydantic -> strict JSON schema / tool schema; validate; repair message
  common/                  # shared utilities; imports nothing else from the package
    __init__.py
    config.py              # RouterConfig, RedactionConfig; load JSON + env overrides; safe()
    schemas.py             # KnownPHI, Doc, Message, Usage, Cost, RedactionReport, ErrorInfo, LLMResult[T]
    http.py                # post_json with retries, backoff, error classification; connection check
    auth.py                # api-key header or Entra bearer token (lazy azure-identity)
    pricing.py             # Cost from Usage + price table
    logging.py             # summary() formatting; logger 'model_router'
  redaction/
    __init__.py            # Redactor, RedactionSession, RedactionError
    spans.py               # Span dataclass, overlap resolution, merging, apply
    vault.py               # placeholder vault: key -> [KIND_n], restore(), found values
    dates.py               # date finder + parser (all formats, ambiguous D/M)
    leak.py                # verification pass after replacement
    detectors/
      base.py              # Detector protocol
      known.py             # D1 request-detail PHI with variants
      context.py           # D2 labels, titles, phone, email, SSN, Aadhaar, custom patterns
      phileas_det.py       # D3 Phileas wrapper -> spans
      names_ner.py         # D4 spaCy PERSON + filters
      gazetteer.py         # D5 name lists with context evidence
    data/
      first_names.txt
      last_names.txt
      common_words.txt
      allowlist.txt        # never treated as names: drugs, tests, measures, clinic terms
  providers/
    base.py                # ProviderRequest, ProviderResponse, Provider protocol
    azure_openai.py
    azure_claude.py
  router_config.example.json
  requirements.txt
  tests/
    test_common.py               # config, pricing, http retries
    test_dates.py
    test_redaction_known.py
    test_redaction_context.py
    test_redaction_pipeline.py   # overlap, merge, vault, leak, fail closed
    test_structured.py
    test_router.py               # httpx.MockTransport for both providers
    bench_redaction.py
    fixtures/notes/*.txt         # synthetic notes with expected redactions
```

| Module | Owns | Must not |
| --- | --- | --- |
| `api.py` | The singleton and the public functions | Hold logic beyond delegating |
| `router.py` | Stage order, error-to-result conversion, attempt and usage totals | Build HTTP bodies or run regex |
| `prompt.py` | Message order, document and attachment wrapping, which parts are redacted | Know providers' wire formats |
| `structured.py` | Schema conversion, validation, repair prompt | Call HTTP |
| `common/` | Config, shared types, HTTP and retries, auth, pricing, logging | Import from `redaction/`, `providers/` or the top level |
| `common/http.py` | Retries, backoff, timeouts, error `kind` from status. The only module that opens network connections | Parse model content |
| `redaction/` | Everything PHI. Returns redacted text or raises `RedactionError` | Make network calls, import `providers/`, log raw text |
| `providers/*` | Wire format in and out, usage parsing | Retry or classify errors, import `redaction/` |

## 3. Public API

Callers use the module-level functions. They delegate to one lazily created `ModelRouter`, which is reused for the process. Tests and services with their own config build a `ModelRouter` and call `.run()`, `.detect()` and `.check_connection()` with the same arguments.

```python
from model_router import router_run, arouter_run, router_detect, KnownPHI, Doc, Message

def router_run(
    model: str,                              # required: deployment name; claude-* -> Claude, else Azure OpenAI
    system: str,                             # required: not redacted
    user: str,                               # required: service note or question; redacted
    *,
    documents: list[Doc] | None = None,      # SOPs, policies, measure specs. Not redacted, cached
    attachments: list[Doc] | None = None,    # patient files / record text. Always redacted, never cached
    response_model: type[T] | None = None,   # Pydantic class -> result.parsed: T
    phi: KnownPHI | None = None,             # patient identifiers from the request details; every field optional
    history: list[Message] | None = None,    # earlier turns; redacted
    temperature: float | None = UNSET,       # UNSET -> config (0); None -> not sent
    max_tokens: int | None = None,           # None -> config (1024)
    timeout_s: float | None = None,          # None -> config (60)
    restore_phi: bool = False,               # put real values back into text/parsed, locally
    redact_system: bool = False,
    redact: bool | None = None,              # None -> config (true)
) -> LLMResult[T]: ...

async def arouter_run(...) -> LLMResult[T]   # same args; runs router_run in asyncio.to_thread

def router_detect(text: str, phi: KnownPHI | None = None) -> Detection: ...
    # local only, no model call: kinds, counts, spans, redacted text
```

**Input types (`common/schemas.py`)**

```python
class KnownPHI(BaseModel):
    """Patient identifiers from the request details. Every field is optional."""
    first_name: str | None = None
    given_name: str | None = None
    last_name: str | None = None
    dob: date | None = None
    mrn: str | None = None             # MRN, UHID or member ID
    phone: str | None = None
    email: str | None = None
    other_names: list[str] = []        # relatives or aliases, when known
    other: list[str] = []              # any other exact strings to remove

    @classmethod
    def from_request(cls, details: Mapping[str, Any]) -> "KnownPHI": ...

class Doc(BaseModel):
    title: str                         # redacted too when the Doc is an attachment
    content: str

class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str
```

`KnownPHI.from_request` maps request-detail keys, case-insensitive: `firstname`/`first_name`, `givenname`/`given_name`, `lastname`/`last_name`/`familyname`, `dob`/`birthdate`, `mrn`/`uhid`/`memberid`, `phone`/`mobile`, `email`. Unknown keys are ignored. Blank strings become None. Aliases are extendable with `redaction.request_field_map`.

**Result (`LLMResult[T]`)**

| Field | Type | Meaning |
| --- | --- | --- |
| `ok` | bool | Model answered and, if `response_model` was given, the reply validated |
| `parsed` | `T` or None | Validated Pydantic object |
| `text` | str | Raw model text (tool input JSON for Claude structured calls) |
| `model`, `provider` | str | Deployment called; `azure-openai` or `azure-claude` |
| `usage` | `Usage` | `input_tokens` (includes cached), `cached_tokens`, `cache_write_tokens`, `output_tokens`, `total_tokens`; summed over attempts |
| `cost` | `Cost` | `usd`, `input_usd`, `output_usd`, `note`; `usd` is None when the model has no price |
| `redaction` | `RedactionReport` | `enabled`, `counts` by kind, `total`, `sent` (exact messages sent), `error` |
| `finish_reason`, `truncated` | str, bool | `truncated` is true when the reply hit `max_tokens` |
| `attempts`, `latency_ms` | int | HTTP attempts including retries and repair |
| `error` | `ErrorInfo` or None | `kind`, `message`, `http_status`, `details` |

Methods: `to_dict()` (`model_dump(mode="json", serialize_as_any=True)`), `summary()`, `found_phi()`, `restore(text)`.

The placeholder vault is a `PrivateAttr`. It MUST NOT appear in `to_dict()`, `summary()`, `repr()`, logs or exception messages. `found_phi()` returns the removed values by kind, for example `{"name": ["Abhinav"], "phone": ["8105674887"]}`, for local use such as an EHR lookup.

## 4. Request flow and prompt assembly

A call runs 4 stages in order: build the prompt, redact, call the provider, validate. A request MUST be sent only after redaction fully succeeds.

```mermaid
flowchart TD
  A["router_run(model, system, user, documents, attachments, response_model, phi)"] --> B["prompt.py: assemble parts"]
  B --> R{"redact on?"}
  R -->|no| S
  R -->|yes| V["redaction: one session per call, shared vault"]
  V --> D["D1-D5 on user, attachments, history"]
  D --> M["resolve, merge, label, replace"]
  M --> L{"leak check passed?"}
  L -->|no, or any exception| X["ok=false, kind=redaction, nothing sent"]
  L -->|yes| S{"model starts with claude?"}
  S -->|yes| C["providers/azure_claude.py"]
  S -->|no| O["providers/azure_openai.py"]
  C --> H["common/http.py: retries"]
  O --> H
  H --> E{"HTTP 200?"}
  E -->|no| F["ok=false, kind from status"]
  E -->|yes| U["fill text, usage, cost"]
  U --> Q{"response_model given?"}
  Q -->|no| OK["ok=true"]
  Q -->|yes| P{"model_validate passes?"}
  P -->|yes| OK
  P -->|no, first time| RP["repair with validation errors"] --> H
  P -->|no, after repair| FM["ok=false, kind=format"]
  OK --> RS{"restore_phi?"}
  RS -->|yes| RR["swap placeholders back, locally"]
```

**Prompt assembly (`prompt.py`)**

| Part | Placed in | Redacted | Cached |
| --- | --- | --- | --- |
| `system` | System, first | Only with `redact_system=True` | Yes (fixed prefix) |
| `documents` | System, after the instructions, as `<documents><document index="n" title="...">...</document></documents>` | No | Yes |
| Placeholder notice | System, last; only when redaction removed something (`placeholder_notice`, default on) | — | No |
| `history` | Messages between system and the final user turn | Yes | No |
| `attachments` | Final user turn, before the question, as `<attachment index="n" title="...">...</attachment>` | Always | No |
| `user` | Final user turn, last | Yes | No |

Placeholder notice text: *Identifiers were replaced with typed placeholders such as \[NAME\_1\], \[DOB\_1\], \[PHONE\_1\], \[MRN\_1\]. Treat each as the value it stands for, copy placeholders unchanged when you refer to them, and never guess the original.*

Per provider: Azure OpenAI gets one `system` message (instructions, blank line, documents block, notice). Claude gets `system` as blocks: instructions, then documents with `cache_control: {type: ephemeral}`, then the notice. Both get history and the final user turn as `messages`.

One vault is shared by every redacted part of a call, so the same person is `[NAME_1]` everywhere. A new call starts a new vault.

## 5. Redaction

Five detectors propose spans on the original text. A resolver picks winners and replaces them with typed placeholders. A leak check confirms that no known value survived. Any failure stops the call.

### 5.1 What is removed

| Kind | Placeholder | Detectors | Switchable |
| --- | --- | --- | --- |
| Name | `[NAME_n]` | D1, D2 (labels, titles), D4, D5 | No |
| DOB | `[DOB_n]` | D1 (known DOB in any format), D2 (labelled date) | No |
| Phone | `[PHONE_n]` | D1, D2, D3 | No |
| MRN / IDs | `[MRN_n]` | D1, D2 (labels, custom patterns), D3 | No |
| Email | `[EMAIL_n]` | D1, D2, D3 | No |
| SSN | `[SSN_n]` | D2, D3 | No |
| Aadhaar | `[ID_n]` | D2, D3 | `redact_aadhaar` (default true) |
| Kept | — | — | Service dates, ages, ZIP, addresses, LOINC / CPT / ICD / NPI codes, drug names |

Labels and titles stay in the text: `DOB: [DOB_1]`, `Dr. [NAME_2]`.

### 5.2 Span and detector interface

```python
@dataclass(frozen=True)
class Span:
    start: int
    end: int            # exclusive
    kind: str           # name | dob | phone | mrn | email | ssn | id
    key: str            # vault key: "name:p0", "dob:1980-03-14", "phone:8105674887", "mrn:48213"
    priority: int       # D1=100, D2=80, D3=60, D5=50, D4=40
    source: str         # detector name, for counts and debugging only

class Detector(Protocol):
    name: str
    def detect(self, text: str, phi: KnownPHI | None) -> list[Span]: ...
```

Detectors never change text and never see each other's output.

### 5.3 D1: known PHI from request details (priority 100)

- **Names.** Collect `first_name`, `given_name`, `last_name` as parts of person 0 (key `name:p0`). `other_names` become persons 1..n. Strip honorifics and suffixes (Mr, Dr, Jr, Sr, II, III). Match each part of 2+ letters as a whole word, case-insensitive. Also match every combination of parts in any order with `[\s,]+` between and an optional middle initial `[A-Z]\.?`. Parts in `common_words.txt` match only in Title or UPPER case.
- **DOB.** Run `dates.find_dates(text)`. Each match yields a set of candidate dates (ambiguous `03/04/1980` yields both). Redact the match if the set contains `dob`. Formats: `YYYY-MM-DD`, `YYYY/MM/DD`, `D/M/Y`, `M/D/Y` with `/ - .` and 2- or 4-digit years (2-digit maps to 19xx and 20xx), `D Mon YYYY`, `D-Mon-YY`, `Mon D, YYYY`, `Month D YYYY`, ordinals (`14th`), compact `YYYYMMDD`.
- **Phone.** Normalise to the last 10 digits. Regex: optional `(\+?\d{1,3}|0)[\s.-]*`, then the 10 digits with `[\s().-]*` allowed between each, with no digit or letter on either side.
- **MRN.** Normalise: uppercase, remove `-` and spaces, strip leading zeros. Regex: optional `0*`, then the characters with optional `[\s-]` between each, with no alphanumeric on either side.
- **Email, other.** Exact, case-insensitive, whole token.
- With no `phi` or an empty one, D1 returns no spans. D2–D5 still run.

### 5.4 D2: labels and patterns (priority 80)

Precompiled regexes. Labels are case-insensitive via `(?i:...)`. Captured name words must be capitalised. For labelled matches, only the value group is redacted.

- **Labelled DOB.** `(DOB|D\.O\.B\.?|Date of Birth|Birth ?date|born(?: on)?)` then `[:#\s-]*`, then a date from `dates.find_dates` starting within 3 characters.
- **Labelled MRN.** `(MRN|M\.R\.N\.?|Medical Record (No\.?|Number|#)|Patient ID|Member ID|Subscriber ID|UHID|IP No\.?|Reg(istration)? No\.?)` then `[:#.\s-]*`, then `[A-Za-z0-9][A-Za-z0-9/-]{2,}` that contains a digit. Extendable with `extra_mrn_labels`.
- **Labelled name.** `(Patient( Name)?|Pt\.?|Name|Member( Name)?|Guardian|Mother|Father|Spouse|NOK|Next of Kin|Emergency Contact)\s*[:-]\s*` then 1–4 capitalised words on the same line (`[ \t]` only). Cut at the first stop token: DOB, MRN, Age, Sex, Gender, Phone, Ph, ID, UHID, Date, Male, Female, M, F. Drop `Unknown`, `N/A`, `None`. Extendable with `extra_name_labels`.
- **Titles.** `(Mr|Mrs|Ms|Miss|Mx|Dr|Prof|Shri|Smt|Kumari)\.?[ \t]+` then 1–2 capitalised words. Controlled by `redact_titled_names` (default true).
- **Phone.** Candidate `(?<![\w+])(\+?\d{1,3}[\s.-]?)?(\(?\d{2,5}\)?[\s.-]?)?\d{3,5}[\s.-]?\d{3,5}(?!\w)`; keep if it has 10–13 digits. A bare digit run with no separators counts only when `phone_bare_digits` is true (default). After `(Phone|Ph|Tel|Telephone|Mobile|Mob|Cell|Contact( No)?)`, 7+ digits are enough.
- **Email** `[\w.+-]+@[\w-]+(\.[\w-]+)+`, **SSN** `\b\d{3}-\d{2}-\d{4}\b`, **Aadhaar** `\b\d{4}\s?\d{4}\s?\d{4}\b`.
- **Custom patterns.** `extra_patterns: {"mrn": ["..."]}`. Group 1 is redacted if present, else the whole match.

### 5.5 D3: Phileas (priority 60)

Call Phileas with a policy enabling only phone, email, SSN and identifier filters (`phileas_types`). Use its **spans** (start, end, type), never its replaced text, and map types to kinds. Ignore date, age, ZIP and address types. If Phileas is missing or returns no offsets, skip D3 with a one-time warning (D2 covers these kinds). With `require_phileas: true`, that is a `redaction` error instead.

### 5.6 D4: spaCy names (priority 40)

- `name_engine: "spacy_sm" | "none"` (default `spacy_sm`). Load once: `spacy.load("en_core_web_sm", exclude=["parser", "lemmatizer", "attribute_ruler", "tagger", "senter"])`. Preload on `ModelRouter` construction when `preload_ner` is true.
- Keep `PERSON` entities only. Drop a span if it contains a digit, is one token under 3 characters, is all caps with 4 characters or fewer, or every token is in `allowlist.txt`.
- Process text over 100,000 characters in chunks on paragraph boundaries.
- If `name_engine` is `spacy_sm` and the model fails to load, the call MUST fail with `kind=redaction`.

### 5.7 D5: name lists in context (priority 50)

- Load `first_names.txt`, `last_names.txt` (US and Indian, lowercase, one per line) and `common_words.txt` (top \~5,000 English words) once into sets.
- Candidate: Title or UPPER case, 2+ letters, in a name list, not in `common_words.txt` or `allowlist.txt`.
- A candidate becomes a span only with evidence: an adjacent candidate; a context word before it (`for`, `of`, `patient`, `member`, `records|documents|notes|reports for`, `called`, `named`, `son|daughter|wife|husband of`); or another PHI span within 40 characters on the same line.
- Adjacent candidates merge into one span; key is the normalised full string.

### 5.8 Resolver, vault and replacement

1. Collect spans from all enabled detectors on the original text.
2. Sort by priority (high first), then length (long first), then start.
3. Accept a span only if it overlaps no accepted span.
4. Re-sort by start. Merge neighbours of the same kind and key when the gap matches `^[\s,]*([A-Z]\.?[\s,]*)?$`.
5. Get each span's placeholder from the vault: same key, same placeholder. Keys for non-D1 spans come from the normalised value (lowercase and collapsed spaces for names, digits for phones). Numbering is by first appearance. Format: `placeholder_format` (default `[{KIND}_{n}]`).
6. Replace from right to left.
7. Record counts by kind.

The vault is per call and shared by all redacted parts. `restore(text)` swaps placeholders back to the first original seen per key, and is used only for `restore_phi=True` after the response arrives.

### 5.9 Leak check and fail closed

After replacement, `leak.py` re-runs D1 on the redacted text. It also removes `[\s().-]` and searches for each known MRN (6+ characters) and phone (last 10 digits). Any hit raises `RedactionError(kinds=[...])`, listing kinds only, never values. Any exception anywhere in redaction becomes `ok=false, kind=redaction` with zero HTTP requests. The message names the detector and exception type only.

### 5.10 Redaction config

```json
"redaction": {
  "enabled": true,
  "name_engine": "spacy_sm",
  "preload_ner": true,
  "use_phileas": true,
  "require_phileas": false,
  "phileas_types": ["phone", "email", "ssn", "identifier"],
  "redact_titled_names": true,
  "redact_labelled_names": true,
  "redact_aadhaar": true,
  "redact_all_dates": false,
  "phone_bare_digits": true,
  "request_field_map": {},
  "extra_name_labels": [],
  "extra_mrn_labels": [],
  "extra_patterns": {},
  "allowlist_path": null,
  "placeholder_format": "[{KIND}_{n}]",
  "placeholder_notice": true,
  "leak_check": true
}
```

`RedactionConfig` uses `extra="forbid"`, so keys such as `redact_email` or `redact_ssn` are rejected. Name, DOB, phone, MRN, email and SSN have no switch.

### 5.11 Known limits

- A lowercase or unusual name with no label, title, list entry or nearby PHI can pass. Mitigation: `KnownPHI.other_names`.
- A partial DOB (`03/1980`) is caught only when labelled.
- Over-redaction is possible (NPIs as phones, an unlisted drug as a name). Grow `allowlist.txt` from real misses.

## 6. Structured output

Both providers receive the JSON schema of `response_model`. The reply is validated locally with `model_validate`. One repair attempt is allowed before the call returns `kind=format`. Without `response_model`, the reply is plain text in `result.text`; there is no separate `json_mode` flag.

**Schema conversion (`structured.py`)**

- `base_schema(model)`: `model.model_json_schema()` with `$ref`/`$defs` inlined. Leave a `$ref` only for recursive models.
- `strict_schema(model)` for Azure OpenAI: on every object set `additionalProperties: false` and list every property in `required` (optional fields are already `anyOf [..., null]`). Remove `default`, `examples`, `discriminator`, and nested `title`. Convert `const` to a one-item `enum`.
- `tool_schema(model)` for Claude: `base_schema` plus `additionalProperties: false` on objects.
- Name: `model.__name__`, limited to 64 characters of `[A-Za-z0-9_-]`. Description: the class docstring.
- Field descriptions MUST NOT contain PHI; schemas are never redacted.

**Per provider**

|  | Azure OpenAI | Claude on Azure |
| --- | --- | --- |
| Schema sent as | `response_format: {type: json_schema, json_schema: {name, schema, strict: true}}` | Tool `respond` with `input_schema`; `tool_choice: {type: tool, name: respond}` |
| Answer read from | `choices[0].message.content` (JSON string) | `content[]` block with `type == tool_use`, field `input` |
| `result.text` | That string | `json.dumps(input)` |
| Refusal | `message.refusal` set: `kind=format`, `details.refusal` | `stop_reason == refusal`: `kind=format` |

**Validation and repair**

1. Parse: OpenAI `json.loads(text)`; Claude uses the tool input.
2. `response_model.model_validate(data)`.
3. If parsing or validation fails and `repair_retries` remain (default 1), resend the same messages plus the bad reply as an assistant turn and this user turn: `Your previous reply did not match the required schema. Errors: <e.errors(include_input=False) as compact JSON>. Reply again with only the corrected object.`
4. Still invalid: `ok=false`, `kind=format`, `details.errors` lists the errors; text, usage and cost are kept.
5. If the failed reply has `truncated=true`, skip repair and return `kind=format` with `details.truncated=true`.

**Typing.** `LLMResult` is `BaseModel, Generic[T]`. The router constructs `LLMResult[response_model](...)` so `parsed` is typed and serialises in full.

**Example response models (for tests and docs, not shipped as API)**

```python
class DocumentSpec(BaseModel):
    type: str
    loinc: str | None = None
    resource: Literal["DocumentReference", "Observation", "DiagnosticReport"]
    date_from: date | None = None
    date_to: date | None = None
    reason: str

class RecordRequest(BaseModel):
    patient_ref: str                 # placeholder, e.g. "[NAME_1]"
    contact_ref: str | None = None
    documents: list[DocumentSpec]

class PhiMention(BaseModel):
    placeholder: str
    whose: Literal["patient", "relative", "clinician", "unknown"]
    context: str

class PhiPresence(BaseModel):
    has_dob: bool
    mentions: list[PhiMention]
```

## 7. Connections, errors and pricing

Providers translate between `ProviderRequest` and the wire format. `common/http.py` owns retries and error classification, so both providers fail the same way.

```python
@dataclass
class ProviderRequest:
    model: str
    system: str                  # instructions (+ placeholder notice)
    documents_block: str | None  # <documents>...</documents>, cacheable
    messages: list[Message]      # history + final user turn (attachments + question)
    schema: tuple[str, dict, str] | None   # (name, schema, description)
    temperature: float | None
    max_tokens: int

@dataclass
class ProviderResponse:
    text: str
    data: dict | None            # Claude tool input; None for OpenAI
    finish_reason: str | None
    truncated: bool
    refusal: str | None
    usage: Usage
    response_id: str | None
    reported_model: str | None   # model name the response reports, for pricing

class Provider(Protocol):
    name: str
    def build(self, req: ProviderRequest, cfg: RouterConfig) -> tuple[str, dict, dict]: ...  # url, headers, body
    def parse(self, body: dict) -> ProviderResponse: ...
```

**Wire details**

|  | Azure OpenAI | Claude on Azure |
| --- | --- | --- |
| URL | `{endpoint}/openai/v1/chat/completions` | `{endpoint}/anthropic/v1/messages` |
| Auth | `api-key` or `Authorization: Bearer` | `x-api-key` or `Authorization: Bearer`, plus `anthropic-version` |
| Length | `max_completion_tokens` | `max_tokens` |
| Truncated | `finish_reason == length` | `stop_reason == max_tokens` |
| Usage | `prompt_tokens` (includes cached), `prompt_tokens_details.cached_tokens`, `completion_tokens` | `input_tokens` + `cache_read_input_tokens` + `cache_creation_input_tokens`, `output_tokens` |

`Usage.input_tokens` is always total input including cached tokens.

**Parameter fallbacks.** On HTTP 400 naming `temperature` or `max_completion_tokens`, resend once without it (or with `max_tokens`) and record it in `details.dropped_params`. At most once per parameter per call.

**Retries (`common/http.py`)**

- Retry 408, 409, 429, 500, 502, 503, 504, connection errors and timeouts. Never other 4xx.
- Up to `max_retries` (default 3). Wait `retry-after` / `retry-after-ms` if present, capped at 30 s; otherwise `min(2 ** attempt * 0.5, 8)` s with ±25% jitter.
- One `httpx.Client` per `ModelRouter`, `timeout_s` default 60, pooled connections.
- `check_connection()`: one GET to `{endpoint}/openai/v1/models`; returns `ConnectionStatus` (`connected`, `status`, `latency_ms`, `detail`). No model call.

**Auth (`common/auth.py`).** `auth_method: api_key` sends the key header. `entra_id` gets a token from `azure-identity` (`DefaultAzureCredential`, scope `entra_scope`), cached until 5 minutes before expiry.

**Error kinds**

| `kind` | When |
| --- | --- |
| `redaction` | Any redaction failure or leak; nothing sent |
| `config` | Missing endpoint or key; `redact=False` with attachments while `allow_unredacted` is false |
| `auth_error` | 401, 403 |
| `not_deployed` | 404, or body contains `DeploymentNotFound` |
| `rate_limited` | 429 after retries |
| `unreachable` | Network error or timeout after retries |
| `bad_request` | Other 400s; content filter sets `details.content_filter=true` |
| `format` | Reply invalid for `response_model` after repair, refusal, or truncated structured reply |
| `error` | Anything else; exception type in `message` |

**Pricing (`common/pricing.py`)**

- Prices per 1M tokens in config: `{"gpt-4o": {"input": 2.5, "cached": 1.25, "output": 10}}`; Claude entries may add `cache_write`.
- Price lookup order: (1) `ProviderResponse.reported_model`, (2) the optional `deployments` map in config (`{"prod-coding-gpt4o": "gpt-4o"}`), (3) the deployment name. Each tries an exact match, then the longest prefix.
- `usd = ((input - cached - cache_write) * input_price + cached * cached_price + cache_write * cache_write_price + output * output_price) / 1e6`, rounded to 6 places.
- No price: `usd=None`, `note="no price for <model>"`. Not an error.
- Cost covers every billed attempt: retries that returned a reply, repair, parameter fallback.
- The example config ships placeholder prices marked to be checked against the Azure price sheet.

## 8. Config, logging and security

All settings live in one JSON file that holds the key and stays out of git. Environment variables override it.

```json
{
  "azure_endpoint": "https://<resource>.services.ai.azure.com/",
  "auth_method": "api_key",
  "azure_api_key": "<key>",
  "entra_scope": "https://cognitiveservices.azure.com/.default",
  "anthropic_version": "2023-06-01",
  "timeout_s": 60,
  "max_retries": 3,
  "repair_retries": 1,
  "temperature": 0,
  "max_tokens": 1024,
  "allow_unredacted": false,
  "verbose": false,
  "redaction": { "...": "see 5.10" },
  "deployments": { "prod-coding-gpt4o": "gpt-4o" },
  "prices": { "gpt-4o": {"input": 2.5, "cached": 1.25, "output": 10.0} }
}
```

- `RouterConfig` is a Pydantic model with `extra="forbid"`. An unknown key raises `ValueError` at construction, the only place the package raises.
- Load order: explicit `RouterConfig(...)`, else the `MODEL_ROUTER_CONFIG` path, else `model_router/router_config.json`. Then apply `AZURE_AI_ENDPOINT`, `AZURE_AI_API_KEY`, `MODEL_ROUTER_AUTH`.
- `azure_api_key` is a `SecretStr`. `config.safe()` returns settings without secrets.
- `allow_unredacted: false`: `redact=False` with attachments returns `kind=config`.

**Logging (`common/logging.py`)**

- Logger `model_router`; no `print`.
- `verbose: true` logs `result.summary()` at INFO: model, redaction counts, redacted text sent, answer, tokens, cost, latency. Otherwise one DEBUG line per call.
- Errors log at WARNING with `kind`, `http_status`, attempts. Never the request body.
- A call with `restore_phi=True` logs only `redaction`, `usage`, `cost` and `error`, because its `text` holds real PHI.

**Security rules (each MUST have a test)**

1. Original user text, attachments, `KnownPHI`, the vault and `found_phi()` never appear in `to_dict()`, `summary()`, `repr()`, log records or exception messages.
2. With redaction on, the HTTP body contains no `KnownPHI` value in any variant (checked by intercepting the body with `httpx.MockTransport`).
3. A redaction exception results in zero HTTP requests.
4. `system`, `documents` and schema descriptions are not redacted. The router logs a one-time warning if D1 finds a known value in them.
5. `restore_phi` runs only after the response arrives and changes only the local result.

## 9. Tests and acceptance

All tests run offline with `pytest -q`. Providers are tested against `httpx.MockTransport`. A live smoke test is opt-in with `MODEL_ROUTER_LIVE=1`.

**Redaction cases (minimum; also stored in `tests/fixtures/notes/`)**

| Request details | Input | Expected sent text |
| --- | --- | --- |
| none | `Get all Medical records for Abhinav - Ph: 8105674887` | `Get all Medical records for [NAME_1] - Ph: [PHONE_1]` |
| `firstname=Abhinav, givenname=Kumar` | `Records for ABHINAV KUMAR, call +91 81056 74887` | `Records for [NAME_1], call [PHONE_1]` |
| none | `Patient: Maria J. Gonzalez DOB: 03/14/1980 MRN: 0012742400` | `Patient: [NAME_1] DOB: [DOB_1] MRN: [MRN_1]` |
| `firstname=Maria, lastname=Gonzalez` | `GONZALEZ, MARIA seen on 2026-11-02` | `[NAME_1] seen on 2026-11-02` |
| `dob=1980-03-14` | `born on 14 March 1980`, `14-Mar-80` | `born on [DOB_1]`, `[DOB_1]` |
| `mrn=12742400` | `MRN 1274 2400` | `MRN [MRN_1]` |
| none | `Send results to a.k@example.com, SSN 123-45-6789` | `Send results to [EMAIL_1], SSN [SSN_1]` |
| none | `Pt: RAO, SURESH \| Age 62 \| M \| Mob 98450 12345` | `Pt: [NAME_1] \| Age 62 \| M \| Mob [PHONE_1]` |
| none | `Will review with Dr. Rao on May 3` | `Will review with Dr. [NAME_1] on May 3` |
| none | `Metformin 500 mg, LOINC 4548-4, CPT 83036, GSD measure` | unchanged |
| same person in user and attachment | — | same `[NAME_1]` in both |
| D1 monkeypatched to miss while the value remains | — | `kind=redaction`, zero HTTP requests |
| `name_engine=spacy_sm`, model missing | — | `kind=redaction` |

Add 20+ synthetic notes. Use made-up identities only. Cover Indian and US names, phone formats and ID styles.

**Router tests**

- Both providers: plain text, structured success, invalid then repaired, invalid twice (`format`), truncated, refusal.
- 429 with `retry-after` then 200; retries exhausted (`rate_limited`); 404 (`not_deployed`); 401 (`auth_error`); 400 naming `temperature` then 200.
- Prompt order: documents in system, attachments before the question, notice only when something was redacted.
- Usage and cost summed across attempts; price lookup via `reported_model`, `deployments` map, then deployment name.
- `found_phi()` and `restore_phi`; security rules 1–5.

**Acceptance**

- [ ] `pytest -q` passes with no network.
- [ ] `bench_redaction.py`: warm p95 under 20 ms for a 2,000-character note; cold start under 2 s with `preload_ner`.
- [ ] `python -m model_router redact "..."` prints redacted text and counts as JSON and exits 0.
- [ ] Live smoke test passes for one `gpt-*` and one `claude-*` deployment with a structured response.
- [ ] README covers setup, the 5 security rules, and documents versus attachments.

## 10. Build order

Work top to bottom. Each step ends with its tests passing.

- [ ] 1\. `common/schemas.py`, `common/config.py`: models, loading, env overrides, `safe()`, `KnownPHI.from_request`.
- [ ] 2\. `redaction/dates.py`, `spans.py`, `vault.py`.
- [ ] 3\. `detectors/known.py` (D1) and `detectors/context.py` (D2), then `leak.py`, then the `Redactor` pipeline. Make the section 9 redaction table pass.
- [ ] 4\. `detectors/gazetteer.py` (D5) with its data files, then `names_ner.py` (D4), then `phileas_det.py` (D3). Re-run all redaction tests after each.
- [ ] 5\. `prompt.py` and `structured.py`.
- [ ] 6\. `common/http.py`, `common/auth.py`, `common/pricing.py`, `common/logging.py`.
- [ ] 7\. `providers/base.py`, `azure_openai.py`, `azure_claude.py`.
- [ ] 8\. `router.py` and `api.py`, with MockTransport tests and security rules.
- [ ] 9\. `__main__.py` CLI, `bench_redaction.py`, README, live smoke test.
