"""Safe PDF, DOCX, and TXT/Markdown document parsers & page-aware semantic chunker (Zone 3)."""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Sequence
from dataclasses import dataclass

MAX_ZIP_ENTRIES = 200
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50 MB zip-bomb cap
MAX_COMPRESSION_RATIO = 100.0
MAX_PDF_DECOMPRESSED_BYTES = 25 * 1024 * 1024  # 25 MB FlateDecode cap
SYNTHETIC_PAGE_CHARS = 3000

_XML_FORBIDDEN_DECL_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*$")
_PDF_STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.DOTALL)
_PDF_BT_ET_RE = re.compile(rb"BT(.*?)ET", re.DOTALL)
_PDF_TJ_RE = re.compile(rb"\((?:\\.|[^\\()])*\)\s*(?:Tj|'|\"|\b)")
_PDF_TJ_ARRAY_RE = re.compile(rb"\[(.*?)\]\s*TJ", re.DOTALL)
_PDF_LITERAL_RE = re.compile(rb"\(((?:\\.|[^\\()])*)\)")


class DocumentParseError(ValueError):
    """Raised when an uploaded document is malformed, unsupported, or violates safety limits."""


@dataclass(frozen=True)
class ParsedPage:
    """Single extracted document page with 1-based page number and optional heading."""

    page_number: int
    text: str
    section_heading: str | None = None


@dataclass(frozen=True)
class DocumentChunk:
    """Overlapping semantic chunk preserving exact page_number & section_heading provenance."""

    chunk_index: int
    page_number: int
    section_heading: str | None
    content: str
    token_estimate: int


def _estimate_tokens(text: str) -> int:
    words = text.split()
    return max(1, int(round(len(words) * 1.3))) if words else 0


def _extract_heading_from_text(text: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        m = _MD_HEADING_RE.match(stripped)
        if m:
            return m.group(1).strip()[:255]
        if len(stripped) <= 90 and stripped.isupper() and any(ch.isalpha() for ch in stripped):
            return stripped[:255]
        break
    return None


def _parse_txt_pages(data: bytes) -> list[ParsedPage]:
    raw_text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").strip()
    if not raw_text:
        raise DocumentParseError("Document contains no extractable text.")

    pages: list[ParsedPage] = []
    if "\f" in raw_text:
        raw_parts = [p.strip() for p in raw_text.split("\f") if p.strip()]
        for idx, part in enumerate(raw_parts, start=1):
            pages.append(
                ParsedPage(
                    page_number=idx,
                    text=part,
                    section_heading=_extract_heading_from_text(part),
                )
            )
        return pages

    # Synthetic page breaks every ~3,000 characters on paragraph/line boundaries
    current_heading: str | None = None
    buf: list[str] = []
    buf_len = 0
    page_num = 1
    for para in raw_text.split("\n\n"):
        clean_para = para.strip()
        if not clean_para:
            continue
        maybe_heading = _extract_heading_from_text(clean_para)
        if maybe_heading:
            current_heading = maybe_heading
        if buf and buf_len + len(clean_para) > SYNTHETIC_PAGE_CHARS:
            pages.append(
                ParsedPage(
                    page_number=page_num,
                    text="\n\n".join(buf),
                    section_heading=current_heading,
                )
            )
            page_num += 1
            buf = [clean_para]
            buf_len = len(clean_para)
        else:
            buf.append(clean_para)
            buf_len += len(clean_para) + 2

    if buf:
        pages.append(
            ParsedPage(
                page_number=page_num,
                text="\n\n".join(buf),
                section_heading=current_heading,
            )
        )
    return pages


def _parse_docx_pages(data: bytes) -> list[ParsedPage]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise DocumentParseError("Invalid DOCX archive.") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise DocumentParseError("DOCX archive exceeds maximum allowed entry count.")
        total_uncompressed = 0
        for info in infos:
            if info.filename.startswith("/") or ".." in info.filename.split("/"):
                raise DocumentParseError("DOCX archive contains unsafe member path.")
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                raise DocumentParseError("DOCX uncompressed size exceeds safety limit.")
            if (
                info.compress_size > 0
                and (info.file_size / info.compress_size) > MAX_COMPRESSION_RATIO
            ):
                raise DocumentParseError("DOCX compression ratio exceeds zip-bomb safety limit.")

        if "word/document.xml" not in zf.namelist():
            raise DocumentParseError("DOCX archive is missing word/document.xml.")
        xml_bytes = zf.read("word/document.xml")

    # Guard against XXE / Billion Laughs XML entity expansion
    if _XML_FORBIDDEN_DECL_RE.search(xml_bytes):
        raise DocumentParseError("DOCX XML contains disallowed DOCTYPE or ENTITY declarations.")

    try:
        root = ET.fromstring(xml_bytes)  # noqa: S314 (DOCTYPE/ENTITY explicitly blocked above)
    except ET.ParseError as exc:
        raise DocumentParseError("Malformed DOCX document XML.") from exc

    ns_w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    pages: list[ParsedPage] = []
    current_paras: list[str] = []
    current_chars = 0
    current_heading: str | None = None
    page_num = 1

    def _flush_page() -> None:
        nonlocal page_num, current_paras, current_chars
        if current_paras:
            pages.append(
                ParsedPage(
                    page_number=page_num,
                    text="\n\n".join(current_paras),
                    section_heading=current_heading,
                )
            )
            page_num += 1
            current_paras = []
            current_chars = 0

    for para in root.iter(f"{ns_w}p"):
        has_page_break = False
        for br in para.iter(f"{ns_w}br"):
            if br.attrib.get(f"{ns_w}type") == "page":
                has_page_break = True
        if para.find(f".//{ns_w}lastRenderedPageBreak") is not None:
            has_page_break = True

        style_el = para.find(f".//{ns_w}pStyle")
        style_val = style_el.attrib.get(f"{ns_w}val", "") if style_el is not None else ""
        is_heading = style_val.lower().startswith("heading")

        texts = [t.text for t in para.iter(f"{ns_w}t") if t.text]
        line = "".join(texts).strip()

        if has_page_break and current_paras:
            _flush_page()

        if line:
            if is_heading:
                current_heading = line[:255]
            if current_paras and current_chars + len(line) > SYNTHETIC_PAGE_CHARS:
                _flush_page()
            current_paras.append(line)
            current_chars += len(line) + 2

    _flush_page()
    if not pages:
        raise DocumentParseError("DOCX contains no extractable text.")
    return pages


def _unescape_pdf_literal(raw: bytes) -> str:
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == 92 and i + 1 < n:  # backslash
            nxt = raw[i + 1]
            if nxt == ord("n"):
                out.append(10)
                i += 2
            elif nxt == ord("r"):
                out.append(13)
                i += 2
            elif nxt == ord("t"):
                out.append(9)
                i += 2
            elif nxt in (ord("("), ord(")"), ord("\\")):
                out.append(nxt)
                i += 2
            elif ord("0") <= nxt <= ord("7"):
                oct_digits = bytes([nxt])
                j = i + 2
                while j < n and len(oct_digits) < 3 and ord("0") <= raw[j] <= ord("7"):
                    oct_digits += bytes([raw[j]])
                    j += 1
                out.append(int(oct_digits, 8) & 0xFF)
                i = j
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(ch)
            i += 1
    return out.decode("utf-8", errors="replace")


def _extract_text_from_pdf_stream(stream_bytes: bytes) -> str:
    fragments: list[str] = []
    for bt_match in _PDF_BT_ET_RE.finditer(stream_bytes):
        block = bt_match.group(1)
        block_parts: list[str] = []
        # Extract both array TJ and single-string Tj operators in order
        for arr_match in _PDF_TJ_ARRAY_RE.finditer(block):
            arr_body = arr_match.group(1)
            piece = "".join(
                _unescape_pdf_literal(m.group(1)) for m in _PDF_LITERAL_RE.finditer(arr_body)
            )
            if piece.strip():
                block_parts.append(piece.strip())
        if not block_parts:
            for lit_match in _PDF_TJ_RE.finditer(block):
                inner = _PDF_LITERAL_RE.search(lit_match.group(0))
                if inner:
                    text_val = _unescape_pdf_literal(inner.group(1)).strip()
                    if text_val:
                        block_parts.append(text_val)
        if block_parts:
            fragments.append(" ".join(block_parts))
    return "\n".join(fragments).strip()


def _parse_pdf_pages(data: bytes) -> list[ParsedPage]:
    if not data.startswith(b"%PDF-"):
        raise DocumentParseError("Invalid PDF header.")

    pages: list[ParsedPage] = []
    total_decompressed = 0
    page_num = 1

    for match in _PDF_STREAM_RE.finditer(data):
        raw_stream = match.group(1)
        stream_data = raw_stream
        # Attempt zlib FlateDecode when stream appears compressed
        if b"BT" not in raw_stream:
            try:
                decomp = zlib.decompressobj()
                inflated = decomp.decompress(raw_stream, MAX_PDF_DECOMPRESSED_BYTES + 1)
                total_decompressed += len(inflated)
                if total_decompressed > MAX_PDF_DECOMPRESSED_BYTES:
                    raise DocumentParseError("PDF decompressed stream exceeds safety limit.")
                stream_data = inflated
            except zlib.error:
                stream_data = raw_stream

        extracted = _extract_text_from_pdf_stream(stream_data)
        if extracted:
            pages.append(
                ParsedPage(
                    page_number=page_num,
                    text=extracted,
                    section_heading=_extract_heading_from_text(extracted),
                )
            )
            page_num += 1

    if not pages:
        # Fallback: scan top-level BT..ET blocks in uncompressed minimal PDFs
        fallback = _extract_text_from_pdf_stream(data)
        if fallback:
            pages.append(
                ParsedPage(
                    page_number=1,
                    text=fallback,
                    section_heading=_extract_heading_from_text(fallback),
                )
            )

    if not pages:
        raise DocumentParseError("PDF contains no extractable text.")
    return pages


def parse_document_bytes(
    *,
    filename: str,
    mime_type: str,
    data: bytes,
) -> list[ParsedPage]:
    """Parse PDF, DOCX, or TXT/Markdown bytes into 1-based page-numbered sections."""
    norm_mime = mime_type.strip().lower()
    norm_name = filename.strip().lower()

    if norm_mime == "application/pdf" or norm_name.endswith(".pdf"):
        return _parse_pdf_pages(data)
    if (
        norm_mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        or norm_name.endswith(".docx")
    ):
        return _parse_docx_pages(data)
    if norm_mime in {"text/plain", "text/markdown"} or norm_name.endswith((".txt", ".md")):
        return _parse_txt_pages(data)

    raise DocumentParseError(
        f"Unsupported document format '{mime_type}'. Allowed formats: PDF, DOCX, TXT."
    )


def chunk_document_pages(
    pages: Sequence[ParsedPage],
    *,
    target_tokens: int = 500,
    overlap_tokens: int = 80,
) -> list[DocumentChunk]:
    """Split parsed pages into overlapping semantic chunks preserving page & heading provenance."""
    target_words = max(40, int(target_tokens / 1.3))
    overlap_words = max(0, min(int(overlap_tokens / 1.3), target_words // 2))
    step = max(1, target_words - overlap_words)

    chunks: list[DocumentChunk] = []
    chunk_idx = 0
    for page in pages:
        words = page.text.split()
        if not words:
            continue
        if len(words) <= target_words:
            content = " ".join(words)
            chunks.append(
                DocumentChunk(
                    chunk_index=chunk_idx,
                    page_number=page.page_number,
                    section_heading=page.section_heading,
                    content=content,
                    token_estimate=_estimate_tokens(content),
                )
            )
            chunk_idx += 1
            continue

        start = 0
        while start < len(words):
            window = words[start : start + target_words]
            content = " ".join(window)
            chunks.append(
                DocumentChunk(
                    chunk_index=chunk_idx,
                    page_number=page.page_number,
                    section_heading=page.section_heading,
                    content=content,
                    token_estimate=_estimate_tokens(content),
                )
            )
            chunk_idx += 1
            if start + target_words >= len(words):
                break
            start += step

    return chunks
