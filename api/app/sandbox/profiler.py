"""Safe CSV/XLSX tabular profiler & OOXML cleaned.xlsx generator (Zone 3 / Zone 5)."""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Sequence
from typing import Any
from xml.sax.saxutils import escape

from ..core.redaction import redact_string

MAX_ZIP_ENTRIES = 200
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100.0
MAX_PROFILE_ROWS = 20_000
_XML_FORBIDDEN_DECL_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_CELL_COL_RE = re.compile(r"^([A-Z]+)")


class TabularParseError(ValueError):
    """Raised when a CSV or XLSX file is malformed, unsupported, or unsafe."""


def _col_letters_to_index(letters: str) -> int:
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _col_index_to_letters(idx: int) -> str:
    n = idx + 1
    out: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(ord("A") + rem))
    return "".join(reversed(out))


def _coerce_scalar(raw: Any) -> Any:
    if raw is None:
        return None
    s = str(raw).strip()
    if s == "":
        return None
    low = s.lower()
    if low in {"true", "false"}:
        return low == "true"
    try:
        if "." in s or "e" in low:
            return float(s)
        return int(s)
    except ValueError:
        return redact_string(s)


def _parse_csv(data: bytes) -> tuple[list[str], list[dict[str, Any]]]:
    text_body = data.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text_body))
    if not reader.fieldnames:
        raise TabularParseError("CSV file contains no header row.")
    headers = [redact_string(str(h).strip()) or f"col_{i}" for i, h in enumerate(reader.fieldnames)]
    rows: list[dict[str, Any]] = []
    for raw_row in reader:
        if len(rows) >= MAX_PROFILE_ROWS:
            break
        row_dict: dict[str, Any] = {}
        for orig_h, clean_h in zip(reader.fieldnames, headers, strict=True):
            row_dict[clean_h] = _coerce_scalar(raw_row.get(orig_h))
        rows.append(row_dict)
    return headers, rows


def _parse_xlsx(data: bytes) -> tuple[list[str], list[dict[str, Any]]]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise TabularParseError("Invalid XLSX archive.") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise TabularParseError("XLSX archive exceeds maximum entry count.")
        total_size = 0
        for info in infos:
            if info.filename.startswith("/") or ".." in info.filename.split("/"):
                raise TabularParseError("XLSX archive contains unsafe member path.")
            total_size += info.file_size
            if total_size > MAX_UNCOMPRESSED_BYTES:
                raise TabularParseError("XLSX uncompressed size exceeds safety limit.")
            if (
                info.compress_size > 0
                and (info.file_size / info.compress_size) > MAX_COMPRESSION_RATIO
            ):
                raise TabularParseError("XLSX compression ratio exceeds zip-bomb safety limit.")

        names = set(zf.namelist())
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_bytes = zf.read("xl/sharedStrings.xml")
            if _XML_FORBIDDEN_DECL_RE.search(ss_bytes):
                raise TabularParseError("XLSX sharedStrings.xml contains disallowed declarations.")
            ss_root = ET.fromstring(ss_bytes)  # noqa: S314 (DOCTYPE/ENTITY blocked above)
            for si in ss_root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    parts = [
                        t.text
                        for t in si.iter()
                        if (t.tag.endswith("}t") or t.tag == "t") and t.text
                    ]
                    shared_strings.append("".join(parts))

        sheet_name = next(
            (
                n
                for n in sorted(names)
                if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
            ),
            None,
        )
        if sheet_name is None:
            raise TabularParseError("XLSX archive is missing worksheet XML.")
        sheet_bytes = zf.read(sheet_name)
        if _XML_FORBIDDEN_DECL_RE.search(sheet_bytes):
            raise TabularParseError("XLSX worksheet XML contains disallowed declarations.")
        sheet_root = ET.fromstring(sheet_bytes)  # noqa: S314 (DOCTYPE/ENTITY blocked above)

    matrix: list[list[Any]] = []
    for row_el in sheet_root.iter():
        if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
            continue
        if len(matrix) >= MAX_PROFILE_ROWS + 1:
            break
        row_cells: dict[int, Any] = {}
        max_col = -1
        for cell in row_el:
            if not (cell.tag.endswith("}c") or cell.tag == "c"):
                continue
            ref = cell.attrib.get("r", "")
            m = _CELL_COL_RE.match(ref)
            col_idx = _col_letters_to_index(m.group(1)) if m else (max_col + 1)
            max_col = max(max_col, col_idx)
            cell_type = cell.attrib.get("t", "")
            val: Any = None
            if cell_type == "inlineStr":
                texts = [
                    t.text for t in cell.iter() if (t.tag.endswith("}t") or t.tag == "t") and t.text
                ]
                val = "".join(texts)
            else:
                v_el = next((ch for ch in cell if ch.tag.endswith("}v") or ch.tag == "v"), None)
                if v_el is not None and v_el.text is not None:
                    if cell_type == "s":
                        s_idx = int(v_el.text)
                        val = shared_strings[s_idx] if 0 <= s_idx < len(shared_strings) else ""
                    elif cell_type == "b":
                        val = v_el.text == "1"
                    else:
                        val = v_el.text
            row_cells[col_idx] = _coerce_scalar(val)
        if max_col >= 0:
            matrix.append([row_cells.get(i) for i in range(max_col + 1)])

    if not matrix:
        raise TabularParseError("XLSX worksheet contains no rows.")
    headers = [
        redact_string(str(h).strip()) if h is not None and str(h).strip() else f"col_{i}"
        for i, h in enumerate(matrix[0])
    ]
    rows: list[dict[str, Any]] = []
    for r in matrix[1:]:
        row_dict = {headers[i]: (r[i] if i < len(r) else None) for i in range(len(headers))}
        rows.append(row_dict)
    return headers, rows


def parse_tabular_rows(
    *,
    filename: str,
    mime_type: str,
    data: bytes,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Parse CSV or XLSX bytes into (headers, row_dicts)."""
    low_mime = mime_type.strip().lower()
    low_name = filename.strip().lower()
    if low_mime == "text/csv" or low_name.endswith(".csv"):
        return _parse_csv(data)
    if (
        low_mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        or low_name.endswith(".xlsx")
    ):
        return _parse_xlsx(data)
    raise TabularParseError(
        f"Unsupported tabular format '{mime_type}'. Allowed formats: CSV, XLSX."
    )


def _infer_dtype(values: Sequence[Any]) -> str:
    non_null = [v for v in values if v is not None]
    if not non_null:
        return "empty"
    if all(isinstance(v, bool) for v in non_null):
        return "boolean"
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in non_null):
        return "number"
    return "string"


def profile_tabular_asset(
    *,
    filename: str,
    mime_type: str,
    data: bytes,
) -> dict[str, Any]:
    """Extract sanitized schema profile (columns, inferred dtypes, null counts, sample rows)."""
    headers, rows = parse_tabular_rows(filename=filename, mime_type=mime_type, data=data)
    columns: list[dict[str, Any]] = []
    for col in headers:
        col_vals = [r.get(col) for r in rows]
        null_count = sum(1 for v in col_vals if v is None)
        samples = [v for v in col_vals if v is not None][:5]
        columns.append(
            {
                "name": col,
                "dtype": _infer_dtype(col_vals),
                "null_count": null_count,
                "sample_values": samples,
            }
        )
    return {
        "filename": redact_string(filename),
        "row_count": len(rows),
        "column_count": len(headers),
        "columns": columns,
        "sample_rows": rows[:5],
    }


def build_minimal_xlsx_bytes(
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> bytes:
    """Create a genuine valid OOXML .xlsx workbook in pure Python stdlib (zero dependencies)."""
    sheet_rows: list[str] = []

    def _xml_row(row_num: int, vals: Sequence[Any]) -> str:
        cells: list[str] = []
        for col_idx, val in enumerate(vals):
            ref = f"{_col_index_to_letters(col_idx)}{row_num}"
            if val is None:
                continue
            if isinstance(val, bool):
                cells.append(f'<c r="{ref}" t="b"><v>{1 if val else 0}</v></c>')
            elif isinstance(val, (int, float)):
                cells.append(f'<c r="{ref}"><v>{val}</v></c>')
            else:
                safe_txt = escape(redact_string(str(val)))
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{safe_txt}</t></is></c>')
        return f'<row r="{row_num}">{"".join(cells)}</row>'

    sheet_rows.append(_xml_row(1, headers))
    for r_idx, row_vals in enumerate(rows, start=2):
        sheet_rows.append(_xml_row(r_idx, row_vals))

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(sheet_rows)}</sheetData>"
        "</worksheet>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="CleanedData" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()
