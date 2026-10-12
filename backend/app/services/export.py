"""Exports: Markdown deliverables -> .docx (headings, lists, tables, code, bold/italic) and CSV datasets -> .xlsx."""

from __future__ import annotations

import csv
import io
import re

from datetime import datetime
from zoneinfo import ZoneInfo

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from app.config import get_settings

BRAND = RGBColor(0x0F, 0x17, 0x2A)  # slate-900
ACCENT = RGBColor(0x25, 0x63, 0xEB)  # blue-600
MUTED = RGBColor(0x64, 0x74, 0x8B)

_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)")


def _inline(paragraph: object, text: str) -> None:
    """Add text with **bold**, *italic* and `code` runs."""
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            paragraph.add_run(part[2:-2]).bold = True  # type: ignore[attr-defined]
        elif part.startswith("`") and part.endswith("`"):
            run = paragraph.add_run(part[1:-1])  # type: ignore[attr-defined]
            run.font.name = "Consolas"
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            paragraph.add_run(part[1:-1]).italic = True  # type: ignore[attr-defined]
        else:
            paragraph.add_run(part)  # type: ignore[attr-defined]


def _table(document: docx.document.Document, rows: list[str]) -> None:
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    cells = [r for r in cells if not all(re.fullmatch(r":?-{2,}:?", c) for c in r if c)]  # drop |---| separators
    if not cells:
        return
    width = max(len(r) for r in cells)
    table = document.add_table(rows=len(cells), cols=width)
    table.style = "Table Grid"
    for i, row in enumerate(cells):
        for j in range(width):
            p = table.cell(i, j).paragraphs[0]
            _inline(p, row[j] if j < len(row) else "")
            if i == 0:
                for run in p.runs:
                    run.bold = True


def _bottom_border(p: object, color: str = "2563EB", size: int = 12) -> None:
    ppr = p._p.get_or_add_pPr()  # type: ignore[attr-defined]
    bdr, bottom = OxmlElement("w:pBdr"), OxmlElement("w:bottom")
    for k, v in {"w:val": "single", "w:sz": str(size), "w:space": "4", "w:color": color}.items():
        bottom.set(qn(k), v)
    bdr.append(bottom)
    ppr.append(bdr)


def _letterhead(document: docx.document.Document) -> None:
    """Company letterhead + confidential footer (ported from la-agent-office's proposal export)."""
    s = get_settings()
    p = document.sections[0].header.paragraphs[0]
    r = p.add_run(s.company_name)
    r.bold, r.font.size, r.font.color.rgb = True, Pt(16), BRAND
    if s.company_tagline:
        t = p.add_run(f"   {s.company_tagline}")
        t.font.size, t.font.color.rgb = Pt(9), MUTED
    contact = " · ".join(x for x in (s.company_address, s.company_phone, s.company_email, s.company_website) if x)
    if contact:
        c = document.sections[0].header.add_paragraph()
        cr = c.add_run(contact)
        cr.font.size, cr.font.color.rgb = Pt(8.5), MUTED
        _bottom_border(c)
    else:
        _bottom_border(p)
    fp = document.sections[0].footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fr = fp.add_run(f"{s.company_name} — Confidential")
    fr.font.size, fr.font.color.rgb = Pt(8), MUTED


def markdown_to_docx(markdown: str, title: str, *, subtitle: str = "", branded: bool = False) -> bytes:
    """Render a Markdown deliverable as a Word document (`branded` = letterhead, for proposals)."""
    document = docx.Document()
    styles = document.styles
    styles["Normal"].font.name = "Calibri"
    styles["Normal"].font.size = Pt(11)
    if branded:
        _letterhead(document)
        for level, size in ((1, 15), (2, 12.5)):
            hs = styles[f"Heading {level}"]
            hs.font.name, hs.font.size, hs.font.color.rgb = "Calibri", Pt(size), BRAND if level == 1 else ACCENT
        t = document.add_paragraph()
        tr = t.add_run(title)
        tr.bold, tr.font.size, tr.font.color.rgb = True, Pt(22), BRAND
        today = datetime.now(ZoneInfo(get_settings().timezone)).strftime("%d %B %Y")
        meta = document.add_paragraph()
        mr = meta.add_run(f"{subtitle + '  ·  ' if subtitle else ''}{today}")
        mr.font.size, mr.font.color.rgb = Pt(10), MUTED
        # The title is already set; drop a duplicate leading "# Title" from the Markdown.
        markdown = re.sub(r"\A\s*#\s+.+\n", "", markdown + "\n", count=1).rstrip("\n")
    else:
        heading = document.add_heading(title, level=0)
        heading.alignment = WD_ALIGN_PARAGRAPH.LEFT
        if subtitle:
            p = document.add_paragraph(subtitle)
            p.runs[0].font.color.rgb = MUTED

    lines = markdown.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            code: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            p = document.add_paragraph()
            run = p.add_run("\n".join(code))
            run.font.name = "Consolas"
            run.font.size = Pt(9)
        elif stripped.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i])
                i += 1
            _table(document, rows)
            continue
        elif m := re.match(r"^(#{1,6})\s+(.*)", stripped):
            document.add_heading(m.group(2), level=min(len(m.group(1)), 4))
        elif m := re.match(r"^[-*+]\s+(.*)", stripped):
            _inline(document.add_paragraph(style="List Bullet"), m.group(1))
        elif m := re.match(r"^\d+[.)]\s+(.*)", stripped):
            _inline(document.add_paragraph(style="List Number"), m.group(1))
        elif stripped.startswith(">"):
            p = document.add_paragraph(style="Quote")
            _inline(p, stripped.lstrip("> "))
        elif stripped:
            _inline(document.add_paragraph(), stripped)
        i += 1

    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def csv_to_xlsx(text: str, title: str) -> bytes:
    """A CSV dataset as an Excel workbook (header row bold, columns sized)."""
    import openpyxl
    from openpyxl.styles import Font

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = re.sub(r"[\\/*?:\[\]]", "", title)[:31] or "Data"
    for row in csv.reader(io.StringIO(text)):
        ws.append(row)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for col in ws.columns:
        width = max((len(str(c.value or "")) for c in col), default=8)
        ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 8), 60)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
