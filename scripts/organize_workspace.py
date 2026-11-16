"""Archive named legacy material without touching credentials or daily ledgers."""
import hashlib
import json
from pathlib import Path
import shutil

ROOT=Path(__file__).resolve().parents[1]
WORKSPACE=ROOT.parent


def main():
    actions=[]
    def move(source,target):
        source=source.resolve();target=target.resolve()
        if not source.exists():return
        assert source.is_relative_to(WORKSPACE) and target.is_relative_to(WORKSPACE)
        if target.exists():raise RuntimeError(f'归档目标已存在，未覆盖：{target}')
        digest=hashlib.sha256(source.read_bytes()).hexdigest() if source.is_file() else None
        target.parent.mkdir(parents=True,exist_ok=True);shutil.move(str(source),str(target))
        actions.append({'from':str(source.relative_to(WORKSPACE)),'to':str(target.relative_to(WORKSPACE)),'sha256':digest})
    archive=WORKSPACE/'archive'
    for name in ['179274132886321qdxcqcza1.zip','1792741450488tt9ez04tvm.zip','1793068791527dw2lv4nwxw.zip',
        '赛题二：财税Harness初赛材料包-v1.1.0 2(1).zip','赛题二：财税Agent Harness系统设计与实现复赛要求.zip']:
        move(WORKSPACE/name,archive/'original-packages'/name)
    for name in ['c1_xlsx.txt','c2_xlsx.txt','c3_dump.txt','c3_flow.txt','c3_validator.txt','docx_dump.txt','xlsx_dump.txt','复赛要求.txt','复赛要求.pdf']:
        move(WORKSPACE/name,archive/'old-extractions'/name)
    for name in ['extracted','赛题二：财税Harness初赛材料包-v1.1.0']:
        move(WORKSPACE/name,archive/'references'/name)
    for source in ROOT.glob('artifacts-ledgerflow-*.png'):
        move(source,ROOT/'tests/artifacts/initial-ui'/source.name)
    for name in ['main.py','app.py','demo_agent.py']:
        move(ROOT/name,ROOT/'docs/archive/initial-entrypoints'/name)
    for source in [ROOT/'src/memory/advanced_memory.py',ROOT/'src/orchestration/state_machine.py']:
        move(source,ROOT/'docs/archive/experiments'/source.name)
    for name in ['00_评审入口.md']:
        move(ROOT/name,ROOT/'docs/archive/initial-submission'/name)
    for name in ['competition2-final-audit.md','SUBMISSION_DESIGN.md','作品说明与设计说明.pdf','WINNING_STRATEGY.md']:
        move(ROOT/'docs'/name,ROOT/'docs/archive/initial-submission'/name)
    for name in ['LedgerFlow-demo.webm','LedgerFlow-competition2.zip','final-integrity.json','package-verification.json','submission-manifest.json']:
        move(ROOT/'deliverables'/name,ROOT/'deliverables/archive/initial'/name)
    archive.mkdir(exist_ok=True)
    (archive/'ORGANIZATION.json').write_text(json.dumps(actions,ensure_ascii=False,indent=2),encoding='utf-8')
    (WORKSPACE/'README.md').write_text('''# 云账房赛题二工作区

- `winning-project/`：当前账脉 LedgerFlow 项目。先读其中的 `作品使用说明.md`。
- `赛题二：财税Agent Harness系统设计与实现复赛要求/`：主办方复赛原始要求，保留原路径。
- `archive/`：原始数据包、初赛参考文件和早期提取文本。原始资料均保留，移动记录及文件校验值见 `archive/ORGANIZATION.json`。

当前项目的日常账套和模型密钥仍在项目本机目录，未移动。测试使用独立账套。
''',encoding='utf-8')
    print(f'Organized {len(actions)} named paths; original packages retained.')


if __name__=='__main__':main()
