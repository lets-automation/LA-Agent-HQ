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


# --------------------------------------------------------------------------------------------- Excel charts, PowerPoint

CHART_TYPES = ("bar", "column", "line", "pie")


def _number(value: str) -> float | str:
    cleaned = value.replace(",", "").replace("₹", "").replace("$", "").replace("%", "").strip()
    try:
        return float(cleaned) if cleaned else value
    except ValueError:
        return value


def _num0(value: object) -> float:
    n = _number(str(value))
    return n if isinstance(n, float) else 0.0


def csv_to_xlsx_chart(text: str, title: str, chart: dict | None) -> bytes:
    """A dataset as Excel with numbers as numbers and (if `chart` is given) a native Excel chart next to the table.
    chart = {"type": bar|column|line|pie, "x": <label column>, "y": [<numeric columns>], "title": str}."""
    import openpyxl
    from openpyxl.chart import BarChart, LineChart, PieChart, Reference
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    rows = list(csv.reader(io.StringIO(text)))
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = re.sub(r"[\\/*?:\[\]]", "", title)[:31] or "Data"
    if rows:
        header = rows[0]
        ws.append(header)
        for r in rows[1:]:
            ws.append([_number(v) for v in r])
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="0F172A")
        for col in ws.columns:
            width = max((len(str(c.value or "")) for c in col), default=8)
            ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 8), 60)
        ws.freeze_panes = "A2"
        if chart and len(rows) > 1:
            kind = str(chart.get("type") or "column").lower()
            x = chart.get("x") or header[0]
            ys = [y for y in (chart.get("y") or header[1:2]) if y in header]
            if x in header and ys and kind in CHART_TYPES:
                xi = header.index(x) + 1
                ch = PieChart() if kind == "pie" else LineChart() if kind == "line" else BarChart()
                if isinstance(ch, BarChart):
                    ch.type = "bar" if kind == "bar" else "col"
                ch.title = str(chart.get("title") or title)[:120]
                ch.height, ch.width = 9, 16
                last = len(rows)
                for y in (ys[:1] if kind == "pie" else ys[:6]):
                    yi = header.index(y) + 1
                    ch.add_data(Reference(ws, min_col=yi, min_row=1, max_row=last), titles_from_data=True)
                ch.set_categories(Reference(ws, min_col=xi, min_row=2, max_row=last))
                ws.add_chart(ch, f"{get_column_letter(len(header) + 2)}2")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def slides_to_pptx(deck: dict, *, company: str = "Lets Automation", tagline: str = "") -> bytes:
    """A deck as PowerPoint: a title slide, then one slide per item with a title, bullets, an optional table or
    native chart, and speaker notes. deck = {"title", "subtitle", "slides": [{"title", "bullets",
    "table": {"columns", "rows"}, "chart": {"type", "categories", "series": [{"name", "values"}]}, "notes"}]}."""
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor as PRGB
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
    from pptx.util import Emu, Inches, Pt

    brand, accent, muted, white = PRGB(0x0F, 0x17, 0x2A), PRGB(0x25, 0x63, 0xEB), PRGB(0x64, 0x74, 0x8B), PRGB(0xFF, 0xFF, 0xFF)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]

    def text_box(slide, left, top, width, height, text, size, *, bold=False, color=brand):  # type: ignore[no-untyped-def]
        box = slide.shapes.add_textbox(left, top, width, height)
        tf = box.text_frame
        tf.word_wrap = True
        tf.text = text
        p = tf.paragraphs[0]
        p.font.size, p.font.bold, p.font.color.rgb = Pt(size), bold, color
        return tf

    def rect(slide, left, top, width, height, color):  # type: ignore[no-untyped-def]
        shape = slide.shapes.add_shape(1, left, top, width, height)
        shape.fill.solid()
        shape.fill.fore_color.rgb = color
        shape.line.fill.background()

    cover = prs.slides.add_slide(blank)
    rect(cover, 0, 0, prs.slide_width, prs.slide_height, brand)
    rect(cover, Inches(0.8), Inches(2.35), Inches(1.2), Inches(0.08), accent)
    text_box(cover, Inches(0.8), Inches(2.6), Inches(11.5), Inches(1.4), str(deck.get("title") or "Presentation"), 40, bold=True, color=white)
    text_box(cover, Inches(0.8), Inches(4.0), Inches(11.5), Inches(0.8), str(deck.get("subtitle") or tagline or company), 18,
             color=PRGB(0xCB, 0xD5, 0xE1))  # fmt: skip

    chart_types = {"bar": XL_CHART_TYPE.BAR_CLUSTERED, "column": XL_CHART_TYPE.COLUMN_CLUSTERED, "line": XL_CHART_TYPE.LINE_MARKERS,
                   "pie": XL_CHART_TYPE.PIE}  # fmt: skip
    for n, item in enumerate(deck.get("slides") or [], start=2):
        slide = prs.slides.add_slide(blank)
        text_box(slide, Inches(0.6), Inches(0.4), Inches(12), Inches(0.9), str(item.get("title") or ""), 30, bold=True)
        top = Inches(1.4)
        table = item.get("table") or {}
        chart = item.get("chart") or {}
        has_table = bool(table.get("columns"))
        has_chart = bool(chart.get("categories") and chart.get("series")) and not has_table
        bullets = [str(b) for b in item.get("bullets") or []][:8]
        if bullets:
            box = slide.shapes.add_textbox(Inches(0.6), top, Inches(5.6) if (has_table or has_chart) else Inches(12), Inches(5.2))
            tf = box.text_frame
            tf.word_wrap = True
            for i, b in enumerate(bullets):
                p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                p.text = f"• {b}"
                p.font.size, p.font.color.rgb = Pt(18 if (has_table or has_chart) else 20), brand
                p.space_after = Pt(10)
        left = Inches(6.6) if bullets else Inches(0.6)
        width = Inches(6.1) if bullets else Inches(12)
        if has_table:
            cols = [str(c) for c in table["columns"]][:8]
            rows = [[str(v) for v in r][: len(cols)] for r in (table.get("rows") or [])][:12]
            shape = slide.shapes.add_table(len(rows) + 1, len(cols), left, top, width, Emu(Inches(0.4) * (len(rows) + 1)))
            for ci, c in enumerate(cols):
                cell = shape.table.cell(0, ci)
                cell.text = c
                cell.text_frame.paragraphs[0].font.bold = True
                cell.text_frame.paragraphs[0].font.size = Pt(12)
            for ri, r in enumerate(rows, start=1):
                for ci in range(len(cols)):
                    cell = shape.table.cell(ri, ci)
                    cell.text = r[ci] if ci < len(r) else ""
                    cell.text_frame.paragraphs[0].font.size = Pt(11)
        if has_chart:
            data = CategoryChartData()
            data.categories = [str(c) for c in chart["categories"]][:20]
            for s in chart["series"][:6]:
                data.add_series(str(s.get("name") or "Series"), [v if isinstance(v, int | float) else _num0(v) for v in s.get("values") or []])
            kind = chart_types.get(str(chart.get("type") or "column"), XL_CHART_TYPE.COLUMN_CLUSTERED)
            gframe = slide.shapes.add_chart(kind, left, top, width, Inches(5.0), data)
            gframe.chart.has_legend = len(chart["series"]) > 1 or kind == XL_CHART_TYPE.PIE
            if gframe.chart.has_legend:
                gframe.chart.legend.position = XL_LEGEND_POSITION.BOTTOM
                gframe.chart.legend.include_in_layout = False
        if item.get("notes"):
            slide.notes_slide.notes_text_frame.text = str(item["notes"])[:3000]
        rect(slide, 0, prs.slide_height - Inches(0.08), prs.slide_width, Inches(0.08), accent)
        text_box(slide, Inches(0.5), prs.slide_height - Inches(0.5), Inches(8), Inches(0.3), company, 10, color=muted)
        text_box(slide, prs.slide_width - Inches(1.2), prs.slide_height - Inches(0.5), Inches(0.8), Inches(0.3), str(n), 10, color=muted)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def content_disposition(filename: str, fallback: str = "download") -> str:
    """`attachment` header for any file name, Gujarati/Hindi/emoji included (RFC 6266 + RFC 5987).

    HTTP headers are Latin-1, so non-ASCII names go in `filename*` (UTF-8, percent-encoded) with an ASCII
    `filename` fallback for old clients."""
    from urllib.parse import quote

    name = " ".join(filename.replace("/", "-").replace("\\", "-").split())[:120] or fallback
    stem, dot, ext = name.rpartition(".")
    ascii_stem = "".join(ch if ch.isascii() and (ch.isalnum() or ch in " -_") else "_" for ch in (stem if dot else name)).strip(" _")
    ascii_name = (ascii_stem or fallback) + (f".{ext}" if dot and ext.isascii() else "")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"

