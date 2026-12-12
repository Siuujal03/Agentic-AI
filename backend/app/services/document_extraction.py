from __future__ import annotations

import asyncio
from pathlib import PurePath

import pymupdf
from fastapi import UploadFile

from app.core.errors import DomainValidationError

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_EXTRACTED_CHARACTERS = 100_000
MAX_PDF_PAGES = 500


async def extract_uploaded_document(upload: UploadFile) -> str:
    filename = upload.filename or ""
    suffix = PurePath(filename).suffix.lower()
    if suffix not in {".pdf", ".txt"}:
        raise DomainValidationError(
            "UNSUPPORTED_DOCUMENT_TYPE", "Only PDF and UTF-8 text documents are supported."
        )

    content = await upload.read(MAX_DOCUMENT_BYTES + 1)
    if len(content) > MAX_DOCUMENT_BYTES:
        raise DomainValidationError(
            "DOCUMENT_TOO_LARGE",
            f"Uploaded documents may not exceed {MAX_DOCUMENT_BYTES} bytes.",
        )

    if suffix == ".pdf":
        extracted = await asyncio.to_thread(_extract_pdf_text, content)
    else:
        try:
            extracted = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise DomainValidationError(
                "INVALID_TEXT_DOCUMENT", "Text documents must be UTF-8 encoded."
            ) from exc

    extracted = extracted.strip()
    if not extracted:
        raise DomainValidationError(
            "EMPTY_DOCUMENT", "The uploaded document did not contain extractable text."
        )
    if len(extracted) > MAX_EXTRACTED_CHARACTERS:
        raise DomainValidationError(
            "DOCUMENT_TEXT_TOO_LARGE",
            f"Extracted document text may not exceed {MAX_EXTRACTED_CHARACTERS} characters.",
        )
    return extracted


def _extract_pdf_text(content: bytes) -> str:
    try:
        with pymupdf.open(stream=content, filetype="pdf") as document:
            if len(document) > MAX_PDF_PAGES:
                raise DomainValidationError(
                    "PDF_TOO_MANY_PAGES",
                    f"PDF documents may not exceed {MAX_PDF_PAGES} pages.",
                )
            page_text: list[str] = []
            total_characters = 0
            for page in document:
                extracted = page.get_text("text")
                if not isinstance(extracted, str):
                    raise DomainValidationError(
                        "INVALID_PDF", "PDF text extraction returned an unsupported value."
                    )
                total_characters += len(extracted)
                if total_characters > MAX_EXTRACTED_CHARACTERS:
                    message = "Extracted document text exceeds the configured character limit."
                    raise DomainValidationError("DOCUMENT_TEXT_TOO_LARGE", message)
                page_text.append(extracted)
            return "\n".join(page_text)
    except (pymupdf.FileDataError, RuntimeError, ValueError) as exc:
        raise DomainValidationError("INVALID_PDF", "The uploaded PDF could not be read.") from exc
