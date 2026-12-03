"""Excel workbook reader (.xlsx / .xlsm): one Page per worksheet, standard library only.

An .xlsx file is a zip of XML parts. This module opens the zip with `zipfile`, parses the parts
with `xml.etree.ElementTree`, and returns the same `Page` objects as `pdf_reader.read_pdf`, so the
agents can read and cite a spreadsheet the same way as a PDF:

    page     = sheet number in workbook order (1-based)
    doc_id   = file name
    text     = raw_text = sheet name on the first line, then one line per non-empty row,
               with that row's non-empty cells joined by " | "
    tables   = [rows of that sheet], each row a list of cell strings by column position (hidden rows and
               hidden columns are left out: they are not part of the sheet as printed)
               (A, B, C, ...; empty cells are ""; trailing empty cells dropped)

Cell values:
    shared strings and inline strings (rich text runs joined, phonetic runs skipped),
    formulas -> the value saved in the file (no recalculation),
    numbers  -> plain text without a trailing ".0" (96500, 115736.16),
    dates    -> YYYY-MM-DD for date formats (YYYY-MM-DD HH:MM if a time is stored too),
    times    -> HH:MM or HH:MM:SS for time-only formats,
    booleans -> TRUE / FALSE, errors -> as written (#N/A).

A file that cannot be read raises ValueError("could not read <file>: <reason>"): old .xls,
.xlsb, a password-protected workbook, a broken zip, a PDF renamed .xlsx, or a workbook with no
cell values at all. It never returns empty pages silently.
"""
from __future__ import annotations

import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

from speccheck.pdf_reader import Page

REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
STRICT_REL_NS = "http://purl.oclc.org/ooxml/officeDocument/relationships"
MAX_PART_BYTES = 200 * 1024 * 1024   # refuse absurdly large XML parts (zip bombs)

# Built-in number formats (ECMA-376 part 1, 18.8.30) that show a date or a time.
_BUILTIN_DATE = {14, 15, 16, 17, 22, 27, 28, 29, 30, 31, 34, 35, 36, 50, 51, 52, 53, 54, 57, 58}
_BUILTIN_TIME = {18, 19, 20, 21, 32, 33, 45, 46, 47, 55, 56}


# --------------------------------------------------------------------------- small helpers
def _fail(path: Path, reason: str) -> ValueError:
    return ValueError(f"could not read {path.name}: {reason}")


def _local(tag: str) -> str:
    """'{namespace}row' -> 'row' (works for both transitional and strict OOXML)."""
    return tag.rsplit("}", 1)[-1]


def _children(el: ET.Element, name: str):
    return [c for c in el if _local(c.tag) == name]


def _first(el: ET.Element, name: str):
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _clean(s: str) -> str:
    """One cell = one piece of a line: no line breaks or tabs inside, outer spaces removed."""
    return re.sub(r"[ \t]*[\r\n\t]+[ \t]*", " ", s).strip()


def _col_index(ref: str) -> int | None:
    """'C21' -> 2 (0-based column). None if the reference has no letters."""
    m = re.match(r"([A-Za-z]+)", ref or "")
    if not m:
        return None
    n = 0
    for ch in m.group(1).upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _plain_number(raw: str) -> str:
    """'96500' / '96500.0' -> '96500'; '20.100000000000001' -> '20.1'; non-numbers unchanged."""
    try:
        x = float(raw)
    except ValueError:
        return raw.strip()
    if x != x or x in (float("inf"), float("-inf")):
        return raw.strip()
    if x == int(x) and abs(x) < 1e15:
        return str(int(x))
    return f"{x:.15g}"


# --------------------------------------------------------------------------- zip parts
def _read_part(z: zipfile.ZipFile, name: str, path: Path) -> ET.Element:
    try:
        info = z.getinfo(name)
    except KeyError:
        raise _fail(path, f"part {name} is missing") from None
    if info.file_size > MAX_PART_BYTES:
        raise _fail(path, f"part {name} is too large ({info.file_size} bytes)")
    data = z.read(info)
    if b"<!DOCTYPE" in data[:2048].upper():
        raise _fail(path, f"part {name} declares a DOCTYPE (not allowed in Excel files)")
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise _fail(path, f"part {name} is not valid XML ({e})") from None


def _resolve_target(base_dir: str, target: str) -> str:
    """Relationship target -> zip member name. Absolute targets start with '/'."""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(base_dir, target))


def _shared_strings(z: zipfile.ZipFile, name: str | None, path: Path) -> list[str]:
    if not name or name not in z.namelist():
        return []
    root = _read_part(z, name, path)
    out = []
    for si in _children(root, "si"):
        out.append(_string_item(si))
    return out


def _string_item(si: ET.Element) -> str:
    """Text of an <si> or <is>: plain <t>, or rich-text runs <r><t>; phonetic <rPh> skipped."""
    parts = []
    for child in si:
        tag = _local(child.tag)
        if tag == "t":
            parts.append(child.text or "")
        elif tag == "r":
            t = _first(child, "t")
            if t is not None:
                parts.append(t.text or "")
    return "".join(parts)


def _format_kinds(z: zipfile.ZipFile, name: str | None, path: Path) -> list[str]:
    """For each cell style index (the cell's s="N"): 'date', 'time' or 'number'."""
    if not name or name not in z.namelist():
        return []
    root = _read_part(z, name, path)
    custom = {}
    nf = _first(root, "numFmts")
    if nf is not None:
        for f in _children(nf, "numFmt"):
            try:
                custom[int(f.get("numFmtId", "-1"))] = f.get("formatCode", "")
            except ValueError:
                continue
    kinds = []
    xfs = _first(root, "cellXfs")
    for xf in (_children(xfs, "xf") if xfs is not None else []):
        try:
            fid = int(xf.get("numFmtId", "0"))
        except ValueError:
            fid = 0
        if fid in custom:
            kinds.append(_kind_of_code(custom[fid]))
        elif fid in _BUILTIN_DATE:
            kinds.append("date")
        elif fid in _BUILTIN_TIME:
            kinds.append("time")
        else:
            kinds.append("number")
    return kinds


def _kind_of_code(code: str) -> str:
    """Custom format code -> 'date' / 'time' / 'number'. Quoted text, escapes and [..] are ignored."""
    c = re.sub(r'"[^"]*"', "", code)
    c = re.sub(r"\\.", "", c)
    c = re.sub(r"\[(?![hms]+\])[^\]]*\]", "", c, flags=re.I)   # drop [Red], [$-409] ...; keep [h] [mm] [ss]
    c = c.split(";")[0].lower()
    if re.search(r"[yd]", c):
        return "date"
    if re.search(r"[hs]", c):
        return "time"
    if "m" in c and re.search(r"(^|[^a-z])m{1,5}([^a-z]|$)", c) and not re.search(r"[0#?]", c):
        return "date"   # month-only formats such as "mmm" or "mmmm"
    return "number"


def _date_text(raw: str, kind: str, date1904: bool) -> str:
    try:
        serial = float(raw)
    except ValueError:
        return raw.strip()
    if date1904:
        base = datetime(1904, 1, 1)
    else:
        # Excel's 1900 system counts a 29 Feb 1900 that never existed (serial 60).
        base = datetime(1899, 12, 31) if serial < 60 else datetime(1899, 12, 30)
    try:
        dt = base + timedelta(seconds=round(serial * 86400))   # nearest second
    except (OverflowError, ValueError):
        return _plain_number(raw)
    if kind == "time":
        return dt.strftime("%H:%M:%S" if dt.second else "%H:%M")
    if dt.hour or dt.minute or dt.second:
        return dt.strftime("%Y-%m-%d %H:%M")
    return dt.strftime("%Y-%m-%d")


def _cell_text(c: ET.Element, shared: list[str], kinds: list[str], date1904: bool) -> str:
    t = c.get("t", "n")
    v = _first(c, "v")
    raw = v.text if v is not None and v.text is not None else ""
    if t == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            return ""
    if t == "inlineStr":
        is_ = _first(c, "is")
        return _string_item(is_) if is_ is not None else raw
    if t in ("str", "e"):
        return raw
    if t == "b":
        return {"1": "TRUE", "0": "FALSE"}.get(raw.strip(), raw)
    if raw == "":
        return ""
    try:
        kind = kinds[int(c.get("s", "0"))]
    except (ValueError, IndexError):
        kind = "number"
    if kind in ("date", "time") or t == "d":
        if t == "d":   # ISO date string stored directly (rare)
            return raw.strip()[:16].replace("T", " ")
        return _date_text(raw, kind, date1904)
    return _plain_number(raw)


# --------------------------------------------------------------------------- public
def _hidden_columns(root: ET.Element) -> set[int]:
    """0-based indexes of the columns a <col min max hidden="1"> entry hides."""
    out: set[int] = set()
    cols = _first(root, "cols")
    for c in (_children(cols, "col") if cols is not None else []):
        if c.get("hidden", "").lower() in ("1", "true"):
            try:
                out |= set(range(int(c.get("min", "0")) - 1, int(c.get("max", "0"))))
            except ValueError:
                pass
    return out


def read_xlsx(path: str | Path) -> list[Page]:
    """Read an .xlsx / .xlsm workbook: one Page per worksheet (see the module docstring)."""
    path = Path(path)
    if not path.is_file():
        raise _fail(path, "file not found")
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(b"%PDF"):
        raise _fail(path, "it is a PDF file, not an Excel workbook")
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        raise _fail(path, "old binary Excel (.xls) or a password-protected workbook; not supported")
    if not zipfile.is_zipfile(path):
        raise _fail(path, "not an .xlsx workbook (not a zip container)")
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise _fail(path, f"broken zip ({e})") from None

    with z:
        names = set(z.namelist())
        if "xl/workbook.xml" not in names:
            if "xl/workbook.bin" in names:
                raise _fail(path, "binary workbook (.xlsb); not supported")
            raise _fail(path, "no xl/workbook.xml (not an Excel workbook)")
        try:
            workbook = _read_part(z, "xl/workbook.xml", path)
            rels = _read_part(z, "xl/_rels/workbook.xml.rels", path)
        except zipfile.BadZipFile as e:
            raise _fail(path, f"broken zip ({e})") from None

        targets, shared_name, styles_name = {}, None, None
        for r in _children(rels, "Relationship"):
            target = _resolve_target("xl", r.get("Target", ""))
            rtype = r.get("Type", "")
            targets[r.get("Id")] = target
            if rtype.endswith("/sharedStrings"):
                shared_name = target
            elif rtype.endswith("/styles"):
                styles_name = target

        pr = _first(workbook, "workbookPr")
        date1904 = pr is not None and pr.get("date1904", "").lower() in ("1", "true")
        try:
            shared = _shared_strings(z, shared_name, path)
            kinds = _format_kinds(z, styles_name, path)
        except zipfile.BadZipFile as e:
            raise _fail(path, f"broken zip ({e})") from None

        sheets_el = _first(workbook, "sheets")
        sheets = _children(sheets_el, "sheet") if sheets_el is not None else []
        if not sheets:
            raise _fail(path, "the workbook lists no sheets")

        pages: list[Page] = []
        any_value = False
        for number, sh in enumerate(sheets, start=1):
            name = sh.get("name", f"Sheet{number}")
            rid = sh.get(f"{{{REL_NS}}}id") or sh.get(f"{{{STRICT_REL_NS}}}id")
            part = targets.get(rid)
            rows: list[list[str]] = []
            if part and part in names and "/worksheets/" in f"/{part}":
                try:
                    root = _read_part(z, part, path)
                except zipfile.BadZipFile as e:
                    raise _fail(path, f"broken zip ({e})") from None
                data = _first(root, "sheetData")
                hidden_cols = _hidden_columns(root)
                for row in (_children(data, "row") if data is not None else []):
                    if row.get("hidden", "").lower() in ("1", "true"):
                        continue   # a hidden row is not part of the sheet as the bidder sees and prints it
                    cells: dict[int, str] = {}
                    next_col = 0
                    for c in _children(row, "c"):
                        col = _col_index(c.get("r", ""))
                        if col is None:
                            col = next_col
                        next_col = col + 1
                        if col in hidden_cols:
                            continue
                        txt = _clean(_cell_text(c, shared, kinds, date1904))
                        if txt:
                            cells[col] = txt
                    if cells:
                        width = max(cells) + 1
                        rows.append([cells.get(i, "") for i in range(width)])
            if rows:
                any_value = True
            lines = [_clean(name)] + [" | ".join(x for x in r if x) for r in rows]
            text = "\n".join(lines)
            pages.append(Page(doc_id=path.name, page=number, text=text, raw_text=text, tables=[rows]))

    if not any_value:
        raise _fail(path, "no cell values in any sheet")
    return pages
