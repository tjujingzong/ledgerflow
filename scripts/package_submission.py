"""Build a reviewed allowlist archive; credentials and runtime ledgers never enter."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.config.settings import get_config


def main():
    cfg=get_config()
    out=ROOT/'deliverables';out.mkdir(exist_ok=True)
    final=out/'final';final.mkdir(exist_ok=True)
    archive=final/'赛题二ai冲冲冲.zip'
    files=[]
    for name in ['server.py','README.md','00_评审入口.md','作品使用说明.md','自主创新说明.md',
                 '.gitignore','.gitattributes','requirements.txt','requirements-lock.txt',
                 'requirements-dev.txt','requirements-ui.txt','requirements-video.txt','pytest.ini','.env.example',
                 'start_web.bat','run.bat','run.sh','data/README.md']:
        files.append(ROOT/name)
    for directory in ['src','static','templates','assets','scripts','docs']:
        files.extend(p for p in (ROOT/directory).rglob('*') if p.is_file()
                     and '__pycache__' not in p.parts
                     and 'archive' not in p.parts)
    files.extend(p for p in (ROOT/'tests').glob('*.py'))
    selected=['semifinal-live.json','semifinal-browser.json','semifinal-comparison-before.json',
              'semifinal-comparison-after.json','clean-install-report.json',
              'regression-final.txt','browser-chat-report.json','unslop-ui-report.json',
              'final-task-preview-desktop.png','final-task-preview-mobile.png','final-saved-ledger.png',
              'final-model-input.png','final-memory-edit.png','context-benchmark.json',
              'provider-failure-example.json','README.md','semifinal-comparison-before.json',
              'semifinal-comparison-after.json','semifinal-live.json','semifinal-browser.json']
    files.extend(ROOT/'tests/artifacts'/name for name in selected)
    clean=ROOT/'tests/artifacts/submission-clean-verification.json'
    if clean.exists():
        assert json.loads(clean.read_text(encoding='utf-8'))['passed']
        files.append(clean)
    files.extend(out/name for name in ['LedgerFlow-demo.mp4','LedgerFlow-demo.srt',
                                      'narration.json','video-verification.json','DEMO.md'])
    # Experiments are not the production execution path or submission claims.
    excluded={'src/memory/advanced_memory.py','src/orchestration/state_machine.py'}
    files=sorted(set(p for p in files if p.relative_to(ROOT).as_posix() not in excluded))
    manifest=[]
    secret=cfg.model.api_key.encode() if cfg.model.api_key else None
    for path in files:
        assert path.is_file(),f'Missing deliverable: {path.name}'
        relative=path.relative_to(ROOT).as_posix()
        assert not any(part in {'.env','.venv','node_modules','__pycache__','runtime'} for part in path.relative_to(ROOT).parts)
        data=path.read_bytes()
        assert not secret or secret not in data,f'Credential detected in {relative}'
        manifest.append({'path':relative,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()})
    report=json.loads((ROOT/'tests/artifacts/semifinal-live.json').read_text(encoding='utf-8'))
    browser=json.loads((ROOT/'tests/artifacts/semifinal-browser.json').read_text(encoding='utf-8'))
    video=json.loads((out/'video-verification.json').read_text(encoding='utf-8'))
    assert report['passed'] and len(report['turns']) >= 10 and browser['passed'] and video['passed'] and video['seconds']<300
    assert video['sha256']==hashlib.sha256((out/'LedgerFlow-demo.mp4').read_bytes()).hexdigest()
    benchmark=json.loads((ROOT/'tests/artifacts/context-benchmark.json').read_text(encoding='utf-8'))
    assert benchmark['passed']
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for path in files:z.write(path,'LedgerFlow/'+path.relative_to(ROOT).as_posix())
        z.writestr('LedgerFlow/MANIFEST.json',json.dumps(manifest,ensure_ascii=False,indent=2))
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        assert len(z.namelist())==len(files)+1
    assert archive.stat().st_size<500_000_000
    final_video=final/'赛题二ai冲冲冲.mp4'
    shutil.copy2(out/'LedgerFlow-demo.mp4',final_video)
    assert final_video.stat().st_size<500_000_000
    assert hashlib.sha256(final_video.read_bytes()).hexdigest()==video['sha256']
    info={'file':archive.name,'files':len(files)+1,'bytes':archive.stat().st_size,
          'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'credentialScan':'passed',
          'liveTurns':len(report['turns']),'demoSeconds':video['seconds'],
          'team':'ai冲冲冲','participation':'个人参赛','challenge':'赛题二',
          'video':{'file':final_video.name,'bytes':final_video.stat().st_size,'sha256':video['sha256']}}
    (out/'submission-manifest.json').write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding='utf-8')
    (final/'提交说明.txt').write_text(
        '个人参赛 | ai冲冲冲 | 赛题二\n\n'
        '初赛提交入口1：上传 赛题二ai冲冲冲.mp4\n'
        '初赛提交入口2：上传 赛题二ai冲冲冲.zip\n\n'
        '两个文件均低于500MB，视频约4分14秒，含中文解说和字幕。\n'
        'ZIP含源码、环境、启动指南、复赛设计与创新说明、原始材料、验收证据及同一视频。\n'
        'ZIP解压后先读 LedgerFlow/作品使用说明.md 和 LedgerFlow/自主创新说明.md。\n'
        '启动需由评审填写自己的API；真实密钥和日常数据库不随包提交。\n\n'
        +json.dumps(info,ensure_ascii=False,indent=2)+'\n',encoding='utf-8-sig')
    print(json.dumps(info,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
