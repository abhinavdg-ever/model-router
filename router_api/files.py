"""Uploaded files to text. Text formats, PDF (text layer, via pypdf) and DOCX (standard library).

Scanned PDFs and images have no text layer and are refused: OCR is out of scope.
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import PurePath
from xml.etree import ElementTree

from fastapi import HTTPException, UploadFile, status

from model_router import Doc

TEXT_TYPES = {".txt", ".text", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".log", ".hl7", ".yaml",
              ".yml", ".ccd", ".cda"}
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
CHUNK = 1024 * 1024


class FileError(HTTPException):
    def __init__(self, code: int, filename: str, reason: str) -> None:
        super().__init__(code, f"{PurePath(filename).name}: {reason}")


async def read_limited(upload: UploadFile, max_bytes: int) -> bytes:
    data = bytearray()
    while chunk := await upload.read(CHUNK):
        data += chunk
        if len(data) > max_bytes:
            raise FileError(413, upload.filename or "file",
                            f"larger than {max_bytes // (1024 * 1024)} MB")
    return bytes(data)


def _decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _pdf_text(data: bytes, name: str) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise FileError(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, name, "PDF support needs pypdf") from None
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise FileError(422, name, "encrypted PDF")
        return "\n\n".join(page.extract_text() or "" for page in reader.pages)
    except FileError:
        raise
    except Exception as e:
        raise FileError(422, name, f"unreadable PDF ({type(e).__name__})") from None


def _docx_text(data: bytes, name: str) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = ElementTree.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError):
        raise FileError(422, name, "unreadable DOCX") from None
    paragraphs = []
    for p in root.iter(f"{WORD_NS}p"):
        parts = [t.text or "" for t in p.iter() if t.tag in (f"{WORD_NS}t", f"{WORD_NS}tab")]
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs)


def extract_text(data: bytes, filename: str) -> str:
    suffix = PurePath(filename).suffix.lower()
    if suffix == ".pdf" or data[:5] == b"%PDF-":
        text = _pdf_text(data, filename)
    elif suffix == ".docx":
        text = _docx_text(data, filename)
    elif suffix in TEXT_TYPES or not suffix:
        text = _decode(data)
    else:
        raise FileError(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, filename,
                        f"unsupported type {suffix}; use text, PDF or DOCX")
    text = re.sub(r"[ \t]+\n", "\n", text).strip()
    if not text:
        raise FileError(422, filename,
                        "no text found (a scanned PDF or image needs OCR first)")
    return text


async def to_docs(uploads: list[UploadFile] | None, max_bytes: int) -> list[Doc]:
    docs = []
    for upload in uploads or []:
        name = PurePath(upload.filename or "file").name
        docs.append(Doc(title=name, content=extract_text(await read_limited(upload, max_bytes), name)))
    return docs
