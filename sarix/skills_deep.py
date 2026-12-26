"""Sarix Wave 3 Lane 9 — skills gehre (stdlib only, koi network nahi).

Wave 2 (``skills_impl.py``) ke upar do gehri parat:

1. Styled xlsx — bold/italic, header fill, font colour/size, number format,
   column width, freeze pane, alignment. Asli OOXML ``xl/styles.xml``
   (numFmts + fonts + fills + borders + cellXfs) ``zipfile`` + XML se
   banta hai, aur ``read_xlsx_styled`` wapas padhkar style resolve karke
   deta hai, taaki likha hua verify ho sake (round-trip proof).
   Wave 2 ka ``write_xlsx``/``read_xlsx`` waise ka waisa rehta hai.

2. Tally/GST deep validation — Wave 2 sirf GSTIN *format* dekhta tha.
   Yahan GSTIN ka mod-36 checksum digit, state code, PAN hissa,
   intra/inter-state vs CGST/SGST/IGST consistency, item qty*rate vs
   taxable, tax component-wise hisaab, round-off, ledger entries ka
   total/tax se cross-check, aur batch me duplicate voucher pakadna.
   Galat entry par error list milti hai; XML tab bhi nahi banta jab tak
   caller errors check na kare (``build_tally_xml_deep`` khud rokta hai).

Permission tiers Wave 2 wale hi: padhna T0, nayi file T1, overwrite T2
(approval), Tally import user ka manual kaam, GST file/pay kabhi nahi.

Python 3.12, standard library only.
"""

from __future__ import annotations

import math
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping, Sequence
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape, quoteattr as _xml_quoteattr

from .skills_impl import (
    ApprovalRequired,
    _check_overwrite,
    _col_letters,
    _resolve_in_sandbox,
    _validate_rows,
    build_tally_xml,
    read_xlsx,
    validate_voucher,
)

__all__ = [
    "ApprovalRequired",
    # Styled xlsx
    "CellStyle",
    "NUMBER_FORMATS",
    "write_xlsx_styled",
    "read_xlsx_styled",
    # Tally / GST deep
    "GST_STATE_CODES",
    "gstin_checksum_char",
    "validate_gstin",
    "check_voucher_deep",
    "validate_voucher_deep",
    "audit_vouchers",
    "build_tally_xml_deep",
]

# ---------------------------------------------------------------------------
# 1. Styled xlsx
# ---------------------------------------------------------------------------

#: Aam number formats (naam -> Excel format code). Custom code bhi de sakte ho.
NUMBER_FORMATS: dict[str, str] = {
    "general": "General",
    "int": "#,##0",
    "decimal2": "#,##0.00",
    "inr": '"₹"#,##0.00',
    "inr_int": '"₹"#,##0',
    "percent": "0.00%",
    "percent_int": "0%",
    "date": "yyyy-mm-dd",
    "date_in": "dd-mm-yyyy",
    "datetime": "yyyy-mm-dd hh:mm",
}

# Excel ke built-in numFmtId (custom format 164 se shuru hote hain).
_BUILTIN_NUMFMTS: dict[int, str] = {
    0: "General", 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00",
    9: "0%", 10: "0.00%", 11: "0.00E+00", 12: "# ?/?", 13: "# ??/??",
    14: "mm-dd-yy", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy",
    18: "h:mm AM/PM", 19: "h:mm:ss AM/PM", 20: "h:mm", 21: "h:mm:ss",
    22: "m/d/yy h:mm", 37: "#,##0 ;(#,##0)", 38: "#,##0 ;[Red](#,##0)",
    39: "#,##0.00;(#,##0.00)", 40: "#,##0.00;[Red](#,##0.00)",
    44: '_("$"* #,##0.00_);_("$"* \\(#,##0.00\\);_("$"* "-"??_);_(@_)',
    45: "mm:ss", 46: "[h]:mm:ss", 47: "mmss.0", 48: "##0.0E+0", 49: "@",
}
_BUILTIN_BY_CODE = {code: fid for fid, code in _BUILTIN_NUMFMTS.items()}

_ALIGNMENTS = ("left", "center", "right", "justify")
_HEX_RE = re.compile(r"^[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$")
_SHEET_NAME_BAD = re.compile(r"[\[\]:*?/\\]")
_CELL_REF_RE = re.compile(r"^([A-Za-z]{1,3})([1-9][0-9]*)$")


def _normalise_colour(value: str | None, field: str) -> str | None:
    """'D9E1F2' ya 'FFD9E1F2' -> ARGB 'FFD9E1F2'. Galat ho to ValueError."""
    if value is None:
        return None
    text = str(value).strip().lstrip("#")
    if not _HEX_RE.match(text):
        raise ValueError(
            f"{field} colour hex hona chahiye (RRGGBB ya AARRGGBB): {value!r}"
        )
    text = text.upper()
    return text if len(text) == 8 else "FF" + text


@dataclass(frozen=True)
class CellStyle:
    """Ek cell ka style. Sab optional; khaali style = default look.

    ``fill_color``/``font_color``: RRGGBB ya AARRGGBB hex ('#' chalega).
    ``number_format``: ``NUMBER_FORMATS`` ka naam ('inr', 'percent'...)
    ya seedha Excel format code ('#,##0.000').
    """

    bold: bool = False
    italic: bool = False
    font_size: float = 11.0
    font_name: str = "Calibri"
    font_color: str | None = None
    fill_color: str | None = None
    number_format: str | None = None
    alignment: str | None = None  # left/center/right/justify
    wrap_text: bool = False
    border: bool = False  # patli chaaron taraf border

    def normalised(self) -> "CellStyle":
        if not (1 <= float(self.font_size) <= 409):
            raise ValueError(f"font_size 1-409 ke beech ho: {self.font_size}")
        if self.alignment is not None and self.alignment not in _ALIGNMENTS:
            raise ValueError(
                f"alignment {_ALIGNMENTS} me se ho: {self.alignment!r}"
            )
        fmt = self.number_format
        if fmt is not None:
            fmt = NUMBER_FORMATS.get(fmt, fmt)
            if not fmt or len(fmt) > 255 or any(ord(c) < 32 for c in fmt):
                raise ValueError(f"number_format galat: {self.number_format!r}")
        return CellStyle(
            bold=bool(self.bold),
            italic=bool(self.italic),
            font_size=float(self.font_size),
            font_name=str(self.font_name or "Calibri")[:64],
            font_color=_normalise_colour(self.font_color, "font_color"),
            fill_color=_normalise_colour(self.fill_color, "fill_color"),
            number_format=fmt,
            alignment=self.alignment,
            wrap_text=bool(self.wrap_text),
            border=bool(self.border),
        )

    @property
    def is_default(self) -> bool:
        return self.normalised() == CellStyle().normalised()


def _merge_style(base: CellStyle | None, over: CellStyle | None) -> CellStyle | None:
    """``over`` ke non-default fields ``base`` par lagao (cell > column > header)."""
    if base is None:
        return over
    if over is None:
        return base
    default = CellStyle()
    merged = {
        name: (getattr(over, name)
               if getattr(over, name) != getattr(default, name)
               else getattr(base, name))
        for name in (
            "bold", "italic", "font_size", "font_name", "font_color",
            "fill_color", "number_format", "alignment", "wrap_text", "border",
        )
    }
    return CellStyle(**merged)


class _StyleTable:
    """Fonts/fills/numFmts/cellXfs dedupe karke styles.xml banata hai."""

    def __init__(self) -> None:
        self._fonts: list[tuple] = []
        self._fills: list[str | None] = [None, "gray125"]  # OOXML: pehle do fixed
        self._numfmts: dict[str, int] = {}  # custom code -> id (>=164)
        self._xfs: list[tuple] = []
        self._xf_index: dict[tuple, int] = {}
        self.xf_for(CellStyle())  # index 0 = default, hamesha

    def _font_id(self, style: CellStyle) -> int:
        key = (style.bold, style.italic, style.font_size,
               style.font_name, style.font_color)
        if key not in self._fonts:
            self._fonts.append(key)
        return self._fonts.index(key)

    def _fill_id(self, style: CellStyle) -> int:
        if style.fill_color is None:
            return 0
        if style.fill_color not in self._fills:
            self._fills.append(style.fill_color)
        return self._fills.index(style.fill_color)

    def _numfmt_id(self, style: CellStyle) -> int:
        code = style.number_format or "General"
        if code in _BUILTIN_BY_CODE:
            return _BUILTIN_BY_CODE[code]
        if code not in self._numfmts:
            self._numfmts[code] = 164 + len(self._numfmts)
        return self._numfmts[code]

    def xf_for(self, style: CellStyle) -> int:
        style = style.normalised()
        key = (
            self._numfmt_id(style), self._font_id(style),
            self._fill_id(style), 1 if style.border else 0,
            style.alignment, style.wrap_text,
        )
        if key not in self._xf_index:
            self._xf_index[key] = len(self._xfs)
            self._xfs.append(key)
        return self._xf_index[key]

    def to_xml(self) -> str:
        numfmts = ""
        if self._numfmts:
            items = "".join(
                f'<numFmt numFmtId="{fid}" formatCode={_xml_quoteattr(code)}/>'
                for code, fid in sorted(self._numfmts.items(), key=lambda kv: kv[1])
            )
            numfmts = f'<numFmts count="{len(self._numfmts)}">{items}</numFmts>'

        fonts = []
        for bold, italic, size, name, colour in self._fonts:
            parts = []
            if bold:
                parts.append("<b/>")
            if italic:
                parts.append("<i/>")
            size_text = f"{size:g}"
            parts.append(f'<sz val="{size_text}"/>')
            if colour:
                parts.append(f'<color rgb="{colour}"/>')
            parts.append(f"<name val={_xml_quoteattr(name)}/>")
            fonts.append(f"<font>{''.join(parts)}</font>")

        fills = []
        for fill in self._fills:
            if fill is None:
                fills.append('<fill><patternFill patternType="none"/></fill>')
            elif fill == "gray125":
                fills.append('<fill><patternFill patternType="gray125"/></fill>')
            else:
                fills.append(
                    '<fill><patternFill patternType="solid">'
                    f'<fgColor rgb="{fill}"/><bgColor rgb="{fill}"/>'
                    "</patternFill></fill>"
                )

        thin = '<border><left style="thin"><color auto="1"/></left>' \
               '<right style="thin"><color auto="1"/></right>' \
               '<top style="thin"><color auto="1"/></top>' \
               '<bottom style="thin"><color auto="1"/></bottom>' \
               "<diagonal/></border>"
        borders = f'<borders count="2"><border><left/><right/><top/>' \
                  f"<bottom/><diagonal/></border>{thin}</borders>"

        xfs = []
        for numfmt_id, font_id, fill_id, border_id, alignment, wrap in self._xfs:
            attrs = (
                f'numFmtId="{numfmt_id}" fontId="{font_id}" '
                f'fillId="{fill_id}" borderId="{border_id}" xfId="0"'
            )
            if numfmt_id != 0:
                attrs += ' applyNumberFormat="1"'
            if font_id != 0:
                attrs += ' applyFont="1"'
            if fill_id > 1:
                attrs += ' applyFill="1"'
            if border_id:
                attrs += ' applyBorder="1"'
            if alignment or wrap:
                align_attrs = ""
                if alignment:
                    align_attrs += f' horizontal="{alignment}"'
                if wrap:
                    align_attrs += ' wrapText="1"'
                xfs.append(
                    f'<xf {attrs} applyAlignment="1">'
                    f"<alignment{align_attrs}/></xf>"
                )
            else:
                xfs.append(f"<xf {attrs}/>")

        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/'
            'spreadsheetml/2006/main">'
            f"{numfmts}"
            f'<fonts count="{len(fonts)}">{"".join(fonts)}</fonts>'
            f'<fills count="{len(fills)}">{"".join(fills)}</fills>'
            f"{borders}"
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" '
            'fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(xfs)}">{"".join(xfs)}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" '
            'builtinId="0"/></cellStyles>'
            "</styleSheet>"
        )


def _parse_freeze(freeze_pane: str | tuple[int, int] | None) -> tuple[int, int] | None:
    """'A2' -> (1 row freeze, 0 col); 'B2' -> (1,1); (rows, cols) bhi chalega."""
    if freeze_pane is None:
        return None
    if isinstance(freeze_pane, tuple):
        rows, cols = freeze_pane
        if not (isinstance(rows, int) and isinstance(cols, int)
                and rows >= 0 and cols >= 0 and (rows or cols)):
            raise ValueError(f"freeze_pane tuple galat: {freeze_pane!r}")
        return rows, cols
    m = _CELL_REF_RE.match(str(freeze_pane).strip().upper())
    if not m:
        raise ValueError(f"freeze_pane cell ref ho ('A2', 'B2'): {freeze_pane!r}")
    col = 0
    for ch in m.group(1):
        col = col * 26 + (ord(ch) - 64)
    rows, cols = int(m.group(2)) - 1, col - 1
    if rows == 0 and cols == 0:
        raise ValueError("freeze_pane 'A1' ka matlab kuch freeze nahi — None do")
    return rows, cols


def _styled_cell_xml(ref: str, value: Any, xf: int) -> str:
    style_attr = f' s="{xf}"' if xf else ""
    if value is None:
        # Style wala khaali cell bhi likho, taaki fill/border dikhe.
        return f'<c r="{ref}"{style_attr}/>' if xf else ""
    if isinstance(value, bool):
        return f'<c r="{ref}"{style_attr} t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, int):
        return f'<c r="{ref}"{style_attr}><v>{value}</v></c>'
    if isinstance(value, (float, Decimal)):
        num = float(value)
        if not math.isfinite(num):
            raise ValueError(f"cell {ref}: nan/inf xlsx me nahi likh sakte")
        text = repr(num) if isinstance(value, float) else format(value, "f")
        return f'<c r="{ref}"{style_attr}><v>{text}</v></c>'
    if isinstance(value, (datetime, date)):
        value = value.isoformat()
    text = str(value)
    space = ' xml:space="preserve"' if text != text.strip() else ""
    return (
        f'<c r="{ref}"{style_attr} t="inlineStr"><is><t{space}>'
        f"{_xml_escape(text)}</t></is></c>"
    )


def write_xlsx_styled(
    path: str | Path,
    rows: Sequence[Sequence[Any]],
    *,
    sheet_name: str = "Sheet1",
    header_style: CellStyle | None = None,
    header_rows: int = 1,
    column_styles: Mapping[int, CellStyle] | None = None,
    cell_styles: Mapping[tuple[int, int], CellStyle] | None = None,
    column_widths: Sequence[float] | Mapping[int, float] | None = None,
    freeze_pane: str | tuple[int, int] | None = "A2",
    auto_filter: bool = False,
    sandbox_dir: str | Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Styled .xlsx banao (stdlib zip+XML). Nayi file T1, overwrite T2.

    Style precedence: ``cell_styles[(row, col)]`` (0-based) >
    ``column_styles[col]`` > ``header_style`` (pehli ``header_rows`` rows).
    Merge hota hai: cell style me sirf bold diya to column ka number
    format bana rehta hai.

    ``column_widths``: list (index = column) ya dict {col: width};
    width Excel units me, 0 < width <= 255.
    ``freeze_pane``: 'A2' = header row freeze (default), 'B2' = pehla
    column + header, None = freeze nahi.
    """
    if not sheet_name or len(sheet_name) > 31 or _SHEET_NAME_BAD.search(sheet_name):
        raise ValueError(
            "sheet_name 1-31 chars, bina [ ] : * ? / \\ ke hona chahiye: "
            f"{sheet_name!r}"
        )
    if header_rows < 0:
        raise ValueError("header_rows negative nahi ho sakta")
    freeze = _parse_freeze(freeze_pane)

    widths: dict[int, float] = {}
    if column_widths is not None:
        items = (column_widths.items() if isinstance(column_widths, Mapping)
                 else enumerate(column_widths))
        for col, width in items:
            if width is None:
                continue
            if not (0 < float(width) <= 255):
                raise ValueError(f"column {col} width 0-255 ke beech ho: {width}")
            widths[int(col)] = float(width)

    p = _resolve_in_sandbox(path, sandbox_dir)
    _check_overwrite(p, overwrite)
    data = _validate_rows(rows)
    cols = max((len(r) for r in data), default=0)
    dimension = f"A1:{_col_letters(cols - 1)}{len(data)}" if data and cols else "A1"

    table = _StyleTable()
    row_xml = []
    for r_idx, row in enumerate(data):
        cells = []
        for c_idx, value in enumerate(row):
            style: CellStyle | None = None
            if header_style is not None and r_idx < header_rows:
                style = _merge_style(style, header_style)
            if column_styles and c_idx in column_styles:
                style = _merge_style(style, column_styles[c_idx])
            if cell_styles and (r_idx, c_idx) in cell_styles:
                style = _merge_style(style, cell_styles[(r_idx, c_idx)])
            xf = table.xf_for(style) if style is not None else 0
            cells.append(_styled_cell_xml(
                f"{_col_letters(c_idx)}{r_idx + 1}", value, xf))
        row_xml.append(f'<row r="{r_idx + 1}">{"".join(cells)}</row>')

    sheet_views = ""
    if freeze is not None:
        f_rows, f_cols = freeze
        top_left = f"{_col_letters(f_cols)}{f_rows + 1}"
        pane_attrs = ""
        if f_cols:
            pane_attrs += f' xSplit="{f_cols}"'
        if f_rows:
            pane_attrs += f' ySplit="{f_rows}"'
        active = ("bottomRight" if f_rows and f_cols
                  else "bottomLeft" if f_rows else "topRight")
        sheet_views = (
            '<sheetViews><sheetView workbookViewId="0">'
            f'<pane{pane_attrs} topLeftCell="{top_left}" '
            f'activePane="{active}" state="frozen"/>'
            f'<selection pane="{active}" activeCell="{top_left}" '
            f'sqref="{top_left}"/>'
            "</sheetView></sheetViews>"
        )

    cols_xml = ""
    if widths:
        col_els = "".join(
            f'<col min="{c + 1}" max="{c + 1}" width="{w:g}" customWidth="1"/>'
            for c, w in sorted(widths.items())
        )
        cols_xml = f"<cols>{col_els}</cols>"

    filter_xml = ""
    if auto_filter and data and cols:
        filter_xml = f'<autoFilter ref="{dimension}"/>'

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<worksheet xmlns="http://schemas.openxmlformats.org/'
        'spreadsheetml/2006/main">'
        f'<dimension ref="{dimension}"/>'
        f"{sheet_views}{cols_xml}"
        f"<sheetData>{''.join(row_xml)}</sheetData>{filter_xml}</worksheet>"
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
        'worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/'
        'vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        "</Types>"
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
        'Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>"
    )

    p.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        zf.writestr("xl/styles.xml", table.to_xml())
    return {
        "ok": True,
        "path": str(p),
        "rows": len(data),
        "cols": cols,
        "sheet_name": sheet_name,
        "freeze_pane": (
            f"{_col_letters(freeze[1])}{freeze[0] + 1}" if freeze else None
        ),
        "column_widths": widths,
        "styles_used": len(table._xfs),
        "tier": "T2" if overwrite else "T1",
    }


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(el: ET.Element, name: str) -> list[ET.Element]:
    return [c for c in el if _local(c.tag) == name]


def _child(el: ET.Element, name: str) -> ET.Element | None:
    found = _children(el, name)
    return found[0] if found else None


def read_xlsx_styled(
    path: str | Path,
    *,
    sandbox_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Styled xlsx wapas padho -> values + resolved styles. T0.

    Return::

        {"rows": [[value, ...], ...],            # Wave 2 read_xlsx jaisa
         "styles": {(row, col): CellStyle},       # sirf non-default cells
         "column_widths": {col: width},
         "freeze_pane": "A2" | None,
         "auto_filter": "A1:D5" | None}

    Style resolve: cellXfs -> font (bold/italic/size/colour), fill
    (solid fgColor), numFmt (custom ya built-in code), alignment, border.
    Theme colour (rgb nahi) mile to colour None rehta hai — seema.
    """
    p = _resolve_in_sandbox(path, sandbox_dir)
    rows = read_xlsx(p, sandbox_dir=sandbox_dir)

    with zipfile.ZipFile(p) as zf:
        names = set(zf.namelist())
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
        styles_root = (ET.fromstring(zf.read("xl/styles.xml"))
                       if "xl/styles.xml" in names else None)

    # --- styles.xml resolve ---
    numfmt_codes: dict[int, str] = dict(_BUILTIN_NUMFMTS)
    fonts: list[dict[str, Any]] = []
    fills: list[str | None] = []
    xfs: list[CellStyle] = [CellStyle()]
    if styles_root is not None:
        numfmts_el = _child(styles_root, "numFmts")
        if numfmts_el is not None:
            for nf in _children(numfmts_el, "numFmt"):
                try:
                    numfmt_codes[int(nf.get("numFmtId", ""))] = nf.get(
                        "formatCode", "General")
                except ValueError:
                    continue
        fonts_el = _child(styles_root, "fonts")
        if fonts_el is not None:
            for font in _children(fonts_el, "font"):
                colour_el = _child(font, "color")
                size_el = _child(font, "sz")
                name_el = _child(font, "name")
                fonts.append({
                    "bold": _child(font, "b") is not None,
                    "italic": _child(font, "i") is not None,
                    "font_size": float(size_el.get("val", "11"))
                    if size_el is not None else 11.0,
                    "font_name": name_el.get("val", "Calibri")
                    if name_el is not None else "Calibri",
                    "font_color": colour_el.get("rgb")
                    if colour_el is not None else None,
                })
        fills_el = _child(styles_root, "fills")
        if fills_el is not None:
            for fill in _children(fills_el, "fill"):
                pattern = _child(fill, "patternFill")
                colour = None
                if pattern is not None and pattern.get("patternType") == "solid":
                    fg = _child(pattern, "fgColor")
                    colour = fg.get("rgb") if fg is not None else None
                fills.append(colour)
        xfs_el = _child(styles_root, "cellXfs")
        if xfs_el is not None:
            xfs = []
            for xf in _children(xfs_el, "xf"):
                font = fonts[int(xf.get("fontId", "0"))] \
                    if fonts and int(xf.get("fontId", "0")) < len(fonts) else {}
                fill_id = int(xf.get("fillId", "0"))
                align_el = _child(xf, "alignment")
                fmt = numfmt_codes.get(int(xf.get("numFmtId", "0")), "General")
                xfs.append(CellStyle(
                    bold=bool(font.get("bold")),
                    italic=bool(font.get("italic")),
                    font_size=float(font.get("font_size", 11.0)),
                    font_name=str(font.get("font_name", "Calibri")),
                    font_color=font.get("font_color"),
                    fill_color=fills[fill_id] if fill_id < len(fills) else None,
                    number_format=None if fmt == "General" else fmt,
                    alignment=align_el.get("horizontal")
                    if align_el is not None else None,
                    wrap_text=bool(align_el is not None
                                   and align_el.get("wrapText") in ("1", "true")),
                    border=int(xf.get("borderId", "0")) != 0,
                ).normalised())

    # --- sheet: cell style index, widths, freeze, filter ---
    styles: dict[tuple[int, int], CellStyle] = {}
    default_style = CellStyle().normalised()
    for row_el in sheet.iter():
        if _local(row_el.tag) != "row":
            continue
        r_idx = int(row_el.get("r", "1")) - 1
        for c in row_el:
            if _local(c.tag) != "c":
                continue
            m = _CELL_REF_RE.match(c.get("r", ""))
            if not m:
                continue
            col = 0
            for ch in m.group(1).upper():
                col = col * 26 + (ord(ch) - 64)
            xf_id = int(c.get("s", "0"))
            if 0 <= xf_id < len(xfs) and xfs[xf_id] != default_style:
                styles[(r_idx, col - 1)] = xfs[xf_id]

    widths: dict[int, float] = {}
    cols_el = _child(sheet, "cols")
    if cols_el is not None:
        for col_el in _children(cols_el, "col"):
            try:
                lo, hi = int(col_el.get("min", "1")), int(col_el.get("max", "1"))
                width = float(col_el.get("width", "0"))
            except ValueError:
                continue
            for c in range(lo, hi + 1):
                widths[c - 1] = width

    freeze_pane: str | None = None
    for el in sheet.iter():
        if _local(el.tag) == "pane" and el.get("state") == "frozen":
            freeze_pane = el.get("topLeftCell")
            break

    filter_el = _child(sheet, "autoFilter")
    return {
        "rows": rows,
        "styles": styles,
        "column_widths": widths,
        "freeze_pane": freeze_pane,
        "auto_filter": filter_el.get("ref") if filter_el is not None else None,
    }


# ---------------------------------------------------------------------------
# 2. Tally / GST deep validation
# ---------------------------------------------------------------------------

#: GST state codes (GSTIN ke pehle 2 digit). 97 = Other Territory,
#: 99 = Centre jurisdiction.
GST_STATE_CODES: dict[str, str] = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab",
    "04": "Chandigarh", "05": "Uttarakhand", "06": "Haryana",
    "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
    "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh",
    "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura",
    "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
    "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh",
    "23": "Madhya Pradesh", "24": "Gujarat", "25": "Daman and Diu",
    "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra",
    "28": "Andhra Pradesh (old)", "29": "Karnataka", "30": "Goa",
    "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu",
    "34": "Puducherry", "35": "Andaman and Nicobar Islands",
    "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh",
    "97": "Other Territory", "99": "Centre",
}

_GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSTIN_FULL_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
_MONEY_TOL = Decimal("0.02")


def gstin_checksum_char(first14: str) -> str:
    """GSTIN ke pehle 14 chars se 15th checksum char nikalo (mod-36).

    Algorithm: har char ka code (0-9 -> 0-9, A-Z -> 10-35), baari-baari
    factor 1, 2 se guna, product ke quotient+remainder (base 36) jodo;
    checksum = (36 - kul % 36) % 36 wala char.
    """
    text = str(first14).strip().upper()
    if len(text) != 14 or any(c not in _GSTIN_CHARS for c in text):
        raise ValueError(f"GSTIN ke pehle 14 chars chahiye: {first14!r}")
    total = 0
    factor = 1
    for ch in text:
        product = _GSTIN_CHARS.index(ch) * factor
        total += product // 36 + product % 36
        factor = 2 if factor == 1 else 1
    return _GSTIN_CHARS[(36 - total % 36) % 36]


def validate_gstin(gstin: Any) -> dict[str, Any]:
    """GSTIN gehra check: format + state code + PAN hissa + checksum.

    Return dict: ``valid``, ``errors`` (list), aur sahi ho to
    ``state_code``, ``state_name``, ``pan``, ``entity_code``.
    Checksum sahi hona matlab number *type* sahi hua — GST portal par
    registration active hai ya nahi, yeh offline nahi pata chal sakta.
    """
    result: dict[str, Any] = {
        "valid": False, "errors": [], "gstin": None,
        "state_code": None, "state_name": None, "pan": None,
        "entity_code": None, "checksum_expected": None,
    }
    if not isinstance(gstin, str) or not gstin.strip():
        result["errors"].append(f"GSTIN khaali/galad type: {gstin!r}")
        return result
    text = gstin.strip().upper().replace(" ", "")
    result["gstin"] = text
    if len(text) != 15:
        result["errors"].append(
            f"GSTIN 15 chars ka hota hai, mila {len(text)}: {text!r}")
        return result
    if not _GSTIN_FULL_RE.match(text):
        result["errors"].append(
            "GSTIN format galat (2 digit state + 10 PAN + entity + Z + "
            f"checksum chahiye): {text!r}")
        return result
    state_code, pan = text[:2], text[2:12]
    result.update(state_code=state_code, pan=pan, entity_code=text[12])
    if state_code not in GST_STATE_CODES:
        result["errors"].append(f"GSTIN state code galat: {state_code}")
    else:
        result["state_name"] = GST_STATE_CODES[state_code]
    if not _PAN_RE.match(pan):  # regex se already pakka, phir bhi saaf error
        result["errors"].append(f"GSTIN ke andar PAN hissa galat: {pan}")
    expected = gstin_checksum_char(text[:14])
    result["checksum_expected"] = expected
    if text[14] != expected:
        result["errors"].append(
            f"GSTIN checksum galat: aakhri char '{text[14]}' hai, "
            f"'{expected}' hona chahiye (typing galti pakdi gayi)")
    result["valid"] = not result["errors"]
    return result


def _dec(voucher: Mapping[str, Any], key: str) -> Decimal | None:
    value = voucher.get(key)
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _state_code_of(value: Any) -> str | None:
    """State naam ('Maharashtra') ya code ('27'/27) -> 2-digit code ya None."""
    if value is None:
        return None
    text = str(value).strip()
    if text.isdigit():
        code = text.zfill(2)
        return code if code in GST_STATE_CODES else None
    lowered = text.lower()
    for code, name in GST_STATE_CODES.items():
        if name.lower() == lowered:
            return code
    return None


def check_voucher_deep(
    voucher: dict[str, Any],
    *,
    supplier_gstin: str | None = None,
    supplier_state: str | int | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Voucher deep check -> ``{"errors": [...], "warnings": [...]}``.

    Wave 2 ke ``validate_voucher`` ke saare check + yeh extra:
    - party GSTIN checksum/state (format se aage)
    - supplier state vs place_of_supply: intra-state par IGST, ya
      inter-state par CGST/SGST -> error
    - tax component-wise exact hisaab (Decimal, tolerance ₹0.02)
    - items: qty*rate = amount, items ka jod = taxable_value
    - total = taxable + tax + round_off (round_off ₹1 ke andar)
    - ledger_entries me party ledger = total, tax ledger = tax amount,
      sales/purchase ledger = taxable (naam mile tab)
    - warnings: future date, B2B Sales par GSTIN nahi, place_of_supply
      nahi diya (intra/inter confirm nahi ho paya)
    """
    errors: list[str] = list(validate_voucher(voucher))
    warnings: list[str] = []
    if not isinstance(voucher, dict):
        return {"errors": errors, "warnings": warnings}

    # --- GSTIN checksum (Wave 2 sirf format dekhta tha) ---
    gstin = voucher.get("party_gstin")
    party_state = None
    if gstin:
        info = validate_gstin(gstin)
        # Format wali error Wave 2 pehle hi de chuka — dohrao mat.
        errors += [e for e in info["errors"] if "format galat" not in e]
        party_state = info["state_code"]
    elif voucher.get("voucher_type") in ("Sales", "Debit Note"):
        warnings.append(
            "party GSTIN nahi diya — B2C hai to theek, B2B hai to buyer ko "
            "ITC nahi milega")

    # --- supplier / place of supply consistency ---
    sup_state = _state_code_of(supplier_state)
    if supplier_gstin:
        sup_info = validate_gstin(supplier_gstin)
        if not sup_info["valid"]:
            errors.append(f"supplier GSTIN galat: {'; '.join(sup_info['errors'])}")
        sup_state = sup_info["state_code"] or sup_state
    pos_raw = voucher.get("place_of_supply")
    pos_state = _state_code_of(pos_raw) or party_state
    if pos_raw and _state_code_of(pos_raw) is None:
        warnings.append(
            f"place_of_supply '{pos_raw}' state naam/code se match nahi hua "
            "— intra/inter-state confirm nahi ho paya")
    cgst = _dec(voucher, "cgst") or Decimal(0)
    sgst = _dec(voucher, "sgst") or Decimal(0)
    igst = _dec(voucher, "igst") or Decimal(0)
    if sup_state and pos_state and (cgst or sgst or igst):
        if sup_state == pos_state and igst > 0:
            errors.append(
                f"intra-state supply (supplier {sup_state} = place of supply "
                f"{pos_state}) par IGST nahi, CGST+SGST lagta hai")
        if sup_state != pos_state and (cgst > 0 or sgst > 0):
            errors.append(
                f"inter-state supply (supplier {sup_state} != place of "
                f"supply {pos_state}) par CGST/SGST nahi, IGST lagta hai")
    elif (cgst or sgst or igst) and not (sup_state and pos_state):
        warnings.append(
            "supplier state / place_of_supply pura nahi diya — CGST/SGST vs "
            "IGST sahi chuna hai ya nahi, confirm nahi ho paya")

    # --- tax component-wise exact hisaab (Decimal) ---
    taxable = _dec(voucher, "taxable_value")
    rate = _dec(voucher, "gst_rate")
    if taxable is not None and rate is not None and rate > 0:
        tax_total = (taxable * rate / Decimal(100)).quantize(Decimal("0.01"))
        if igst > 0 and abs(igst - tax_total) > _MONEY_TOL:
            errors.append(
                f"IGST hisaab galat: {igst}, taxable {taxable} par "
                f"{rate}% = {tax_total}")
        if cgst > 0 or sgst > 0:
            half = (tax_total / 2).quantize(Decimal("0.01"))
            for label, amount in (("CGST", cgst), ("SGST", sgst)):
                # Rounding se 1 paisa idhar-udhar chalega.
                if abs(amount - half) > _MONEY_TOL and \
                        abs(amount - (tax_total - half)) > _MONEY_TOL:
                    errors.append(
                        f"{label} hisaab galat: {amount}, {rate}% ke aadhe "
                        f"hisse ke hisaab se ~{half} hona chahiye")

    # --- items cross-check ---
    items = voucher.get("items") or []
    if isinstance(items, list) and items:
        items_total = Decimal(0)
        items_complete = True
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                items_complete = False
                continue
            qty, item_rate = _dec(item, "qty"), _dec(item, "rate")
            amount = _dec(item, "amount")
            if qty is not None and qty <= 0:
                errors.append(f"items[{i}]: qty positive hona chahiye: {qty}")
            if item_rate is not None and item_rate < 0:
                errors.append(f"items[{i}]: rate negative nahi: {item_rate}")
            if qty is not None and item_rate is not None:
                expected = (qty * item_rate).quantize(Decimal("0.01"))
                if amount is not None and abs(amount - expected) > _MONEY_TOL:
                    errors.append(
                        f"items[{i}] amount galat: {amount}, "
                        f"qty {qty} x rate {item_rate} = {expected}")
                amount = amount if amount is not None else expected
            if amount is None:
                items_complete = False
            else:
                items_total += amount
        if items_complete and taxable is not None and \
                abs(items_total - taxable) > Decimal("1.00"):
            errors.append(
                f"items ka jod ({items_total}) taxable_value ({taxable}) se "
                "match nahi karta")

    # --- total + round-off ---
    total = _dec(voucher, "total")
    round_off = _dec(voucher, "round_off") or Decimal(0)
    if abs(round_off) > 1:
        errors.append(f"round_off ₹1 ke andar hona chahiye: {round_off}")
    if taxable is not None and total is not None and round_off:
        expected_total = taxable + cgst + sgst + igst + round_off
        if abs(total - expected_total) > _MONEY_TOL:
            errors.append(
                f"total galat (round-off ke saath): {total}, taxable+tax+"
                f"round_off = {expected_total}")
        else:
            # Wave 2 ka total check round_off nahi jaanta — hisaab
            # round_off ke saath sahi hai to uski error hata do.
            errors = [e for e in errors if not e.startswith("total galat:")]

    # --- ledger entries vs GST hisaab cross-check ---
    entries = voucher.get("ledger_entries")
    if isinstance(entries, list) and entries and total is not None:
        party = str(voucher.get("party_name") or "").strip().lower()
        tax_ledgers = {
            str(voucher.get("cgst_ledger", "CGST")).lower(): cgst,
            str(voucher.get("sgst_ledger", "SGST")).lower(): sgst,
            str(voucher.get("igst_ledger", "IGST")).lower(): igst,
        }
        base_ledgers = {
            str(voucher.get("sales_ledger", "Sales A/c")).lower(),
            str(voucher.get("purchase_ledger", "Purchase A/c")).lower(),
        }
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("ledger_name") or "").strip()
            amount = _dec(entry, "amount")
            if amount is None:
                continue
            lowered = name.lower()
            if party and lowered == party and abs(amount - total) > _MONEY_TOL:
                errors.append(
                    f"party ledger '{name}' amount {amount} total {total} "
                    "se match nahi karta")
            elif lowered in tax_ledgers and tax_ledgers[lowered] > 0 and \
                    abs(amount - tax_ledgers[lowered]) > _MONEY_TOL:
                errors.append(
                    f"tax ledger '{name}' amount {amount}, GST hisaab "
                    f"{tax_ledgers[lowered]} se match nahi karta")
            elif lowered in base_ledgers and taxable is not None and \
                    abs(amount - taxable) > _MONEY_TOL:
                errors.append(
                    f"ledger '{name}' amount {amount} taxable_value "
                    f"{taxable} se match nahi karta")

    # --- date warning (future voucher aksar typing galti hoti hai) ---
    raw_date = voucher.get("date")
    vdate = None
    if isinstance(raw_date, datetime):
        vdate = raw_date.date()
    elif isinstance(raw_date, date):
        vdate = raw_date
    elif isinstance(raw_date, str):
        try:
            vdate = datetime.strptime(raw_date.strip(), "%Y-%m-%d").date()
        except ValueError:
            vdate = None
    if vdate is not None and vdate > (today or date.today()):
        warnings.append(
            f"voucher date future me hai ({vdate.isoformat()}) — "
            "advance entry hai ya typing galti, confirm karo")

    return {"errors": errors, "warnings": warnings}


def validate_voucher_deep(
    voucher: dict[str, Any], **kwargs: Any
) -> list[str]:
    """Sirf errors ki list (khaali = deep check pass). Warnings ke liye
    ``check_voucher_deep`` use karo."""
    return check_voucher_deep(voucher, **kwargs)["errors"]


def audit_vouchers(
    vouchers: Sequence[dict[str, Any]], **kwargs: Any
) -> dict[str, Any]:
    """Poora batch audit: har voucher deep check + duplicate pakadna.

    Duplicate = same voucher_type + voucher_number (number diya ho tab),
    ya same party + date + total (bina number wale, warning level).
    Return: ``ok``, ``per_voucher`` [{index, errors, warnings}],
    ``duplicates`` [str], ``totals`` {taxable, tax, grand}.
    """
    per_voucher = []
    seen_number: dict[tuple[str, str], int] = {}
    seen_shape: dict[tuple[str, str, str], int] = {}
    duplicates: list[str] = []
    sum_taxable = sum_tax = sum_total = Decimal(0)

    for i, voucher in enumerate(vouchers):
        result = check_voucher_deep(voucher, **kwargs)
        per_voucher.append({"index": i, **result})
        if not isinstance(voucher, dict):
            continue
        number = str(voucher.get("voucher_number") or "").strip()
        if number:
            key = (str(voucher.get("voucher_type")), number)
            if key in seen_number:
                duplicates.append(
                    f"voucher[{i}] duplicate hai: {key[0]} number "
                    f"'{number}' voucher[{seen_number[key]}] me bhi hai")
            else:
                seen_number[key] = i
        else:
            shape = (
                str(voucher.get("party_name") or "").strip().lower(),
                str(voucher.get("date") or ""),
                str(voucher.get("total") or ""),
            )
            if all(shape) and shape in seen_shape:
                duplicates.append(
                    f"voucher[{i}] shayad duplicate hai: same party/date/"
                    f"total voucher[{seen_shape[shape]}] jaisa (number nahi "
                    "diya, confirm karo)")
            elif all(shape):
                seen_shape[shape] = i
        sum_taxable += _dec(voucher, "taxable_value") or Decimal(0)
        sum_tax += ((_dec(voucher, "cgst") or Decimal(0))
                    + (_dec(voucher, "sgst") or Decimal(0))
                    + (_dec(voucher, "igst") or Decimal(0)))
        sum_total += _dec(voucher, "total") or Decimal(0)

    ok = all(not v["errors"] for v in per_voucher) and not any(
        "duplicate hai:" in d for d in duplicates)
    return {
        "ok": ok,
        "count": len(vouchers),
        "per_voucher": per_voucher,
        "duplicates": duplicates,
        "totals": {
            "taxable": float(sum_taxable),
            "tax": float(sum_tax),
            "grand": float(sum_total),
        },
    }


def build_tally_xml_deep(
    vouchers: Sequence[dict[str, Any]],
    *,
    company_name: str | None = None,
    supplier_gstin: str | None = None,
    supplier_state: str | int | None = None,
) -> str:
    """Deep validation ke baad hi Tally XML banao.

    Koi bhi voucher deep check fail kare (checksum galat, hisaab galat,
    duplicate) to ``ValueError`` — galat entry ka XML banta hi nahi.
    Import Tally me user khud karega (T2), pehle test company me.
    """
    audit = audit_vouchers(
        vouchers, supplier_gstin=supplier_gstin,
        supplier_state=supplier_state)
    problems: list[str] = []
    for entry in audit["per_voucher"]:
        problems += [f"voucher[{entry['index']}]: {e}" for e in entry["errors"]]
    problems += [d for d in audit["duplicates"] if "duplicate hai:" in d]
    if problems:
        raise ValueError("; ".join(problems))

    # Round-off wala voucher: Wave 2 builder round_off nahi jaanta, isiliye
    # explicit ledger entries bana kar "Round Off" ledger jodo, taaki
    # debit=credit asli total par balance ho. Wave 2 validation ke liye
    # copy me total bina round-off wala rakha jata hai (party ledger
    # amount entries me asli total hi rehta hai).
    prepared: list[dict[str, Any]] = []
    for voucher in vouchers:
        round_off = _dec(voucher, "round_off") or Decimal(0)
        if not round_off or voucher.get("ledger_entries"):
            prepared.append(voucher)
            continue
        from .skills_impl import _ledger_entries_for
        entries = _ledger_entries_for(voucher)
        is_sales = voucher.get("voucher_type") == "Sales"
        entries.append({
            "ledger_name": voucher.get("round_off_ledger", "Round Off"),
            "amount": float(abs(round_off)),
            "is_debit": (round_off < 0) if is_sales else (round_off > 0),
        })
        adjusted = dict(voucher)
        adjusted["ledger_entries"] = entries
        if _dec(voucher, "total") is not None:
            adjusted["total"] = float(_dec(voucher, "total") - round_off)
        prepared.append(adjusted)
    return build_tally_xml(prepared, company_name=company_name)
