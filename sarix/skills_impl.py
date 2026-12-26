"""Sarix Wave 2 Lane 9 — skill implementations (stdlib only).

Teen skill, teeno approval-gated jahan bahar asar ho sakta hai:

1. Excel / CSV (``skills/excel-xlsx``)
   - CSV padhna/likhna (``csv`` module, formula-injection neutralise).
   - xlsx-lite: ``zipfile`` + XML se asli ``.xlsx`` banana (Excel/LibreOffice
     me khulta hai) aur padhna (inlineStr + sharedStrings dono).
   - Padhna T0 (auto), nayi file likhna T1 (reversible, auto), maujooda
     file overwrite karna approval ke bina mana (``overwrite=True`` chahiye).
   - ``sandbox_dir`` diya jaye to uske bahar likhna/padhna reject.

2. Tally + GST (``skills/tally-gst``)
   - Voucher dict se Tally import XML banana, GST fields (PARTYGSTIN,
     PLACEOFSUPPLY, CGST/SGST/IGST ledger entries) ke saath.
   - Validation pehle: GSTIN format, CGST+SGST vs IGST alag, total ka
     hisaab, debit=credit balance. Galat data par XML banta hi nahi.
   - Yeh sirf XML file banata hai (T1). Tally me import/post karna user ka
     kaam hai (T2); GST return file / tax payment kabhi nahi (T4).

3. WhatsApp Web draft (``skills/whatsapp-web-draft``)
   - Message draft + ``wa.me`` / WhatsApp Web link banana (T1 draft).
   - Bhejna is module me hai hi nahi: ``send()`` approval se pehle
     ``ApprovalRequired`` deta hai, approval ke baad bhi
     ``ManualSendOnly`` — user khud link kholkar WhatsApp me Send dabata
     hai (T2, hamesha manual). Bulk messaging supported nahi.

Python 3.12, standard library only. Koi network call nahi.
"""

from __future__ import annotations

import csv
import math
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Sequence
from urllib.parse import quote
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape, quoteattr as _xml_quoteattr

__all__ = [
    "PERMISSION_TIERS",
    "ApprovalRequired",
    "ManualSendOnly",
    # Excel / CSV
    "read_csv",
    "write_csv",
    "write_xlsx",
    "read_xlsx",
    # Tally / GST
    "VOUCHER_TYPES",
    "GST_RATE_SLABS",
    "compute_gst",
    "validate_voucher",
    "build_tally_xml",
    "write_tally_xml",
    # WhatsApp draft
    "WhatsAppDraft",
    "normalize_phone",
    "whatsapp_draft",
]

# Har skill-action ka permission tier (CONTRACT.md / policy.py ke tiers).
PERMISSION_TIERS: dict[str, str] = {
    "excel_read": "T0",          # CSV/XLSX padhna — auto
    "excel_write_new": "T1",     # nayi file likhna — reversible, auto
    "excel_overwrite": "T2",     # maujooda file badalna — approval chahiye
    "tally_xml_build": "T1",     # XML banana/file likhna — reversible
    "tally_import_post": "T2",   # Tally me import/post — user khud kare
    "gst_file_or_pay": "T4",     # return file / tax payment — kabhi auto nahi
    "whatsapp_draft": "T1",      # draft + link — reversible, auto
    "whatsapp_send": "T2",       # bhejna — approval + manual, kabhi auto nahi
}


class ApprovalRequired(PermissionError):
    """Bahar asar wala kaam bina user approval ke maanga gaya."""


class ManualSendOnly(PermissionError):
    """Approval mil bhi gaya to bhejna manual hai — module kabhi nahi bhejta."""


# ---------------------------------------------------------------------------
# Shared helpers: sandbox confinement + overwrite gate
# ---------------------------------------------------------------------------

def _resolve_in_sandbox(path: str | Path, sandbox_dir: str | Path | None) -> Path:
    """Path resolve karo; sandbox diya ho to uske bahar ka path reject."""
    p = Path(path).expanduser()
    if sandbox_dir is not None:
        root = Path(sandbox_dir).expanduser().resolve()
        target = p.resolve() if p.is_absolute() else (root / p).resolve()
        if target != root and root not in target.parents:
            raise PermissionError(
                f"sandbox ke bahar ka path mana hai: {path!r} (sandbox: {root})"
            )
        return target
    return p


def _check_overwrite(p: Path, overwrite: bool) -> None:
    if p.exists() and not overwrite:
        raise ApprovalRequired(
            f"file pehle se hai, overwrite ke liye approval chahiye "
            f"(overwrite=True): {p}"
        )


def _validate_rows(rows: Sequence[Sequence[Any]]) -> list[list[Any]]:
    if isinstance(rows, (str, bytes)):
        raise TypeError("rows list of lists hona chahiye, string nahi")
    out: list[list[Any]] = []
    for i, row in enumerate(rows):
        if isinstance(row, (str, bytes)) or not isinstance(row, Iterable):
            raise TypeError(f"row {i} sequence hona chahiye, mila: {type(row).__name__}")
        out.append(list(row))
    return out


# ---------------------------------------------------------------------------
# 1. Excel / CSV
# ---------------------------------------------------------------------------

_FORMULA_LEADERS = ("=", "+", "-", "@", "\t", "\r")


def _neutralise_cell(value: Any) -> Any:
    """CSV formula injection roko: text cell =,+,-,@ se shuru ho to ' lagao.

    Sirf string cells par; asli number (int/float, negative bhi) waise ke
    waise rehte hain. Seema: '-500' jaisi string bhi text ban jayegi —
    yeh jaan-bujh kar hai, spreadsheet use formula nahi samjhega.
    """
    if isinstance(value, str) and value[:1] in _FORMULA_LEADERS:
        return "'" + value
    return value


def read_csv(
    path: str | Path,
    *,
    delimiter: str = ",",
    sandbox_dir: str | Path | None = None,
) -> list[list[str]]:
    """CSV padho -> rows (har cell string). T0. UTF-8 (BOM bhi chalega)."""
    p = _resolve_in_sandbox(path, sandbox_dir)
    with p.open("r", encoding="utf-8-sig", newline="") as fh:
        return [list(row) for row in csv.reader(fh, delimiter=delimiter)]


def write_csv(
    path: str | Path,
    rows: Sequence[Sequence[Any]],
    *,
    delimiter: str = ",",
    sandbox_dir: str | Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """CSV likho. Nayi file T1; overwrite approval-gated (overwrite=True).

    String cells me formula injection neutralise hota hai (dekho
    ``_neutralise_cell``). None -> khaali cell.
    """
    p = _resolve_in_sandbox(path, sandbox_dir)
    _check_overwrite(p, overwrite)
    data = _validate_rows(rows)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter=delimiter)
        for row in data:
            writer.writerow(
                ["" if c is None else _neutralise_cell(c) for c in row]
            )
    return {
        "ok": True,
        "path": str(p),
        "rows": len(data),
        "cols": max((len(r) for r in data), default=0),
        "tier": "T2" if overwrite else "T1",
    }


# --- xlsx-lite -------------------------------------------------------------
# Asli OOXML package: [Content_Types].xml + rels + workbook + ek worksheet.
# Cells: number -> <v>, bool -> t="b", string -> t="inlineStr" (sharedStrings
# ki zaroorat nahi), None -> cell hi nahi. Reader inlineStr ke saath-saath
# Excel ke banaye sharedStrings (t="s") bhi padhta hai.
# Seema: ek sheet, koi style/font/colour/number-format nahi, date cell ISO
# text banta hai, formula likha/padha nahi jata (string "=1+1" text hi rehta
# hai — surakshit, par calculate nahi hota).

_SHEET_NAME_BAD = re.compile(r"[\[\]:*?/\\]")
_MAX_XLSX_UNCOMPRESSED = 100 * 1024 * 1024  # zip-bomb guard
_MAX_XLSX_ENTRIES = 1000


def _col_letters(index0: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA ..."""
    n = index0 + 1
    letters = ""
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def _cell_xml(ref: str, value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):  # bool, int se pehle (subclass hai)
        return f'<c r="{ref}" t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, int):
        return f'<c r="{ref}"><v>{value}</v></c>'
    if isinstance(value, (float, Decimal)):
        num = float(value)
        if not math.isfinite(num):
            raise ValueError(f"cell {ref}: nan/inf xlsx me nahi likh sakte")
        text = repr(num) if isinstance(value, float) else format(value, "f")
        return f'<c r="{ref}"><v>{text}</v></c>'
    if isinstance(value, (datetime, date)):
        value = value.isoformat()
    text = str(value)
    space = ' xml:space="preserve"' if text != text.strip() else ""
    return (
        f'<c r="{ref}" t="inlineStr"><is><t{space}>'
        f"{_xml_escape(text)}</t></is></c>"
    )


def write_xlsx(
    path: str | Path,
    rows: Sequence[Sequence[Any]],
    *,
    sheet_name: str = "Sheet1",
    sandbox_dir: str | Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Asli .xlsx banao (zipfile + XML, stdlib). Nayi file T1, overwrite T2."""
    if not sheet_name or len(sheet_name) > 31 or _SHEET_NAME_BAD.search(sheet_name):
        raise ValueError(
            "sheet_name 1-31 chars, bina [ ] : * ? / \\ ke hona chahiye: "
            f"{sheet_name!r}"
        )
    p = _resolve_in_sandbox(path, sandbox_dir)
    _check_overwrite(p, overwrite)
    data = _validate_rows(rows)
    cols = max((len(r) for r in data), default=0)
    dimension = f"A1:{_col_letters(cols - 1)}{len(data)}" if data and cols else "A1"

    row_xml = []
    for r_idx, row in enumerate(data, start=1):
        cells = "".join(
            _cell_xml(f"{_col_letters(c_idx)}{r_idx}", value)
            for c_idx, value in enumerate(row)
        )
        row_xml.append(f'<row r="{r_idx}">{cells}</row>')
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<worksheet xmlns="http://schemas.openxmlformats.org/'
        'spreadsheetml/2006/main">'
        f'<dimension ref="{dimension}"/>'
        f"<sheetData>{''.join(row_xml)}</sheetData></worksheet>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<workbook xmlns="http://schemas.openxmlformats.org/'
        'spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/'
        '2006/relationships"><sheets>'
        f'<sheet name={_xml_quoteattr(sheet_name)} sheetId="1" r:id="rId1"/>'
        "</sheets></workbook>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/'
        'content-types">'
        '<Default Extension="rels" ContentType="application/vnd.'
        'openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/'
        'vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="'
        'application/vnd.openxmlformats-officedocument.spreadsheetml.'
        'worksheet+xml"/></Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/'
        'package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/></Relationships>'
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/'
        'package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/></Relationships>'
    )

    p.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return {
        "ok": True,
        "path": str(p),
        "rows": len(data),
        "cols": cols,
        "sheet_name": sheet_name,
        "tier": "T2" if overwrite else "T1",
    }


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_number(text: str) -> int | float:
    try:
        return int(text)
    except ValueError:
        return float(text)


def read_xlsx(
    path: str | Path,
    *,
    sandbox_dir: str | Path | None = None,
) -> list[list[Any]]:
    """``.xlsx`` ki pehli sheet padho -> rows. T0.

    Cell types: number -> int/float, bool -> bool, text (inlineStr /
    sharedStrings / t="str") -> str, khaali -> None. Har row sabse chaudi
    row jitni pad hoti hai (rectangular table). Formula cell ka cached
    value padhta hai, formula calculate nahi karta. Date-formatted cell
    number hi milega (style nahi padhte) — seema SKILL.md me hai.
    """
    p = _resolve_in_sandbox(path, sandbox_dir)
    with zipfile.ZipFile(p) as zf:
        infos = zf.infolist()
        if len(infos) > _MAX_XLSX_ENTRIES:
            raise ValueError("xlsx me bahut zyada entries hain — mana")
        if sum(i.file_size for i in infos) > _MAX_XLSX_UNCOMPRESSED:
            raise ValueError("xlsx uncompressed size limit se bada — mana")
        names = set(zf.namelist())

        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root:
                if _local(si.tag) == "si":
                    shared.append(
                        "".join(
                            node.text or ""
                            for node in si.iter()
                            if _local(node.tag) == "t"
                        )
                    )

        sheet_name = "xl/worksheets/sheet1.xml"
        if sheet_name not in names:
            candidates = sorted(
                n for n in names
                if n.startswith("xl/worksheets/") and n.endswith(".xml")
            )
            if not candidates:
                raise ValueError("xlsx me koi worksheet nahi mili")
            sheet_name = candidates[0]
        sheet = ET.fromstring(zf.read(sheet_name))

    rows: list[list[Any]] = []
    for row_el in sheet.iter():
        if _local(row_el.tag) != "row":
            continue
        cells: dict[int, Any] = {}
        next_col = 0
        for c in row_el:
            if _local(c.tag) != "c":
                continue
            ref = c.get("r", "")
            m = re.match(r"([A-Za-z]+)", ref)
            col = _col_index(m.group(1)) if m else next_col
            next_col = col + 1
            cell_type = c.get("t", "n")
            value: Any = None
            v_text: str | None = None
            inline_text: str | None = None
            for child in c:
                if _local(child.tag) == "v":
                    v_text = child.text
                elif _local(child.tag) == "is":
                    inline_text = "".join(
                        node.text or ""
                        for node in child.iter()
                        if _local(node.tag) == "t"
                    )
            if cell_type == "inlineStr":
                value = inline_text if inline_text is not None else ""
            elif cell_type == "s":
                idx = int(v_text) if v_text is not None else -1
                value = shared[idx] if 0 <= idx < len(shared) else ""
            elif cell_type == "b":
                value = v_text in ("1", "true", "TRUE")
            elif cell_type in ("str", "e"):
                value = v_text or ""
            elif v_text is not None:
                value = _parse_number(v_text)
            cells[col] = value
        width = max(cells) + 1 if cells else 0
        rows.append([cells.get(i) for i in range(width)])

    width = max((len(r) for r in rows), default=0)
    return [r + [None] * (width - len(r)) for r in rows]


# ---------------------------------------------------------------------------
# 2. Tally + GST
# ---------------------------------------------------------------------------

VOUCHER_TYPES = (
    "Sales", "Purchase", "Receipt", "Payment", "Contra", "Journal",
    "Credit Note", "Debit Note",
)
# Aam GST slabs (cess alag). Rate HSN/SAC se confirm karo, guess nahi.
GST_RATE_SLABS = (0.0, 0.25, 3.0, 5.0, 12.0, 18.0, 28.0, 40.0)

_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_HSN_RE = re.compile(r"^[0-9]{4}([0-9]{2}([0-9]{2})?)?$")
_MONEY_TOL = 0.02  # rounding tolerance (rupees)


def compute_gst(
    taxable_value: float, rate_percent: float, *, intra_state: bool
) -> dict[str, float]:
    """GST split nikalo. Intra-state: CGST+SGST aadha-aadha; inter: IGST.

    Rounding 2 decimal; SGST = kul tax - CGST, taaki jod hamesha exact rahe.
    """
    if taxable_value < 0:
        raise ValueError("taxable_value negative nahi ho sakta")
    if rate_percent < 0 or rate_percent > 100:
        raise ValueError("rate_percent 0-100 ke beech hona chahiye")
    tax = round(taxable_value * rate_percent / 100.0, 2)
    if intra_state:
        cgst = round(tax / 2.0, 2)
        sgst, igst = round(tax - cgst, 2), 0.0
    else:
        cgst = sgst = 0.0
        igst = tax
    return {
        "taxable_value": round(float(taxable_value), 2),
        "rate_percent": float(rate_percent),
        "cgst": cgst,
        "sgst": sgst,
        "igst": igst,
        "tax_total": tax,
        "grand_total": round(taxable_value + tax, 2),
    }


def _num(voucher: dict[str, Any], key: str) -> float | None:
    value = voucher.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{key} number hona chahiye, mila: {value!r}")
    return float(value)


def _parse_voucher_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
            try:
                return datetime.strptime(value.strip(), fmt).date()
            except ValueError:
                continue
    return None


def validate_voucher(voucher: dict[str, Any]) -> list[str]:
    """Voucher dict check karo -> error list (khaali = sahi).

    Voucher shape::
        {
          "voucher_type": "Sales",            # VOUCHER_TYPES me se
          "date": "2026-12-25",               # ISO (ya date object)
          "voucher_number": "INV-101",        # optional
          "party_name": "Sharma Traders",     # Sales/Purchase par zaroori
          "party_gstin": "27ABCDE1234F1Z5",   # optional, ho to format sahi
          "place_of_supply": "Maharashtra",   # optional
          "narration": "...",                 # optional
          # GST hisaab (Sales/Purchase auto ledger entries ke liye):
          "taxable_value": 10000, "gst_rate": 18,
          "cgst": 900, "sgst": 900, "igst": 0, "total": 11800,
          # ya khud ke ledger entries (debit kul = credit kul zaroori):
          "ledger_entries": [
            {"ledger_name": "Cash", "amount": 11800, "is_debit": True},
            {"ledger_name": "Sales A/c", "amount": 11800, "is_debit": False},
          ],
          # optional stock items:
          "items": [{"name": "...", "qty": 2, "rate": 5000,
                     "amount": 10000, "hsn_sac": "8471"}],
        }
    """
    errors: list[str] = []
    if not isinstance(voucher, dict):
        return ["voucher dict hona chahiye"]

    vtype = voucher.get("voucher_type")
    if vtype not in VOUCHER_TYPES:
        errors.append(f"voucher_type galat: {vtype!r} (sahi: {', '.join(VOUCHER_TYPES)})")

    if _parse_voucher_date(voucher.get("date")) is None:
        errors.append(f"date galat/khaali: {voucher.get('date')!r} (YYYY-MM-DD chahiye)")

    if vtype in ("Sales", "Purchase", "Credit Note", "Debit Note"):
        if not str(voucher.get("party_name") or "").strip():
            errors.append(f"{vtype} ke liye party_name zaroori hai")

    gstin = voucher.get("party_gstin")
    if gstin:
        if not isinstance(gstin, str) or not _GSTIN_RE.match(gstin.strip().upper()):
            errors.append(f"party_gstin format galat: {gstin!r}")

    try:
        taxable = _num(voucher, "taxable_value")
        rate = _num(voucher, "gst_rate")
        cgst = _num(voucher, "cgst") or 0.0
        sgst = _num(voucher, "sgst") or 0.0
        igst = _num(voucher, "igst") or 0.0
        total = _num(voucher, "total")
    except ValueError as exc:
        errors.append(str(exc))
        taxable = rate = total = None
        cgst = sgst = igst = 0.0

    for key, val in (("taxable_value", taxable), ("cgst", cgst),
                     ("sgst", sgst), ("igst", igst), ("total", total)):
        if val is not None and val < 0:
            errors.append(f"{key} negative nahi ho sakta: {val}")

    if rate is not None and rate not in GST_RATE_SLABS:
        errors.append(
            f"gst_rate aam slab me nahi: {rate} (slabs: {GST_RATE_SLABS}); "
            "HSN/SAC se rate confirm karo"
        )
    if igst > 0 and (cgst > 0 or sgst > 0):
        errors.append("IGST aur CGST/SGST ek saath nahi ho sakte "
                      "(inter-state = IGST, intra-state = CGST+SGST)")
    if abs(cgst - sgst) > _MONEY_TOL:
        errors.append(f"CGST ({cgst}) aur SGST ({sgst}) barabar hone chahiye")
    tax = cgst + sgst + igst
    if taxable is not None and rate is not None:
        expected_tax = round(taxable * rate / 100.0, 2)
        if abs(tax - expected_tax) > 1.0:
            errors.append(
                f"tax hisaab galat: cgst+sgst+igst={tax}, "
                f"taxable {taxable} par {rate}% = {expected_tax}"
            )
    if taxable is not None and total is not None:
        if abs(total - (taxable + tax)) > _MONEY_TOL:
            errors.append(
                f"total galat: {total}, taxable+tax = {taxable + tax}"
            )

    entries = voucher.get("ledger_entries")
    if entries is not None:
        if not isinstance(entries, list) or not entries:
            errors.append("ledger_entries khaali list nahi ho sakti")
        else:
            debit = credit = 0.0
            for i, entry in enumerate(entries):
                if not isinstance(entry, dict) or not str(
                    entry.get("ledger_name") or ""
                ).strip():
                    errors.append(f"ledger_entries[{i}]: ledger_name zaroori")
                    continue
                amount = entry.get("amount")
                if isinstance(amount, bool) or not isinstance(
                    amount, (int, float, Decimal)
                ) or float(amount) <= 0:
                    errors.append(
                        f"ledger_entries[{i}]: amount positive number chahiye"
                    )
                    continue
                if entry.get("is_debit"):
                    debit += float(amount)
                else:
                    credit += float(amount)
            if abs(debit - credit) > _MONEY_TOL:
                errors.append(
                    f"ledger balance galat: debit {debit} != credit {credit}"
                )
    elif vtype in ("Sales", "Purchase"):
        if taxable is None:
            errors.append(
                f"{vtype} ke liye taxable_value ya ledger_entries chahiye"
            )
    elif vtype in VOUCHER_TYPES:
        errors.append(f"{vtype} ke liye ledger_entries zaroori hain")

    items = voucher.get("items") or []
    if not isinstance(items, list):
        errors.append("items list honi chahiye")
    else:
        for i, item in enumerate(items):
            if not isinstance(item, dict) or not str(item.get("name") or "").strip():
                errors.append(f"items[{i}]: name zaroori")
                continue
            hsn = item.get("hsn_sac")
            if hsn and not _HSN_RE.match(str(hsn).strip()):
                errors.append(f"items[{i}]: hsn_sac 4/6/8 digit hona chahiye: {hsn!r}")
    return errors


def _ledger_entries_for(voucher: dict[str, Any]) -> list[dict[str, Any]]:
    """Explicit entries, warna Sales/Purchase ke liye GST ke saath banao."""
    if voucher.get("ledger_entries"):
        return [
            {
                "ledger_name": str(e["ledger_name"]).strip(),
                "amount": float(e["amount"]),
                "is_debit": bool(e.get("is_debit")),
            }
            for e in voucher["ledger_entries"]
        ]
    taxable = float(voucher["taxable_value"])
    cgst = float(voucher.get("cgst") or 0)
    sgst = float(voucher.get("sgst") or 0)
    igst = float(voucher.get("igst") or 0)
    total = float(voucher.get("total") or (taxable + cgst + sgst + igst))
    party = str(voucher["party_name"]).strip()
    tax_ledgers = [
        (voucher.get("cgst_ledger", "CGST"), cgst),
        (voucher.get("sgst_ledger", "SGST"), sgst),
        (voucher.get("igst_ledger", "IGST"), igst),
    ]
    if voucher["voucher_type"] == "Sales":
        entries = [{"ledger_name": party, "amount": total, "is_debit": True},
                   {"ledger_name": voucher.get("sales_ledger", "Sales A/c"),
                    "amount": taxable, "is_debit": False}]
        entries += [{"ledger_name": name, "amount": amt, "is_debit": False}
                    for name, amt in tax_ledgers if amt > 0]
    else:  # Purchase
        entries = [{"ledger_name": voucher.get("purchase_ledger", "Purchase A/c"),
                    "amount": taxable, "is_debit": True}]
        entries += [{"ledger_name": name, "amount": amt, "is_debit": True}
                    for name, amt in tax_ledgers if amt > 0]
        entries.append({"ledger_name": party, "amount": total, "is_debit": False})
    return entries


def _sub(parent: ET.Element, tag: str, text: Any = None) -> ET.Element:
    el = ET.SubElement(parent, tag)
    if text is not None:
        el.text = str(text)
    return el


def build_tally_xml(
    vouchers: Sequence[dict[str, Any]],
    *,
    company_name: str | None = None,
) -> str:
    """Voucher(s) se Tally import XML string banao. T1 (sirf banana).

    Koi bhi voucher invalid ho to ``ValueError`` — aadha/galat XML kabhi
    nahi banta. Tally me import karna user ka manual kaam hai (T2);
    ledger naam (Sales A/c, CGST...) company me pehle se hone chahiye.
    """
    if not vouchers:
        raise ValueError("kam se kam ek voucher chahiye")
    all_errors: list[str] = []
    for i, voucher in enumerate(vouchers):
        all_errors += [f"voucher[{i}]: {e}" for e in validate_voucher(voucher)]
    if all_errors:
        raise ValueError("; ".join(all_errors))

    envelope = ET.Element("ENVELOPE")
    header = _sub(envelope, "HEADER")
    _sub(header, "TALLYREQUEST", "Import Data")
    body = _sub(envelope, "BODY")
    import_data = _sub(body, "IMPORTDATA")
    request_desc = _sub(import_data, "REQUESTDESC")
    _sub(request_desc, "REPORTNAME", "Vouchers")
    if company_name:
        static_vars = _sub(request_desc, "STATICVARIABLES")
        _sub(static_vars, "SVCURRENTCOMPANY", company_name)
    request_data = _sub(import_data, "REQUESTDATA")

    for voucher in vouchers:
        message = ET.SubElement(
            request_data, "TALLYMESSAGE", {"xmlns:UDF": "TallyUDF"}
        )
        v_el = ET.SubElement(
            message, "VOUCHER",
            {"VCHTYPE": voucher["voucher_type"], "ACTION": "Create"},
        )
        vdate = _parse_voucher_date(voucher["date"])
        assert vdate is not None  # validate ho chuka hai
        _sub(v_el, "DATE", vdate.strftime("%Y%m%d"))
        _sub(v_el, "EFFECTIVEDATE", vdate.strftime("%Y%m%d"))
        _sub(v_el, "VOUCHERTYPENAME", voucher["voucher_type"])
        if voucher.get("voucher_number"):
            _sub(v_el, "VOUCHERNUMBER", voucher["voucher_number"])
        party = str(voucher.get("party_name") or "").strip()
        if party:
            _sub(v_el, "PARTYLEDGERNAME", party)
            _sub(v_el, "PARTYNAME", party)
        gstin = str(voucher.get("party_gstin") or "").strip().upper()
        if gstin:
            _sub(v_el, "PARTYGSTIN", gstin)
            _sub(v_el, "GSTREGISTRATIONTYPE", "Regular")
        elif party:
            _sub(v_el, "GSTREGISTRATIONTYPE", "Unregistered")
        if voucher.get("place_of_supply"):
            _sub(v_el, "PLACEOFSUPPLY", voucher["place_of_supply"])
        if voucher.get("narration"):
            _sub(v_el, "NARRATION", voucher["narration"])
        _sub(v_el, "PERSISTEDVIEW", "Accounting Voucher View")

        for item in voucher.get("items") or []:
            inv = _sub(v_el, "ALLINVENTORYENTRIES.LIST")
            _sub(inv, "STOCKITEMNAME", item["name"])
            if item.get("hsn_sac"):
                _sub(inv, "GSTHSNNAME", str(item["hsn_sac"]).strip())
            qty = item.get("qty")
            rate = item.get("rate")
            amount = item.get("amount")
            if amount is None and qty is not None and rate is not None:
                amount = float(qty) * float(rate)
            if rate is not None:
                _sub(inv, "RATE", f"{float(rate):.2f}")
            if amount is not None:
                # Tally convention: Sales inventory amount negative.
                sign = -1 if voucher["voucher_type"] == "Sales" else 1
                _sub(inv, "AMOUNT", f"{sign * float(amount):.2f}")
            if qty is not None:
                _sub(inv, "ACTUALQTY", qty)
                _sub(inv, "BILLEDQTY", qty)

        for entry in _ledger_entries_for(voucher):
            led = _sub(v_el, "ALLLEDGERENTRIES.LIST")
            _sub(led, "LEDGERNAME", entry["ledger_name"])
            _sub(led, "ISDEEMEDPOSITIVE", "Yes" if entry["is_debit"] else "No")
            # Tally convention: debit amount negative, credit positive.
            signed = -entry["amount"] if entry["is_debit"] else entry["amount"]
            _sub(led, "AMOUNT", f"{signed:.2f}")

    ET.indent(envelope, space="  ")
    return ET.tostring(envelope, encoding="unicode", xml_declaration=True)


def write_tally_xml(
    path: str | Path,
    vouchers: Sequence[dict[str, Any]],
    *,
    company_name: str | None = None,
    sandbox_dir: str | Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Tally XML file likho (T1 nayi file; overwrite approval-gated).

    File banana hi kaam hai — Tally me import user khud karega (T2).
    """
    xml_text = build_tally_xml(vouchers, company_name=company_name)
    p = _resolve_in_sandbox(path, sandbox_dir)
    _check_overwrite(p, overwrite)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(xml_text, encoding="utf-8")
    return {
        "ok": True,
        "path": str(p),
        "vouchers": len(vouchers),
        "tier": "T2" if overwrite else "T1",
        "next_step": "Tally Prime me import user khud kare (approval T2); "
                     "pehle test company me verify karo",
    }


# ---------------------------------------------------------------------------
# 3. WhatsApp Web draft (bhejna kabhi auto nahi)
# ---------------------------------------------------------------------------

_MAX_MESSAGE_CHARS = 4096


def normalize_phone(phone: Any, *, default_country: str | None = "91") -> str:
    """Phone -> country-code ke saath sirf digits (wa.me format).

    '+91 98765 43210', '09876543210', '9876543210' (default India) sab
    '919876543210' bante hain. Ek hi number; list/bulk mana hai.
    """
    if isinstance(phone, (list, tuple, set)):
        raise TypeError("ek hi recipient — bulk WhatsApp supported nahi")
    if not isinstance(phone, str) or not phone.strip():
        raise ValueError(f"phone number khaali/galad: {phone!r}")
    digits = re.sub(r"[\s\-()]", "", phone.strip())
    if digits.startswith("+"):
        digits = digits[1:]
    elif digits.startswith("00"):
        digits = digits[2:]
    if not digits.isdigit():
        raise ValueError(f"phone me sirf digits/+ chalega: {phone!r}")
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]  # trunk 0 hatao, phir country code lagega
    if len(digits) == 10:
        if not default_country:
            raise ValueError(
                "10-digit number ke liye country code chahiye "
                "(default_country do ya +91 jaisa poora number)"
            )
        digits = default_country + digits
    if not (11 <= len(digits) <= 15):
        raise ValueError(
            f"phone length galat ({len(digits)} digits): country code ke "
            "saath 11-15 digits chahiye"
        )
    return digits


@dataclass
class WhatsAppDraft:
    """Ek WhatsApp message draft. ``sent`` hamesha False rehta hai.

    Flow: draft banao (T1) -> user ko exact recipient + exact text dikhao
    -> user approve kare to ``approve()`` -> user khud link kholkar
    WhatsApp me Send dabaye. ``send()`` har haal me exception deta hai:
    approval se pehle ``ApprovalRequired``, baad me ``ManualSendOnly``.
    """

    phone: str
    message: str
    link: str
    web_link: str
    status: str = "draft"  # draft -> approved_manual_send
    approved: bool = False
    sent: bool = field(default=False, init=False)
    tier: str = field(default="T2", init=False)  # bhejna T2 hai
    needs_approval: bool = field(default=True, init=False)

    def approve(self, approved_by: str = "user") -> dict[str, Any]:
        """User ne exact text approve kiya — ab manual send ke liye taiyaar."""
        self.approved = True
        self.status = "approved_manual_send"
        self.needs_approval = False
        return {
            "ok": True,
            "status": self.status,
            "approved_by": approved_by,
            "sent": False,
            "link": self.link,
            "web_link": self.web_link,
            "next_step": "link kholo, WhatsApp me khud Send dabao — "
                         "Sarix kabhi auto-send nahi karta",
        }

    def send(self) -> Any:
        """Hamesha mana. Yeh jaan-bujh kar hai, bug nahi."""
        if not self.approved:
            raise ApprovalRequired(
                "WhatsApp bhejna T2 hai: pehle user ko exact recipient + "
                "exact text dikha kar approval lo"
            )
        raise ManualSendOnly(
            "approval mil gaya, par bhejna manual hai: link kholkar "
            "WhatsApp me khud Send dabao (auto-send kabhi nahi)"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "phone": self.phone,
            "message": self.message,
            "link": self.link,
            "web_link": self.web_link,
            "status": self.status,
            "approved": self.approved,
            "sent": self.sent,
            "tier": self.tier,
            "needs_approval": self.needs_approval,
        }


def whatsapp_draft(
    phone: Any,
    message: str,
    *,
    default_country: str | None = "91",
) -> WhatsAppDraft:
    """Draft + wa.me / WhatsApp Web link banao (T1). Bhejna isme hai nahi."""
    if not isinstance(message, str) or not message.strip():
        raise ValueError("message khaali nahi ho sakta")
    if len(message) > _MAX_MESSAGE_CHARS:
        raise ValueError(
            f"message bahut lamba ({len(message)} chars, limit "
            f"{_MAX_MESSAGE_CHARS}) — chhota karo ya file bhejne ka socho"
        )
    number = normalize_phone(phone, default_country=default_country)
    encoded = quote(message, safe="")
    return WhatsAppDraft(
        phone=number,
        message=message,
        link=f"https://wa.me/{number}?text={encoded}",
        web_link=(
            f"https://web.whatsapp.com/send?phone={number}&text={encoded}"
        ),
    )
