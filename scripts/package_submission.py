"""Build a reviewed allowlist archive; credentials and runtime ledgers never enter."""
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.config.settings import get_config


def main():
    cfg=get_config()
    out=ROOT/'deliverables';out.mkdir(exist_ok=True)
    archive=out/'LedgerFlow-competition2.zip'
    files=[]
    for name in ['server.py','main.py','app.py','demo_agent.py','README.md','requirements.txt',
                 'requirements-dev.txt','requirements-ui.txt','requirements-video.txt','pytest.ini','.env.example',
                 'start_web.bat','run.bat','run.sh','data/README.md']:
        files.append(ROOT/name)
    for directory in ['src','static','templates','assets','scripts','docs']:
        files.extend(p for p in (ROOT/directory).rglob('*') if p.is_file() and '__pycache__' not in p.parts)
    files.extend(p for p in (ROOT/'tests').glob('*.py'))
    selected=['competition2-live-final.json','competition2-browser-final.json','clean-install-report.json',
              'regression-final.txt','browser-chat-report.json','unslop-ui-report.json',
              'final-task-preview-desktop.png','final-task-preview-mobile.png','final-saved-ledger.png',
              'final-model-input.png','final-memory-edit.png']
    files.extend(ROOT/'tests/artifacts'/name for name in selected)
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
    report=json.loads((ROOT/'tests/artifacts/competition2-live-final.json').read_text(encoding='utf-8'))
    browser=json.loads((ROOT/'tests/artifacts/competition2-browser-final.json').read_text(encoding='utf-8'))
    video=json.loads((out/'video-verification.json').read_text(encoding='utf-8'))
    assert report['passed'] and browser['passed'] and video['passed'] and video['seconds']<300
    assert video['sha256']==hashlib.sha256((out/'LedgerFlow-demo.mp4').read_bytes()).hexdigest()
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for path in files:z.write(path,'LedgerFlow/'+path.relative_to(ROOT).as_posix())
        z.writestr('LedgerFlow/MANIFEST.json',json.dumps(manifest,ensure_ascii=False,indent=2))
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        assert len(z.namelist())==len(files)+1
    info={'file':archive.name,'files':len(files)+1,'bytes':archive.stat().st_size,
          'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'credentialScan':'passed',
          'liveTurns':len(report['turns']),'demoSeconds':video['seconds']}
    (out/'submission-manifest.json').write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(info,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
