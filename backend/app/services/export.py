"""Exports: Markdown deliverables -> .docx (headings, lists, tables, code, bold/italic) and CSV datasets -> .xlsx."""

from __future__ import annotations

import csv
import io
import re

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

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


def markdown_to_docx(markdown: str, title: str, *, subtitle: str = "") -> bytes:
    """Render a Markdown deliverable as a Word document."""
    document = docx.Document()
    styles = document.styles
    styles["Normal"].font.name = "Calibri"
    styles["Normal"].font.size = Pt(11)
    heading = document.add_heading(title, level=0)
    heading.alignment = WD_ALIGN_PARAGRAPH.LEFT
    if subtitle:
        p = document.add_paragraph(subtitle)
        p.runs[0].font.color.rgb = RGBColor(0x6B, 0x72, 0x80)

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
