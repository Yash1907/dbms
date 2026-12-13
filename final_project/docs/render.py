"""Render the final Markdown deliverables as paginated submission PDFs."""

from html import escape
from pathlib import Path
import re

from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from .ERD import PDF, drawio, pdf

INK = colors.HexColor("#163638")
TEAL = colors.HexColor("#136358")
BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=10, leading=14, textColor=INK, spaceAfter=8)
TITLE = ParagraphStyle("title", parent=BODY, fontName="Helvetica-Bold", fontSize=25, leading=29, spaceAfter=15)
HEADING = ParagraphStyle("heading", parent=BODY, fontName="Helvetica-Bold", fontSize=15, leading=18, spaceBefore=10, keepWithNext=True)
CELL = ParagraphStyle("cell", parent=BODY, fontSize=8.5, leading=11, spaceAfter=0)
TOP = ParagraphStyle("top", parent=CELL, fontName="Helvetica-Bold", textColor=colors.white)


def markup(text):
    text = escape(text.replace("→", " to ").replace("–", "-").replace("—", "-").replace("’", "'").replace("“", '"').replace("”", '"'))
    return re.sub(r"`([^`]+)`", r'<font face="Courier">\1</font>', text)


def footer(canvas, doc):
    canvas.saveState()
    canvas.setStrokeColor(colors.HexColor("#cddbd3"))
    canvas.line(50, 42, 562, 42)
    canvas.setFont("Helvetica", 9)
    canvas.setFillColor(TEAL)
    canvas.drawString(50, 28, "KOHA-Lite  /  Final project")
    canvas.drawRightString(562, 28, str(doc.page))
    canvas.restoreState()


def render(source, destination):
    story = []
    lines = iter(source.read_text(encoding="utf-8").splitlines())
    for line in lines:
        if not line.strip():
            continue
        if line.startswith("|"):
            header = line.strip("|").split("|")
            next(lines)
            rows = [[Paragraph(markup(cell.strip()), TOP) for cell in header]]
            for item in lines:
                if not item.startswith("|"):
                    break
                rows.append([Paragraph(markup(cell.strip()), CELL) for cell in item.strip("|").split("|")])
            if header[0].strip() == "ID":
                widths = (0.72*inch, 3.04*inch, 3.34*inch)
            elif header[0].strip() == "Requirement":
                widths = (1.04*inch, 3.12*inch, 2.94*inch)
            else:
                widths = (1.46*inch, 2.82*inch, 2.82*inch)
            table = LongTable(rows, colWidths=widths, repeatRows=1, hAlign="LEFT")
            table.setStyle(TableStyle([
                ("BACKGROUND", (0,0), (-1,0), TEAL), ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#edf5ef")]),
                ("VALIGN", (0,0), (-1,-1), "TOP"), ("BOTTOMPADDING", (0,0), (-1,-1), 7), ("TOPPADDING", (0,0), (-1,-1), 7),
            ]))
            story.extend((KeepTogether([table]) if len(rows) <= 5 else table, Spacer(1, 12)))
        elif line.startswith("## "):
            story.append(Paragraph(markup(line[3:]), HEADING))
        elif line.startswith("### "):
            story.append(Paragraph(markup(line[4:]), HEADING))
        elif line.startswith("# "):
            story.append(Paragraph(markup(line[2:]), TITLE))
        else:
            story.append(Paragraph(markup(line), BODY))
    document = SimpleDocTemplate(str(destination), title=source.stem.replace("_", " "),
                                 pagesize=(612,792), leftMargin=50, rightMargin=50, topMargin=46, bottomMargin=56)
    document.build(story, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    for name in ("FRD", "TDD", "Testing_Plan"):
        render(Path(__file__).with_name(f"{name}.md"), PDF / f"KOHA-Lite_Final_{name}.pdf")
    drawio()
    pdf()
