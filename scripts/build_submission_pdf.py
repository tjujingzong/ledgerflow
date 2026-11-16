"""Render the semifinal design note from the current Markdown source.

Optional authoring dependencies: reportlab, pypdf. Ordinary app startup needs neither.
"""
from html import escape
from pathlib import Path
import re
import sys
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak

ROOT = Path(__file__).resolve().parents[1]


def main():
    regular = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('C:/Windows/Fonts/simsun.ttc')
    bold = Path(sys.argv[2]) if len(sys.argv) > 2 else Path('C:/Windows/Fonts/simhei.ttf')
    pdfmetrics.registerFont(TTFont('CJK', str(regular), subfontIndex=0))
    pdfmetrics.registerFont(TTFont('CJK-Bold', str(bold)))
    pdfmetrics.registerFontFamily('CJK', normal='CJK', bold='CJK-Bold', italic='CJK', boldItalic='CJK-Bold')
    styles = {
        'body': ParagraphStyle('Body', fontName='CJK', fontSize=10.3, leading=16.2,
                              spaceAfter=8, wordWrap='CJK', textColor=colors.black),
        'title': ParagraphStyle('Title', fontName='CJK-Bold', fontSize=20, leading=27,
                               spaceAfter=12, textColor=colors.black, wordWrap='CJK'),
        'heading': ParagraphStyle('Heading', fontName='CJK-Bold', fontSize=12, leading=19,
                                 spaceBefore=10, spaceAfter=7, keepWithNext=True,
                                 textColor=colors.black, wordWrap='CJK'),
        'cell': ParagraphStyle('Cell', fontName='CJK', fontSize=9.2, leading=14.2,
                              wordWrap='CJK', textColor=colors.black),
        'header': ParagraphStyle('TableHeader', fontName='CJK-Bold', fontSize=9.2, leading=14.2,
                                wordWrap='CJK', textColor=colors.black),
    }
    output = ROOT / 'deliverables/semifinal-design-note.pdf'
    doc = SimpleDocTemplate(str(output), pagesize=A4, leftMargin=46, rightMargin=46,
                            topMargin=43, bottomMargin=42,
                            title='账脉 LedgerFlow 作品与设计说明', author='ai冲冲冲',
                            subject='赛题二 财税 Agent Harness 系统设计与实现')
    story = []
    text = (ROOT / 'docs/SEMIFINAL_ARCHITECTURE.md').read_text(encoding='utf-8')
    blocks = re.split(r'\n\s*\n', text.strip())
    for block in blocks:
        if block == '<!-- pagebreak -->':
            story.append(PageBreak())
        elif block.startswith('|'):
            rows = [[v.strip() for v in row.strip().strip('|').split('|')] for row in block.splitlines()]
            rows = [row for row in rows if not all(re.fullmatch(r'[-: ]+', value) for value in row)]
            cells = [[Paragraph(escape(v), styles['header' if i == 0 else 'cell']) for v in row] for i, row in enumerate(rows)]
            fractions = [0.25, 0.75] if len(rows[0]) == 2 else [0.17, 0.35, 0.48]
            table = Table(cells, colWidths=[doc.width * v for v in fractions], repeatRows=1, hAlign='LEFT')
            table.setStyle(TableStyle([
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#D9D9D9')),
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#E7EDF0')),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('LEFTPADDING', (0, 0), (-1, -1), 8), ('RIGHTPADDING', (0, 0), (-1, -1), 8),
                ('TOPPADDING', (0, 0), (-1, -1), 7), ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
            ]))
            story.extend([Spacer(1, 3), table, Spacer(1, 10)])
        else:
            style = 'title' if block.startswith('# ') else 'heading' if block.startswith('## ') else 'body'
            content = re.sub(r'^#{1,2} ', '', block).replace('\n', ' ')
            story.append(Paragraph(escape(content), styles[style]))

    def footer(canvas, _doc):
        canvas.setFillColor(colors.HexColor('#666666'))
        canvas.setFont('CJK', 8)
        if _doc.page > 1:
            canvas.drawString(46, A4[1] - 27, '账脉 LedgerFlow 作品与设计说明')
        canvas.drawString(46, 25, 'ai冲冲冲  |  赛题二  |  2026年11月9日')
        canvas.drawRightString(A4[0] - 46, 25, str(_doc.page))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    from pypdf import PdfReader
    count = len(PdfReader(output).pages)
    print(f'PDF pages={count}, bytes={output.stat().st_size}')
    assert 2 <= count <= 8, 'Design note should remain concise enough for review'


if __name__ == '__main__':
    main()
