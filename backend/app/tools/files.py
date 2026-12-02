"""Finished files (Group D): `make_slides` (a PowerPoint deck) and `make_spreadsheet` (Excel with a native chart).
Both are saved as deliverables; the Board downloads them from the chat card or the task."""

from __future__ import annotations

import csv
import io
import json
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.db.session import sessionmaker
from app.models import Deliverable, DeliverableKind
from app.tools.base import Tool, ToolContext, register


class TableIn(BaseModel):
    columns: list[str] = Field(min_length=1, max_length=8)
    rows: list[list[str | float | int]] = Field(default_factory=list, max_length=12)


class SeriesIn(BaseModel):
    name: str = Field(max_length=60)
    values: list[float] = Field(max_length=20)


class ChartIn(BaseModel):
    type: Literal["column", "bar", "line", "pie"] = "column"
    categories: list[str] = Field(min_length=1, max_length=20)
    series: list[SeriesIn] = Field(min_length=1, max_length=6)


class SlideIn(BaseModel):
    title: str = Field(max_length=120)
    bullets: list[str] = Field(default_factory=list, max_length=8, description="Short points (max ~15 words each)")
    table: TableIn | None = None
    chart: ChartIn | None = Field(default=None, description="A native chart (ignored if the slide has a table)")
    notes: str = Field(default="", max_length=3000, description="Speaker notes")


class SlidesInput(BaseModel):
    title: str = Field(max_length=200)
    subtitle: str = Field(default="", max_length=200)
    slides: list[SlideIn] = Field(min_length=1, max_length=25)


async def _save(ctx: ToolContext, title: str, kind: DeliverableKind, content: str, meta: dict | None = None) -> int:
    async with sessionmaker()() as db:
        d = Deliverable(title=title, kind=kind, content=content, meta=meta or {}, task_id=ctx.task_id, agent_id=ctx.agent_id)
        db.add(d)
        await db.commit()
        return d.id


async def _slides(ctx: ToolContext, args: SlidesInput) -> str:
    deliverable_id = await _save(ctx, args.title, DeliverableKind.slides, json.dumps(args.model_dump(), ensure_ascii=False))
    await ctx.card({"kind": "deliverable", "deliverable_id": deliverable_id, "title": args.title, "format": "pptx"})
    return f"Saved deck #{deliverable_id} ({len(args.slides) + 1} slides): {args.title}. The Board can download it as PowerPoint."


class SheetInput(BaseModel):
    title: str = Field(max_length=200)
    columns: list[str] = Field(min_length=1, max_length=30)
    rows: list[list[str | float | int | None]] = Field(max_length=5000)
    chart_type: Literal["none", "column", "bar", "line", "pie"] = "none"
    chart_x: str | None = Field(default=None, description="Label column for the chart (default: the first column)")
    chart_y: list[str] = Field(default_factory=list, description="Numeric column(s) to plot")
    chart_title: str = ""

    @model_validator(mode="after")
    def _columns_exist(self) -> SheetInput:
        bad = [c for c in [self.chart_x, *self.chart_y] if c and c not in self.columns]
        if bad:
            raise ValueError(f"chart columns not in the table: {', '.join(bad)}")
        return self


async def _sheet(ctx: ToolContext, args: SheetInput) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(args.columns)
    for r in args.rows:
        writer.writerow(["" if v is None else v for v in r][: len(args.columns)])
    chart = None
    if args.chart_type != "none":
        chart = {"type": args.chart_type, "x": args.chart_x or args.columns[0],
                 "y": args.chart_y or [c for c in args.columns[1:2]], "title": args.chart_title or args.title}  # fmt: skip
    deliverable_id = await _save(ctx, args.title, DeliverableKind.dataset, buf.getvalue(), {"chart": chart} if chart else None)
    await ctx.card({"kind": "deliverable", "deliverable_id": deliverable_id, "title": args.title, "format": "xlsx"})
    return f"Saved spreadsheet #{deliverable_id} ({len(args.rows)} rows{', with a ' + args.chart_type + ' chart' if chart else ''}): {args.title}."


register(Tool(
    name="make_slides",
    description="Make a PowerPoint deck (title slide + up to 25 slides with bullets, a table or a native chart, and speaker notes). Saved as a deliverable.",
    input_model=SlidesInput, side_effect="write", handler=_slides, status=lambda a: f"Made slides: {a.title}",
))  # fmt: skip
register(Tool(
    name="make_spreadsheet",
    description="Make an Excel spreadsheet from rows (numbers stay numbers), optionally with a native chart. Saved as a deliverable.",
    input_model=SheetInput, side_effect="write", handler=_sheet, status=lambda a: f"Made spreadsheet: {a.title}",
))  # fmt: skip
