"""Render the handbook Markdown to an A4 PDF with embedded Traditional Chinese fonts."""
import argparse
import html
from pathlib import Path
import re

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether,
)
from reportlab.platypus.tableofcontents import TableOfContents


def inline(text):
    text = html.escape(text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`([^`]+)`", r'<font color="#164e63">\1</font>', text)
    text = re.sub(r"(https://[^\s<]+)", r'<link href="\1" color="#126c86">\1</link>', text)
    return text


def main():
    p = argparse.ArgumentParser()
    p.add_argument("markdown", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    pdfmetrics.registerFont(TTFont("TC", "C:/Windows/Fonts/msjh.ttc", subfontIndex=0))
    pdfmetrics.registerFont(TTFont("TCBold", "C:/Windows/Fonts/msjhbd.ttc", subfontIndex=0))
    pdfmetrics.registerFontFamily("TC", normal="TC", bold="TCBold", italic="TC", boldItalic="TCBold")
    styles = {
        "body": ParagraphStyle("body", fontName="TC", fontSize=10.2, leading=16,
                               wordWrap="CJK", spaceAfter=7),
        "title": ParagraphStyle("title", fontName="TCBold", fontSize=25, leading=34,
                                wordWrap="CJK", spaceBefore=25, spaceAfter=19, textColor=colors.HexColor("#123b51")),
        "h2": ParagraphStyle("h2", fontName="TCBold", fontSize=15, leading=21,
                             wordWrap="CJK", spaceBefore=17, spaceAfter=10, keepWithNext=True,
                             textColor=colors.HexColor("#123b51")),
        "cell": ParagraphStyle("cell", fontName="TC", fontSize=9.1, leading=13.5, wordWrap="CJK"),
        "head": ParagraphStyle("head", fontName="TCBold", fontSize=9.1, leading=13.5,
                               wordWrap="CJK", textColor=colors.white),
        "code": ParagraphStyle("code", fontName="TC", fontSize=8.1, leading=12.5, wordWrap="CJK"),
    }
    width, height = A4
    usable = width - 38*mm

    class ManualDoc(SimpleDocTemplate):
        def afterFlowable(self, flowable):
            if isinstance(flowable, Paragraph) and flowable.style.name == "h2":
                text = flowable.getPlainText()
                anchor = "section_"+re.sub(r"\W", "_", text)
                self.canv.bookmarkPage(anchor)
                self.canv.addOutlineEntry(text, anchor, level=0)
                self.notify("TOCEntry", (0, text, self.page, anchor))

    def page(c, doc):
        c.saveState()
        c.setStrokeColor(colors.HexColor("#ced9df"))
        c.line(19*mm, 17*mm, width-19*mm, 17*mm)
        c.setFont("TC", 8)
        c.setFillColor(colors.HexColor("#506878"))
        c.drawString(19*mm, 11.5*mm, "2026-10-02  |  N310 RF 實驗手冊  |  v1.2 QPSK vs D2")
        c.drawRightString(width-19*mm, 11.5*mm, str(doc.page))
        if doc.page > 1:
            c.drawString(19*mm, height-12*mm, "61.44 MS/s  ·  5 m 走廊  ·  BS 感測 + UE 下行")
        c.restoreState()

    a.output.parent.mkdir(parents=True, exist_ok=True)
    doc = ManualDoc(str(a.output), pagesize=A4, rightMargin=19*mm, leftMargin=19*mm,
                    topMargin=22*mm, bottomMargin=24*mm,
                    title="N310 RF 感測效能比較實驗手冊 - 2026-10-02", author="OpenISAC experiment notes")
    lines = a.markdown.read_text(encoding="utf-8").splitlines()
    story = []
    i = 0
    inserted_toc = False
    page_sections = {"3", "6", "8", "9", "11", "13", "15", "17", "19", "21", "23", "24", "25", "26"}
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if line.startswith("# "):
            story.append(Paragraph(inline(line[2:]), styles["title"]))
            i += 1
            continue
        if line.startswith("## "):
            if not inserted_toc:
                story.append(PageBreak())
                story.append(Paragraph("操作索引", styles["title"]))
                toc = TableOfContents()
                toc.levelStyles = [ParagraphStyle("toc", fontName="TC", fontSize=10,
                                  leading=17, wordWrap="CJK", spaceBefore=1, textColor=colors.HexColor("#123b51"))]
                toc.tableStyle = TableStyle([("VALIGN", (0,0), (-1,-1), "TOP"),
                    ("LEFTPADDING", (0,0), (-1,-1), 0), ("RIGHTPADDING", (0,0), (-1,-1), 0),
                    ("TOPPADDING", (0,0), (-1,-1), 1), ("BOTTOMPADDING", (0,0), (-1,-1), 1)])
                story.append(toc)
                story.append(PageBreak())
                inserted_toc = True
            elif line.split(".", 1)[0].replace("## ", "") in page_sections:
                story.append(PageBreak())
            story.append(Paragraph(inline(line[3:]), styles["h2"]))
            i += 1
            continue
        if line.startswith("```"):
            block = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                block.append(html.escape(lines[i]).replace(" ", "&#160;") or "&#160;")
                i += 1
            content = Paragraph("<br/>".join(block), styles["code"])
            table = Table([[content]], colWidths=[usable])
            table.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,-1), colors.HexColor("#eef3f6")),
                ("BOX", (0,0), (-1,-1), .4, colors.HexColor("#d2dee5")),
                ("LEFTPADDING", (0,0), (-1,-1), 10), ("RIGHTPADDING", (0,0), (-1,-1), 10),
                ("TOPPADDING", (0,0), (-1,-1), 9), ("BOTTOMPADDING", (0,0), (-1,-1), 9)]))
            story += [table, Spacer(1, 9)]
            i += 1
            continue
        if line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [x.strip() for x in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r"[-:]+", x) for x in cells):
                    rows.append(cells)
                i += 1
            count = len(rows[0])
            ratios = {2:[.34,.66], 3:[.23,.34,.43], 4:[.14,.35,.18,.33], 5:[.48,.13,.13,.13,.13]}.get(count, [1/count]*count)
            if count == 4 and rows[0][0] == "區塊":
                ratios = [.12,.38,.12,.38]
            if count == 4 and rows[0][0] == "資料用途":
                ratios = [.19,.24,.24,.33]
            data = [[Paragraph(inline(cell), styles["head"] if j==0 else styles["cell"]) for cell in row]
                    for j, row in enumerate(rows)]
            table = Table(data, colWidths=[usable*x for x in ratios], repeatRows=1, hAlign="LEFT")
            table.setStyle(TableStyle([
                ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#16465b")),
                ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.HexColor("#f0f5f7"), colors.white]),
                ("VALIGN", (0,0), (-1,-1), "TOP"),
                ("LEFTPADDING", (0,0), (-1,-1), 7), ("RIGHTPADDING", (0,0), (-1,-1), 7),
                ("TOPPADDING", (0,0), (-1,-1), 6), ("BOTTOMPADDING", (0,0), (-1,-1), 6),
                ("LINEBELOW", (0,0), (-1,0), .5, colors.HexColor("#16465b")),
                ("LINEBELOW", (0,1), (-1,-1), .25, colors.HexColor("#dbe5ea")),
            ]))
            story += [table, Spacer(1, 10)]
            continue
        paragraph = [line]
        i += 1
        while i < len(lines) and lines[i].strip() and not lines[i].startswith(("#", "|", "```")):
            if re.match(r"\d+\. ", lines[i]):
                break
            paragraph.append(lines[i])
            i += 1
        story.append(Paragraph(inline(" ".join(paragraph)), styles["body"]))
    # Keep the short optional-motion section together; do not strand its last
    # paragraph on an otherwise empty page before the printable field sheet.
    start = next(j for j, f in enumerate(story) if isinstance(f, Paragraph)
                 and f.style.name == "h2" and f.getPlainText().startswith("22."))
    end = next(j for j in range(start+1, len(story)) if isinstance(story[j], PageBreak)
               or (isinstance(story[j], Paragraph) and story[j].style.name == "h2"))
    story[start:end] = [KeepTogether(story[start:end])]
    doc.multiBuild(story, onFirstPage=page, onLaterPages=page)
    print(a.output)


if __name__ == "__main__":
    main()
