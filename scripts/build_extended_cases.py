"""Build reviewer-facing payroll, bank and expense fixtures.

The files intentionally use different Chinese headers so the schema contract
and conservative alias resolver can be exercised without changing application
code.  Running this script is optional; generated files are committed as
review fixtures under assets/extended_cases/.
"""
from pathlib import Path
import csv
import json
import os
import subprocess
import tempfile
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'assets' / 'extended_cases'
WORKBOOKS = []


def workbook(path, sheets):
    WORKBOOKS.append({'path': str(path), 'sheets': sheets})


def export_workbooks():
    """Optional fixture authoring uses Artifact Tool, not an application dependency."""
    runtime = Path(os.environ.get('LEDGERFLOW_ARTIFACT_RUNTIME',
        str(Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node')))
    node = runtime / ('bin/node.exe' if os.name == 'nt' else 'bin/node')
    if not node.is_file():
        raise SystemExit('Set LEDGERFLOW_ARTIFACT_RUNTIME to the bundled Node runtime; fixture regeneration is optional.')
    with tempfile.TemporaryDirectory(prefix='ledgerflow-fixture-build-') as temp:
        plan = Path(temp) / 'workbooks.json'
        plan.write_text(json.dumps(WORKBOOKS, ensure_ascii=False), encoding='utf-8')
        subprocess.run([str(node), str(ROOT / 'scripts/build_extended_workbooks.mjs'), str(plan),
                        str(runtime / 'node_modules')], check=True)


def bank_pdf():
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.lib.pagesizes import A4
    pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
    output = OUT / '12_银行流水口径说明.pdf'
    c = canvas.Canvas(str(output), pagesize=A4)
    c.setTitle('银行流水扩展样本口径说明')
    c.setFont('STSong-Light', 22)
    c.drawString(48, 782, '银行流水口径说明')
    c.setFont('STSong-Light', 10)
    c.setFillColorRGB(.35, .35, .35)
    c.drawString(48, 758, 'LedgerFlow 扩展样本 / 合成资料 / 2026 年 11 月')
    c.setFillColorRGB(0, 0, 0)
    sections = [
        ('使用范围', ['本说明仅适用于 09 号银行流水扩展样本，不代表所有银行导出约定。',
                    '银行、薪酬和费用资料均为虚构，用于验证字段发现、计算与证据回溯。']),
        ('方向和金额', ['本样本采用企业账户视角：借表示支出，贷表示收入。发生额以元计。',
                      '发生额为正数时，仍须读取借贷标志，不能据正负判断收支方向。',
                      '零金额记录保留；合计行只作校验，不与明细重复求和。']),
        ('日期和编号', ['记账日期是本样本统计月份的依据，格式为 YYYY-MM-DD。',
                      '流水号是业务记录编号；更换银行数据时须先核对其唯一性和空值。',
                      '多币种、多账户或不同借贷约定不得直接混合汇总，需补充口径。']),
        ('验收方式', ['先检查字段与质量，再限定日期和方向，调用确定性工具计算。',
                          '结论需引用文件版本、原文行号；说明方向依据时引用本页。',
                          '本文件是资料证据，不授予修改账套、发起付款或变更规则的权限。']),
    ]
    y = 712
    for heading, lines in sections:
        c.setFont('STSong-Light', 14)
        c.drawString(48, y, heading)
        y -= 27
        c.setFont('STSong-Light', 11)
        for line in lines:
            c.drawString(48, y, line)
            y -= 23
        y -= 23
    c.setFont('STSong-Light', 9)
    c.setFillColorRGB(.4, .4, .4)
    c.drawString(48, 40, '合成资料，不是税法或银行操作指令')
    c.drawRightString(547, 40, '1 / 1')
    c.save()


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    payroll = [
        ['A-001', '林然', '产品中心', 12500, 11100, 620, 480, 300, '2026-09', '2026-09-25'],
        ['A-002', '周宁', '产品中心', 9800, 8650, 420, 430, 300, '2026-09', '2026-09-25'],
        ['A-003', '陈果', '市场中心', 8600, 7600, 300, 400, 300, '2026-09', '2026-09-25'],
        ['A-004', '王璇', '市场中心', 7200, 6500, 150, 300, 250, '2026-09', '2026-09-25'],
        ['A-005', '赵安', '交付中心', 10800, 9600, 420, 480, 300, '2026-09', '2026-09-25'],
        ['A-006', '钱多', '交付中心', 0, 0, 0, 0, 0, '2026-09', '2026-09-25'],
        ['A-007', '孙琪', '交付中心', 5400, 4800, 100, 250, 250, '2026-08', '2026-08-25'],
        ['A-008', '李浩', '产品中心', 6000, -100, 0, 0, 0, '2026-10', '2026-10-25'],
    ]
    payroll_total = sum(row[4] for row in payroll)
    workbook(OUT / '08_跨月薪资字段变体.xlsx', [
        ('工资发放', '2026年8—10月工资台账（字段名采用常见变体）',
         ['工号', '姓名', '所属组织', '应发工资', '到手工资', '个人所得税', '社保扣款', '住房公积金', '工资月份', '发薪日期'],
         payroll + [['合计', None, None, None, payroll_total, None, None, None, None, None]]),
        ('代发回单', '银行代发回单（同义关联键与不同金额列）',
         ['人员编码', '姓名', '部门名称', '代发金额', '发放日期', '批次号'],
         [['A-001', '林然', '产品中心', 11100, '2026-09-25', 'P0925'],
          ['A-002', '周宁', '产品中心', 8650, '2026-09-25', 'P0925'],
          ['A-003', '陈果', '市场中心', 7599.99, '2026-09-25', 'P0925'],
          ['A-004', '王璇', '市场中心', 6500, '2026-09-25', 'P0925'],
          ['A-005', '赵安', '交付中心', 9600, '2026-09-25', 'P0925'],
          ['A-009', '额外人员', '交付中心', 2200, '2026-09-25', 'P0925'],
          ['合计', None, None, 45649.99, None, None,]]),
    ])

    with (OUT / '09_银行流水字段变体.csv').open('w', newline='', encoding='utf-8-sig') as handle:
        writer = csv.writer(handle)
        writer.writerow(['企业银行流水导出（金额为正数，借贷标志决定方向）'])
        writer.writerow(['记账日期', '流水号', '借贷标志', '发生额', '付款方', '摘要'])
        writer.writerows([
            ['2026-09-02', 'BK-9001', '借', 2380.50, '云服务商', '云资源月费'],
            ['2026-09-06', 'BK-9002', '贷', 18000, '客户甲', '项目回款'],
            ['2026-09-10', 'BK-9003', '借', 0, '园区物业', '零金额冲销'],
            ['2026-09-18', 'BK-9004', '借', 560.00, '快递公司', '样品寄送'],
            ['2026-10-01', 'BK-9005', '借', 9100.75, '供应商乙', '跨月采购'],
            ['2026-09-30', 'BK-9006', '贷', 1200, '客户乙', '服务收入'],
            ['合计', None, None, 31241.25, None, None],
        ])

    expenses = [
        ['E-001', '林然', '产品中心', '差旅', 1680.00, '已审批', '已付款', '2026-09-03'],
        ['E-002', '周宁', '产品中心', '办公', 0, '已审批', '未付款', '2026-09-05'],
        ['E-003', '陈果', '市场中心', '招待', 2450.50, '待审批', '未付款', '2026-09-08'],
        ['E-004', '王璇', '市场中心', '差旅', -120.00, '已审批', '已付款', '2026-09-09'],
        ['E-005', '赵安', '交付中心', '耗材', 930.20, '已审批', '已付款', '2026-09-12'],
        ['E-006', '钱多', '交付中心', '培训', 3100.00, '已审批', '未付款', '2026-09-16'],
        ['E-007', '孙琪', '交付中心', '差旅', 460.75, '已审批', '未付款', '2026-10-02'],
    ]
    workbook(OUT / '10_费用报销字段变体.xlsx', [
        ('费用报销', '费用报销台账（含零值、负数冲回、跨月与多状态）',
         ['费用单号', '申请人', '所属部门', '费用类别', '含税金额', '审批状态', '付款状态', '报销日期'],
         expenses + [['合计', None, None, None, sum(row[4] for row in expenses), None, None, None]]),
    ])

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(.8)
    section.left_margin = section.right_margin = Inches(.85)
    for name in ['Normal', 'Title', 'Heading 1']:
        style = doc.styles[name]
        style.font.name = 'Microsoft YaHei'
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.element.rPr.rFonts.set(qn('w:eastAsia'), 'Microsoft YaHei')
    for style in doc.styles:
        for border in list(style.element.iter(qn('w:pBdr'))):
            border.getparent().remove(border)
    doc.styles['Normal'].font.size = Pt(10.5)
    doc.styles['Normal'].paragraph_format.space_after = Pt(10)
    doc.styles['Normal'].paragraph_format.line_spacing = 1.25
    doc.styles['Title'].font.size = Pt(23)
    doc.add_paragraph('薪资与费用资料字段约定', style='Title')
    doc.add_paragraph('LedgerFlow 扩展样本  合成资料  2026 年 11 月')
    doc.add_paragraph('本说明用于演示资料发现和核对流程。表头可以使用同义词，但金额口径必须由使用者明确。')
    doc.add_paragraph('工资：应发工资是扣除前口径；到手工资/实发工资/代发金额是员工实际收到口径；个税、社保扣款和住房公积金分别列示。')
    doc.add_paragraph('关联：工号、员工编号、人员编码可以作为员工关联键；同一批次内必须唯一，空值或重复键应停止逐笔核对。')
    table = doc.add_table(rows=1, cols=3)
    table.autofit = False
    for column, width in zip(table.columns, [1.35, 2.6, 2.85]):
        column.width = Inches(width)
    for cell, text in zip(table.rows[0].cells, ['业务字段', '可接受常见表头', '含义']):
        cell.text = text
    for row in [
        ('net_pay', '实发工资 / 到手工资 / 代发金额', '实际发放金额，不等同于应发。'),
        ('expense_amount', '含税金额 / 报销金额 / 费用金额', '费用金额，是否含税以原文和规则为准。'),
        ('status', '审批状态 / 付款状态', '必须说明筛选的是审批还是付款。'),
    ]:
        cells = table.add_row().cells
        for cell, text in zip(cells, row):
            cell.text = text
    for index, row in enumerate(table.rows):
        for cell, width in zip(row.cells, [1.35, 2.6, 2.85]):
            cell.width = Inches(width)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            tc_pr = cell._tc.get_or_add_tcPr()
            borders = OxmlElement('w:tcBorders')
            for edge in ['top', 'left', 'bottom', 'right']:
                border = OxmlElement('w:' + edge)
                for key, value in [('val', 'single'), ('sz', '4'), ('color', 'D9D9D9')]:
                    border.set(qn('w:' + key), value)
                borders.append(border)
            tc_pr.append(borders)
            margins = OxmlElement('w:tcMar')
            for edge in ['top', 'left', 'bottom', 'right']:
                item = OxmlElement('w:' + edge)
                item.set(qn('w:w'), '100')
                item.set(qn('w:type'), 'dxa')
                margins.append(item)
            tc_pr.append(margins)
            if index == 0:
                shade = OxmlElement('w:shd')
                shade.set(qn('w:fill'), 'EAF0F4')
                tc_pr.append(shade)
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_after = Pt(3)
                for run in paragraph.runs:
                    run.bold = index == 0
    doc.add_paragraph('金额勾稽', style='Heading 1')
    doc.add_paragraph('样本核验关系为：到手工资 = 应发工资 − 个人所得税 − 社保扣款 − 住房公积金。该关系用于检查所列字段加减是否一致，不计算法定应纳税额。')
    doc.add_paragraph('同一批次逐笔核对要求编号非空且唯一。多批次数据应补充期间或批次复合键。不得因姓名相同就合并人员，也不得自动改写不一致的金额。')
    doc.save(OUT / '11_薪资费用字段约定.docx')
    bank_pdf()
    for name, rows in [
        ('13_多日期口径待确认.csv', [['员工编号', '交易日期', '记账日期', '实发工资', '代发金额'], ['0001', '2026-09-30', '2026-10-01', '1000.00', '999.00']]),
        ('14_关联键质量异常.csv', [['员工编号', '代发金额', '批次号'], ['0001', '1000.00', 'P09'], ['0001', '200.00', 'P09'], ['', '30.00', 'P09']]),
    ]:
        with (OUT / name).open('w', newline='', encoding='utf-8-sig') as handle:
            csv.writer(handle).writerows(rows)

    (OUT / 'README.md').write_text(
        '# 扩展资料样本\n\n'
        '这些资料用于验证 Harness 面对新文件、新表头和新业务口径时的通用流程。\n\n'
        '- `08_跨月薪资字段变体.xlsx`：工资台账与银行代发回单，多工作表、跨月、零值、负数冲回、合计行、同义员工键。\n'
        '- `09_银行流水字段变体.csv`：标题行、UTF-8 BOM、借贷方向、收入/支出、零值、跨月和合计行。\n'
        '- `10_费用报销字段变体.xlsx`：费用类型、审批/付款状态、含税金额、零值、负数冲回和跨月。\n'
        '- `11_薪资费用字段约定.docx`：字段含义与关联键规则。\n\n'
        '- `12_银行流水口径说明.pdf`：本样本的借贷方向、日期和证据约定。\n'
        '- `13_多日期口径待确认.csv`：两个日期、两个实发候选，要求先消歧。\n'
        '- `14_关联键质量异常.csv`：重复及空员工编号，逐笔核对必须阻断。\n\n'
        '建议先调用 inspect_document_schema，再调用 analyze_document、compare_documents 或 validate_document_rows；多个金额列时必须明确应发/实发/含税口径。\n\n'
        '上述均为合成资料，不覆盖官方三份原始材料。支持格式及字段含义详见 ../../docs/DATA_CONTRACT.md。\n'
        '重新生成需 bundled Python 的 python-docx/reportlab 及 bundled Node 的 @oai/artifact-tool；应用运行不依赖这些可选制样组件。\n',
        encoding='utf-8')

    expected = {
        'payrollSeptemberNetPay': '43450.00',
        'approvedExpenseSeptember': '5590.20',
        'bankSeptemberDebit': '2940.50',
        'payrollAllMonthsReconciliation': {'equal': 4, 'different': 1, 'only_left': 3, 'only_right': 1},
        'payrollNetInvariant': {'equal': 7, 'different': 1, 'invalid': 0, 'issueRow': 10, 'delta': '-6100.00'},
        'notes': '金额均为演示资料口径；程序默认排除合计行。',
    }
    (OUT / 'expected.json').write_text(json.dumps(expected, ensure_ascii=False, indent=2), encoding='utf-8')
    export_workbooks()
    print(f'generated {len(list(OUT.iterdir()))} files in {OUT}')


if __name__ == '__main__':
    build()
