"""The SOP folder (sops/ at the top of the repo, or INCLUSION_API_SOP_DIR):

    sops/general/                          every request that names an EHR
    sops/33333333/                         EHR ID 33333333; aliases.txt in it lists other names for it (cerner)
    sops/33333333/document_types.json      that EHR's document-type master (optional)
    sops/33333333/facilities/22222227/     hospital or facility 22222227 on that EHR (optional)
    sops/33333333/facilities/22222227/clients/client-a/   client "Client A" at that facility (optional)

bot_format.json at any level shapes the retrieval bot's JSON (see bot_format.py).

Drop SOP files in: .md, .txt, .pdf, .docx, .doc or .json (an SOP exported from a database: {"title",
"content"}, a list of them, or any JSON), and pictures: .png, .jpg, .gif or .webp. The pictures in a .docx or PDF
(screenshots of a tab, a scanned page) and picture files go to the model as images, next to the text; SOPs hold
no patient details, so neither is redacted. Setting and master files are not SOPs. The SOPs apply from the general to the specific: general, EHR,
facility, client, each folder's files in name order; a later SOP wins where they differ. A new folder is a new
EHR, facility or client. A client folder is the client ID, or the client name in lower case with dashes.
README files are not SOPs. Files are read on each request, so an added or edited SOP applies without a restart.

request_type.txt, at the EHR, facility or client level (the most specific one is used), holds fhir or browser:
how records are retrieved there. It wins over the request's request_type.

document_types.json is the master list of document types: for FHIR the types with their LOINC codes, for a
browser EHR the tabs the bot opens. The EHR level holds the full list; a facility or client document_types.json
changes items of it by name (only the fields it sets) and cannot add names the EHR's list does not have:

    {"kind": "document_types", "ehr": "33333333", "ehr_name": "Cerner", "facility_id": null,
     "facility_name": null, "client": null, "description": "...", "exclude_keywords": [...every item...],
     "items": [{"name", "category", "include", "loinc", "subtypes", "description", "reason", "instructions",
                "exclude_keywords"}]}

subtypes are the specific titles a type covers (Cerner's "ED Triage - Adult" under "Emergency Department Note"):
the model matches by them, and the answer returns them so a robot knows what to search for.

Without a document or tab list in the request, the answer uses the names (and for FHIR the LOINC codes) of the
included items; the others are excluded without the model, with their reason.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

import base64
import zipfile

from model_router import Doc, Image
from router_api.files import FileError, extract_text

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "sops"
GENERAL = "general"
FACILITIES = "facilities"
CLIENTS = "clients"
ALIASES = "aliases.txt"
MASTER = "document_types.json"
REQUEST_TYPES_FILE = "request_types.json"
REQUEST_TYPE = "request_type.txt"
BOT_FORMAT = "bot_format.json"
REQUEST_TYPES = ("fhir", "browser")
# setting and master files of a folder: never sent as SOPs
SETTINGS = {ALIASES, REQUEST_TYPE, MASTER, REQUEST_TYPES_FILE, BOT_FORMAT}
SUFFIXES = (".md", ".txt", ".pdf", ".docx", ".doc", ".json")
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp"}
MIN_IMAGE_BYTES = 3 * 1024   # smaller ones are icons and lines, not content
MAX_IMAGE_BYTES = 5 * 1024 * 1024
DOC_READERS = (("antiword", []), ("textutil", ["-convert", "txt", "-stdout"]))   # old Word: Linux, then macOS
FOLDER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
MAX_BYTES = 10 * 1024 * 1024


class UnknownEhr(ValueError):
    pass


class SopError(ValueError):
    pass


class NoRequestType(ValueError):
    pass


class MasterItem(BaseModel):
    """One entry of document_types.json."""
    model_config = ConfigDict(extra="forbid")

    name: str
    category: str = ""
    include: bool = True
    loinc: list[str] = []
    subtypes: list[str] = []
    description: str | None = None
    reason: str | None = None
    instructions: str | None = None
    exclude_keywords: list[str] = []   # titles with any of these words are left out


class MasterFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["document_types"]
    ehr: str | None = None
    ehr_name: str | None = None
    facility_id: str | None = None
    facility_name: str | None = None
    client: str | None = None
    description: str | None = None
    exclude_keywords: list[str] = []   # for every item of this file
    items: list[MasterItem]


class RequestTypeRow(BaseModel):
    """One row of request_types.json: the date range for an ROI request type."""
    model_config = ConfigDict(extra="forbid")

    name: str
    billing_type: str | None = None
    years: int | None = None
    dob_to_present: bool = False
    latest: str | None = None
    counted_from: str | None = None
    if_none_found: str | None = None


class RequestTypes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["request_types"]
    ehr: str | None = None
    ehr_name: str | None = None
    facility_id: str | None = None
    facility_name: str | None = None
    client: str | None = None
    description: str | None = None
    default_years: int = 5
    items: list[RequestTypeRow]

    def row(self, name: str | None) -> RequestTypeRow | None:
        wanted = (name or "").strip().lower()
        return next((r for r in self.items if r.name.lower() == wanted), None) if wanted else None


class MasterType(BaseModel):
    """One document type or tab of a master, as the decision uses it."""
    document_type: str
    loinc: list[str] = []
    sop_excluded: bool = False
    reason: str | None = None
    category: str = ""
    description: str | None = None
    instructions: str | None = None
    subtypes: list[str] = []
    exclude_keywords: list[str] = []
    source: str = ""
    is_tab: bool = False


class BotFormat(BaseModel):
    """bot_format.json: the JSON a retrieval bot takes, with placeholders the answer fills in (see bot_format.py)."""
    model_config = ConfigDict(extra="forbid")

    kind: Literal["bot_format"]
    ehr: str | None = None
    ehr_name: str | None = None
    facility_id: str | None = None
    client: str | None = None
    description: str | None = None
    date_format: str = "%m/%d/%Y"
    template: dict[str, Any]


def sop_dir() -> Path:
    return Path(os.environ.get("INCLUSION_API_SOP_DIR") or DEFAULT_DIR)


def _folders(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and FOLDER_NAME.match(p.name))


def _aliases(folder: Path) -> list[str]:
    path = folder / ALIASES
    if not path.is_file():
        return []
    return [line.strip().lower() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def ehrs() -> list[str]:
    """The EHRs with an SOP folder: their IDs, with their names."""
    return [f"{p.name} ({', '.join(_aliases(p))})" if _aliases(p) else p.name
            for p in _folders(sop_dir()) if p.name != GENERAL]


def _ehr_folder(ehr: str) -> Path:
    """The folder of an EHR given by its ID (33333333) or a name in its aliases.txt (cerner)."""
    wanted = ehr.strip().lower()
    for folder in _folders(sop_dir()):
        if folder.name == GENERAL:
            continue
        if folder.name.lower() == wanted or wanted in _aliases(folder):
            return folder
    raise UnknownEhr(f"ehr: no SOP folder for '{ehr}'; available: {', '.join(ehrs()) or 'none'}")


def _files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir()
                  if p.is_file() and p.suffix.lower() in SUFFIXES and not p.name.startswith((".", "~"))
                  and p.name.lower() not in SETTINGS and not p.stem.lower().startswith("readme"))


def _doc_text(path: Path, name: str) -> str:
    for tool, args in DOC_READERS:
        exe = shutil.which(tool)
        if exe is None:
            continue
        done = subprocess.run([exe, *args, str(path)], capture_output=True, timeout=60, check=False)
        text = done.stdout.decode("utf-8", errors="replace").strip()
        if done.returncode == 0 and text:
            return text
    raise SopError(f"SOP file {name}: cannot read old Word .doc here; save it as .docx or PDF")


def _json_docs(name: str, text: str) -> list[Doc]:
    """A JSON SOP, e.g. exported from a database: {"title", "content"}, a list of them, or any JSON as text."""
    try:
        data = json.loads(text)
    except ValueError:
        raise SopError(f"SOP file {name}: not valid JSON") from None
    entries = data if isinstance(data, list) else [data]
    if all(isinstance(e, dict) and isinstance(e.get("content"), str) for e in entries) and entries:
        return [Doc(title=f"{name}: {e.get('title') or i}", content=e["content"]) for i, e in enumerate(entries, 1)]
    return [Doc(title=name, content=json.dumps(data, indent=2, ensure_ascii=False))]


def _docs(root: Path, path: Path) -> list[Doc]:
    name = path.relative_to(root).as_posix()
    if path.stat().st_size > MAX_BYTES:
        raise SopError(f"SOP file {name} is larger than {MAX_BYTES // (1024 * 1024)} MB")
    if path.suffix.lower() == ".doc":
        return [Doc(title=name, content=_doc_text(path, name))]
    try:
        text = extract_text(path.read_bytes(), path.name)
    except FileError as e:
        if _pictures(path):   # a Word file or PDF of screenshots only: its images carry it
            return [Doc(title=name, content="(pictures only: see the reference images from this file)")]
        raise SopError(f"SOP file {name}: {e.detail}") from None
    return _json_docs(name, text) if path.suffix.lower() == ".json" else [Doc(title=name, content=text)]


def _docx_pictures(path: Path) -> list[tuple[str, str, bytes]]:
    try:
        with zipfile.ZipFile(path) as z:
            names = sorted(n for n in z.namelist() if n.startswith("word/media/"))
            return [(n.rsplit("/", 1)[-1], IMAGE_TYPES[Path(n).suffix.lower()], z.read(n))
                    for n in names if Path(n).suffix.lower() in IMAGE_TYPES]
    except (zipfile.BadZipFile, OSError):
        return []


def _pdf_pictures(path: Path) -> list[tuple[str, str, bytes]]:
    """The pictures pypdf can hand over without decoding (JPEG as stored; others need Pillow)."""
    try:
        from pypdf import PdfReader
        found = []
        for number, page in enumerate(PdfReader(str(path)).pages, 1):
            for picture in page.images:
                kind = IMAGE_TYPES.get(Path(picture.name).suffix.lower())
                if kind:
                    found.append((f"page {number} {picture.name}", kind, picture.data))
        return found
    except Exception:   # Pillow missing, an odd filter, a broken file: the text still goes
        return []


def _pictures(path: Path) -> list[tuple[str, str, bytes]]:
    """(name, media type, bytes) of the pictures in a SOP file, the file itself for a picture file."""
    suffix = path.suffix.lower()
    if suffix in IMAGE_TYPES:
        return [(path.name, IMAGE_TYPES[suffix], path.read_bytes())]
    if suffix == ".docx":
        return _docx_pictures(path)
    if suffix == ".pdf":
        return _pdf_pictures(path)
    return []


def library_images(ehr: str, facility_id: str | None = None, client: str | None = None,
                   limit: int = 16) -> list[Image]:
    """The pictures of the SOPs that apply, general to client; over the limit the most specific are kept."""
    root = sop_dir()
    levels = [root / GENERAL, *_levels(ehr, facility_id, client)]
    out: list[Image] = []
    for level in levels:
        files = sorted(p for p in level.iterdir() if p.is_file() and not p.name.startswith((".", "~"))
                       and p.suffix.lower() in (*IMAGE_TYPES, ".docx", ".pdf")) if level.is_dir() else []
        for path in files:
            name = path.relative_to(root).as_posix()
            for picture, kind, data in _pictures(path):
                if MIN_IMAGE_BYTES <= len(data) <= MAX_IMAGE_BYTES:
                    title = name if picture == path.name else f"{name}: {picture}"
                    out.append(Image(title=title, media_type=kind, data=base64.b64encode(data).decode()))
    return out[-limit:] if limit > 0 else []


class SopNotFound(LookupError):
    pass


def sop_file(relative: str) -> Path:
    """A file in the SOP folder by its path there (as sopDocuments names it). Nothing outside the folder,
    hidden, or of another file type."""
    root = sop_dir().resolve()
    name = relative.split(": ", 1)[0].strip().lstrip("/")   # "rules.json: Labs" is an entry of rules.json
    path = (root / name).resolve()
    inside = path != root and root in path.parents
    if (not inside or any(part.startswith((".", "~")) for part in Path(name).parts)
            or path.suffix.lower() not in (*SUFFIXES, *IMAGE_TYPES) or not path.is_file()):
        raise SopNotFound(name)
    return path


def sop_preview(relative: str) -> dict[str, Any]:
    """The file's text, as the model sees it: extracted from PDF and Word, JSON pretty-printed."""
    path = sop_file(relative)
    root = sop_dir().resolve()
    name = path.relative_to(root).as_posix()
    if path.stat().st_size > MAX_BYTES:
        raise SopError(f"SOP file {name} is larger than {MAX_BYTES // (1024 * 1024)} MB")
    suffix = path.suffix.lower()
    if suffix in IMAGE_TYPES:
        return {"path": name, "name": path.name, "type": "image", "bytes": path.stat().st_size, "original": True,
                "content": ""}
    if suffix == ".doc":
        text = _doc_text(path, name)
    else:
        try:
            text = extract_text(path.read_bytes(), path.name)
        except FileError as e:
            raise SopError(f"SOP file {name}: {e.detail}") from None
        if suffix == ".json":
            try:
                text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
            except ValueError:
                pass
    return {"path": name, "name": path.name, "type": suffix.lstrip("."), "bytes": path.stat().st_size,
            "original": suffix in (".pdf", ".docx", ".doc"), "content": text}


def folder_name(value: str | None) -> str | None:
    """'Client A' -> 'client-a'; None when nothing usable is left."""
    name = re.sub(r"[^a-z0-9_.-]+", "-", (value or "").strip().lower()).strip("-.")
    return name if name and FOLDER_NAME.match(name) else None


def _sub_folder(parent: Path | None, kind: str, key: str | None) -> Path | None:
    name = folder_name(key)
    if parent is None or name is None:
        return None
    folder = parent / kind / name
    return folder if folder.is_dir() else None


def _levels(ehr: str, facility_id: str | None, client: str | None) -> list[Path]:
    folder = _ehr_folder(ehr)
    facility = _sub_folder(folder, FACILITIES, facility_id)
    return [p for p in (folder, facility, _sub_folder(facility, CLIENTS, client)) if p]


def library_sops(ehr: str, facility_id: str | None = None, client: str | None = None) -> list[Doc]:
    """The general SOPs, the EHR's, the facility's, then the client's at that facility, where there are folders."""
    root = sop_dir()
    levels = [root / GENERAL, *_levels(ehr, facility_id, client)]
    return [doc for level in levels for p in _files(level) for doc in _docs(root, p)]


def _most_specific(ehr: str, facility_id: str | None, client: str | None, name: str) -> Path | None:
    return next((p / name for p in reversed(_levels(ehr, facility_id, client)) if (p / name).is_file()), None)


def request_type(ehr: str | None, facility_id: str | None = None, client: str | None = None,
                 given: str | None = None) -> str:
    """fhir or browser: the SOP folder's request_type.txt (client, facility, then EHR level), else the request's."""
    path = _most_specific(ehr, facility_id, client, REQUEST_TYPE) if ehr else None
    if path is None:
        if given:
            return given
        raise NoRequestType("retrievalType: give fhir or browser, or an ehr whose SOP folder has request_type.txt")
    value = path.read_text(encoding="utf-8").strip().lower()
    if value not in REQUEST_TYPES:
        raise SopError(f"{path.relative_to(sop_dir()).as_posix()}: expected fhir or browser")
    return value


def _read_master(path: Path) -> MasterFile:
    source = path.relative_to(sop_dir()).as_posix()
    try:
        return MasterFile.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValueError, ValidationError):
        raise SopError(f"{source}: expected {{\"kind\": \"document_types\", \"items\": [{{\"name\", \"include\", ...}}]}}") from None


def master(ehr: str, facility_id: str | None = None, client: str | None = None, *, tabs: bool = False
           ) -> list[MasterType]:
    """The document types of the EHR's document_types.json, changed by the facility's and then the client's.
    Each item's source is the most specific file that set it. Empty when no level has one."""
    paths = [p / MASTER for p in _levels(ehr, facility_id, client) if (p / MASTER).is_file()]
    merged: dict[str, tuple[dict[str, Any], str]] = {}
    for path in paths:
        source = path.relative_to(sop_dir()).as_posix()
        found = _read_master(path)
        for item in found.items:
            key = " ".join(item.name.lower().split())
            if merged and key not in merged and path != paths[0]:
                raise SopError(f"{source}: {item.name!r} is not in {paths[0].relative_to(sop_dir()).as_posix()}")
            fields = item.model_dump(include=item.model_fields_set)
            if found.exclude_keywords:
                fields["exclude_keywords"] = [*found.exclude_keywords, *item.exclude_keywords]
            old = merged.get(key, ({}, ""))[0]
            merged[key] = ({**old, **fields}, source)
    out = []
    for fields, source in merged.values():
        i = MasterItem(**fields)
        out.append(MasterType(document_type=i.name.strip(), loinc=i.loinc, sop_excluded=not i.include, reason=i.reason,
                              category=i.category, description=i.description, instructions=i.instructions,
                              subtypes=i.subtypes, exclude_keywords=list(dict.fromkeys(i.exclude_keywords)),
                              source=source, is_tab=tabs))
    return out


def most_specific_source(req: Any, name: str) -> str | None:
    """The SOP-folder path of the most specific file of that name for the request, e.g. its request_types.json."""
    path = _most_specific(req.ehr, req.facility_id, req.client, name)
    return path.relative_to(sop_dir()).as_posix() if path else None


def bot_format(ehr: str | None, facility_id: str | None = None, client: str | None = None
               ) -> tuple[BotFormat, str] | None:
    """The most specific bot_format.json and its path (the EHR's, facility's or client's, else general/), or None."""
    try:
        path = _most_specific(ehr, facility_id, client, BOT_FORMAT) if ehr else None
    except UnknownEhr:
        path = None
    if path is None and (sop_dir() / GENERAL / BOT_FORMAT).is_file():
        path = sop_dir() / GENERAL / BOT_FORMAT
    if path is None:
        return None
    source = path.relative_to(sop_dir()).as_posix()
    try:
        return BotFormat.model_validate_json(path.read_text(encoding="utf-8")), source
    except (ValueError, ValidationError):
        raise SopError(f"{source}: expected {{\"kind\": \"bot_format\", \"template\": {{...}}}}") from None


def request_types(ehr: str, facility_id: str | None = None, client: str | None = None) -> RequestTypes | None:
    """The most specific request_types.json: the date-range matrix by ROI request type."""
    path = _most_specific(ehr, facility_id, client, REQUEST_TYPES_FILE)
    if path is None:
        return None
    try:
        return RequestTypes.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValueError, ValidationError):
        source = path.relative_to(sop_dir()).as_posix()
        raise SopError(f"{source}: expected {{\"kind\": \"request_types\", \"items\": [{{\"name\", \"years\", ...}}]}}") from None


def document_types(ehr: str, facility_id: str | None = None, client: str | None = None) -> dict[str, Any]:
    """The master list for GET /v1/document-types: every document type (tab, for a browser EHR) with its setting."""
    folder = _ehr_folder(ehr)
    browser = request_type(ehr, facility_id, client, "fhir") == "browser"
    items = master(ehr, facility_id, client, tabs=browser)
    return {"ehr": folder.name, "names": _aliases(folder), "retrieval_type": "browser" if browser else "fhir",
            "sources": list(dict.fromkeys(m.source for m in items)),
            "items": [{"name": m.document_type, "category": m.category, "include": not m.sop_excluded,
                       "loinc": m.loinc, "subtypes": m.subtypes, "exclude_keywords": m.exclude_keywords,
                       "description": m.description, "reason": m.reason, "instructions": m.instructions,
                       "source": m.source} for m in items]}

