"""Renderers: Markdown, PDF (reportlab) and Word (python-docx)."""
from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

from .model import Block

# ------------------------------------------------------------------ markdown
def _md(t: str) -> str:
    return str(t).replace("|", "\\|").replace("\n", " ")


def to_markdown(blocks: list[Block]) -> str:
    out: list[str] = []
    for blk in blocks:
        k = blk[0]
        if k == "title":
            out.append(f"# {blk[1]}\n")
        elif k == "subtitle":
            out.append(f"*{blk[1]}*\n")
        elif k == "banner":
            out.append(f"> **{blk[1]}**\n")
        elif k == "h1":
            out.append(f"\n## {blk[1]}\n")
        elif k == "h2":
            out.append(f"\n### {blk[1]}\n")
        elif k == "p":
            out.append(f"{blk[1]}\n")
        elif k == "bullets":
            out.extend(f"- {x}" for x in blk[1])
            out.append("")
        elif k == "table":
            head, rows = blk[1], blk[2]
            out.append("| " + " | ".join(head) + " |")
            out.append("|" + "---|" * len(head))
            out.extend("| " + " | ".join(_md(c) for c in r) + " |" for r in rows)
            out.append("")
    return "\n".join(out)


# ------------------------------------------------------------------ pdf
def to_pdf(blocks: list[Block], path: Path) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer,
                                    Table, TableStyle)

    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    fdir = Path(__file__).with_name("fonts")
    reg, bold, ital = "Helvetica", "Helvetica-Bold", "Helvetica-Oblique"
    try:   # DejaVu Sans is bundled so characters like the rupee sign print correctly
        pdfmetrics.registerFont(TTFont("DejaVu", str(fdir / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(fdir / "DejaVuSans-Bold.ttf")))
        pdfmetrics.registerFont(TTFont("DejaVu-Italic", str(fdir / "DejaVuSans-Oblique.ttf")))
        addMapping("DejaVu", 0, 0, "DejaVu")
        addMapping("DejaVu", 1, 0, "DejaVu-Bold")
        addMapping("DejaVu", 0, 1, "DejaVu-Italic")
        addMapping("DejaVu", 1, 1, "DejaVu-Bold")
        reg, bold, ital = "DejaVu", "DejaVu-Bold", "DejaVu-Italic"
    except Exception:  # noqa: BLE001  (fall back to the built-in font)
        pass

    ss = getSampleStyleSheet()
    for name in ("Title", "Heading1", "Heading3"):
        ss[name].fontName = bold
        ss[name].keepWithNext = 1
    ss["Italic"].fontName = ital
    body = ParagraphStyle("b", parent=ss["BodyText"], fontName=reg, fontSize=9, leading=12.5)
    cell = ParagraphStyle("c", parent=body, fontSize=7.5, leading=9.5)
    cellh = ParagraphStyle("ch", parent=cell, fontName=bold, textColor=colors.white)
    banner = ParagraphStyle("bn", parent=body, backColor=colors.HexColor("#FFF4CE"),
                            borderPadding=6, fontName=bold)
    P = lambda t, st: Paragraph(escape(str(t)), st)          # noqa: E731  (escape: text is untrusted)

    story: list = []
    for blk in blocks:
        k = blk[0]
        if k == "title":
            story += [P(blk[1], ss["Title"])]
        elif k == "subtitle":
            story += [P(blk[1], ss["Italic"]), Spacer(1, 6)]
        elif k == "banner":
            story += [P(blk[1], banner), Spacer(1, 8)]
        elif k == "h1":
            story += [Spacer(1, 8), P(blk[1], ss["Heading1"])]
        elif k == "h2":
            story += [P(blk[1], ss["Heading3"])]
        elif k == "p":
            story += [P(blk[1], body), Spacer(1, 3)]
        elif k == "bullets":
            story += [ListFlowable([ListItem(P(x, body)) for x in blk[1]], bulletType="bullet",
                                   leftIndent=12), Spacer(1, 4)]
        elif k == "table":
            head, rows = blk[1], blk[2]
            weights = blk[3] if len(blk) > 3 else [1 / len(head)] * len(head)
            data = [[P(h, cellh) for h in head]] + [[P(c, cell) for c in r] for r in rows]
            width = 180 * mm
            t = Table(data, colWidths=[width * w for w in weights], repeatRows=1)
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2F4F6F")),
                                   ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
                                   ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story += [t, Spacer(1, 6)]

    def footer(c, doc):
        c.saveState()
        c.setFont(reg, 7.5)
        c.drawString(15 * mm, 8 * mm, "Generated from a run report by gtm-report")
        c.drawRightString(195 * mm, 8 * mm, f"Page {doc.page}")
        c.restoreState()

    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                      topMargin=15 * mm, bottomMargin=15 * mm,
                      title="GTM plan", author="gtm-report").build(story, onFirstPage=footer,
                                                                   onLaterPages=footer)


# ------------------------------------------------------------------ docx
def to_docx(blocks: list[Block], path: Path) -> None:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.styles["Normal"].font.size = Pt(10)
    for blk in blocks:
        k = blk[0]
        if k == "title":
            doc.add_heading(blk[1], 0)
        elif k == "subtitle":
            doc.add_paragraph(blk[1]).italic = True
        elif k == "banner":
            r = doc.add_paragraph().add_run(blk[1])
            r.bold = True
        elif k == "h1":
            doc.add_heading(blk[1], 1)
        elif k == "h2":
            doc.add_heading(blk[1], 3)
        elif k == "p":
            doc.add_paragraph(blk[1])
        elif k == "bullets":
            for x in blk[1]:
                doc.add_paragraph(x, style="List Bullet")
        elif k == "table":
            head, rows = blk[1], blk[2]
            t = doc.add_table(rows=1, cols=len(head), style="Light Grid Accent 1")
            for i, h in enumerate(head):
                t.rows[0].cells[i].text = h
            for r in rows:
                cells = t.add_row().cells
                for i, c in enumerate(r):
                    cells[i].text = str(c)
            doc.add_paragraph()
    doc.save(str(path))
