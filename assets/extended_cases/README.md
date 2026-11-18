# 扩展资料样本

这些资料用于验证 Harness 面对新文件、新表头和新业务口径时的通用流程。

- `08_跨月薪资字段变体.xlsx`：工资台账与银行代发回单，多工作表、跨月、零值、负数冲回、合计行、同义员工键。
- `09_银行流水字段变体.csv`：标题行、UTF-8 BOM、借贷方向、收入/支出、零值、跨月和合计行。
- `10_费用报销字段变体.xlsx`：费用类型、审批/付款状态、含税金额、零值、负数冲回和跨月。
- `11_薪资费用字段约定.docx`：字段含义与关联键规则。

- `12_银行流水口径说明.pdf`：本样本的借贷方向、日期和证据约定。
- `13_多日期口径待确认.csv`：两个日期、两个实发候选，要求先消歧。
- `14_关联键质量异常.csv`：重复及空员工编号，逐笔核对必须阻断。

建议先调用 inspect_document_schema，再调用 analyze_document、compare_documents 或 validate_document_rows；多个金额列时必须明确应发/实发/含税口径。

上述均为合成资料，不覆盖官方三份原始材料。支持格式及字段含义详见 ../../docs/DATA_CONTRACT.md。
重新生成需 bundled Python 的 python-docx/reportlab 及 bundled Node 的 @oai/artifact-tool；应用运行不依赖这些可选制样组件。
