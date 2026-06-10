"""Parse .docx and exported Google Docs content."""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.text.paragraph import Paragraph

logger = logging.getLogger("exnoos-blog-agent")


@dataclass(frozen=True)
class ParsedDocument:
    title: str
    raw_text: str
    structured_text: str


def _paragraph_kind(paragraph: Paragraph) -> str:
    style_name = (paragraph.style.name or "").lower() if paragraph.style else ""
    if "heading" in style_name:
        return "heading"
    return "paragraph"


def parse_docx_bytes(content: bytes, fallback_title: str) -> ParsedDocument:
    document = Document(io.BytesIO(content))

    lines: list[str] = []
    structured_lines: list[str] = []

    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue

        kind = _paragraph_kind(paragraph)
        if kind == "heading":
            structured_lines.append(f"## {text}")
        else:
            structured_lines.append(text)
        lines.append(text)

    title = _extract_title(document, lines, fallback_title)
    raw_text = "\n\n".join(lines).strip()
    structured_text = "\n\n".join(structured_lines).strip()

    if not raw_text:
        raise ValueError("Document contains no readable text")

    logger.info(
        "Parsed document '%s': %d characters, %d paragraphs",
        title,
        len(raw_text),
        len(lines),
    )

    return ParsedDocument(title=title, raw_text=raw_text, structured_text=structured_text)


def _extract_title(document: Document, lines: list[str], fallback_title: str) -> str:
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style_name = (paragraph.style.name or "").lower() if paragraph.style else ""
        if "title" in style_name or "heading 1" in style_name or "heading1" in style_name:
            return text
        break

    if lines:
        first = lines[0]
        if len(first) <= 120:
            return first

    cleaned_fallback = fallback_title
    for suffix in (".docx", ".doc"):
        if cleaned_fallback.lower().endswith(suffix):
            cleaned_fallback = cleaned_fallback[: -len(suffix)]
    return cleaned_fallback.strip() or "Unbenannter Beitrag"
