"""Verify hashes, clean-install and real-model acceptance from the submission ZIP."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile
import argparse

ROOT = Path(__file__).resolve().parents[1]
SUBMISSION = ROOT.parent / '提交材料'
SUPPORT = SUBMISSION / '辅助材料'
sys.path.insert(0, str(ROOT))
from src.config.settings import get_config

ASSETS = {
    '01_参赛说明.docx': '2930da6c16543a5f0bd549f8baa331c38375e3095e1ff887cd4923fd92b79171',
    '02_示例数据.xlsx': 'edb13b2a52d2f875033258836e8fc23c3e1353c46d101184048bac289e52ed0f',
    '03_业务规则.docx': '93b580f83b94fca4b795ec8e1336e22d799f5a91d581895f0562d29be1b84aa0',
}


def main(args):
    archive = Path(args.archive)
    cfg = get_config()
    report = {'date': datetime.now(timezone.utc).isoformat(), 'archive': archive.name,
              'testedCandidateSha256': hashlib.sha256(archive.read_bytes()).hexdigest(), 'passed': False}
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        names = z.namelist()
        assert len(names) == len(set(names))
        for name in names:
            parts = Path(name).parts
            assert not Path(name).is_absolute() and '..' not in parts
            assert name == 'MANIFEST.json' or name.startswith(('LedgerFlow/', '提交材料/'))
            assert not any(part in {'.env', '.git', '.venv', '__pycache__', 'node_modules', 'runtime'} for part in parts)
            assert not name.endswith(('.db', '.sqlite', '.log', '.pyc'))
            if cfg.model.api_key:
                assert cfg.model.api_key.encode() not in z.read(name), 'Credential detected'
        manifest = json.loads(z.read('MANIFEST.json'))
        # Bind the successful clean-install run to the production files, even
        # after the report itself and supporting docs are added to the ZIP.
        source_manifest = [dict(row, path=row['path'].removeprefix('LedgerFlow/'))
                           for row in manifest if row['path'].startswith('LedgerFlow/')]
        runtime = {row['path']: row['sha256'] for row in source_manifest if (
            row['path'].split('/')[0] in {'src', 'static', 'templates', 'assets', 'scripts', 'tools'}
            or row['path'] in {'server.py', '.env.example', 'requirements.txt',
                               'requirements-lock.txt', 'pytest.ini'}
            or row['path'].startswith('tests/') and row['path'].count('/') == 1)}
        report['testedRuntimeSha256'] = runtime
        assert set(names) == {'MANIFEST.json'} | {row['path'] for row in manifest}
        for row in manifest:
            data = z.read(row['path'])
            assert len(data) == row['bytes'] and hashlib.sha256(data).hexdigest() == row['sha256']
        for name, digest in ASSETS.items():
            assert hashlib.sha256(z.read('LedgerFlow/assets/' + name)).hexdigest() == digest
        for required in ['server.py', '作品使用说明.md', '自主创新说明.md', '.env.example',
                         'requirements-lock.txt', 'tools/start_web.bat',
                         'docs/SEMIFINAL_ARCHITECTURE.md',
                         'docs/SEMIFINAL_AUDIT.md', 'docs/STARTUP.md', 'docs/REQUIREMENTS.md',
                         'docs/EXPERIMENTS.md', 'docs/DATA_CONTRACT.md']:
            assert 'LedgerFlow/' + required in names, required
        video = z.read('提交材料/赛题二ai冲冲冲.mp4')
        proof = json.loads(z.read('提交材料/辅助材料/video-verification.json'))
        assert proof['sha256'] == hashlib.sha256(video).hexdigest()
        assert proof['passed'] and proof['seconds'] < 300
        clean_name = 'LedgerFlow/tests/artifacts/submission-clean-verification.json'
        if args.integrity_only:
            assert clean_name in names, 'Missing clean-install acceptance report'
            clean = json.loads(z.read(clean_name))
            assert clean['passed'] and clean['cleanInstall'] and clean['realModelTurns'] >= 10
            assert clean['complexModelTurns'] >= 8
            assert clean['extendedModelCases'] >= 11
            assert clean['testedRuntimeSha256'] == runtime, 'Production files changed since clean-install acceptance'
            report['matchesCleanInstallRuntime'] = True
        assert archive.stat().st_size < 500_000_000 and len(video) < 500_000_000
        report.update(files=len(names), manifestHashes=True, officialAssetsUnchanged=True,
                      credentialScan=True, demoSeconds=proof['seconds'], limits=True)
        if not args.integrity_only:
            assert cfg.model.api_key, '真实验收需要本机已配置的 API；不会写入提交包'
            with TemporaryDirectory(prefix='ledgerflow-submission-') as folder:
                z.extractall(folder)
                project = Path(folder) / 'LedgerFlow'
                venv = Path(folder) / 'venv'
                subprocess.run([sys.executable, '-m', 'venv', str(venv)], check=True)
                python = venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
                env = dict(os.environ, LLM_API_KEY=cfg.model.api_key,
                           LLM_API_BASE=cfg.model.api_base, LLM_MODEL=cfg.model.model_name,
                           LLM_ENABLE_THINKING=str(cfg.model.enable_thinking).lower() if cfg.model.enable_thinking is not None else '',
                           DB_PATH=str(Path(folder) / 'isolated.db'), PYTHONUTF8='1')
                # Disable inherited machine-wide indexes (some workstations add
                # unavailable NVIDIA feeds) without changing the user's settings.
                env = {k:v for k,v in env.items() if not k.upper().startswith('PIP_')}
                env['PIP_CONFIG_FILE'] = os.devnull

                def run(arguments):
                    result = subprocess.run([str(python), *arguments], cwd=project, env=env,
                                            capture_output=True, text=True, encoding='utf-8', errors='replace')
                    output = (result.stdout + result.stderr).replace(cfg.model.api_key, '[REDACTED]')
                    if result.returncode:
                        # Preserve failed real-model evidence before temporary extraction is removed.
                        reports = {'tests/complex_document_acceptance.py': 'complex-live.json',
                                   'tests/semifinal_live_acceptance.py': 'semifinal-live.json',
                                   'tests/extended_live_acceptance.py': 'extended-live.json'}
                        failed = project / 'tests/artifacts' / reports.get(arguments[0], 'no-report')
                        if failed.exists() and arguments[0] in reports:
                            destination = ROOT / 'tests/artifacts/submission-review'
                            destination.mkdir(parents=True, exist_ok=True)
                            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')
                            evidence = failed.read_text(encoding='utf-8').replace(cfg.model.api_key, '[REDACTED]')
                            (destination / f'failed-live-{stamp}.json').write_text(evidence, encoding='utf-8')
                        raise RuntimeError(output[-4000:])
                    return output

                print('CLEAN INSTALL runtime lock + pytest', flush=True)
                install = ['-m', 'pip', 'install', '--retries', '1', '--timeout', '20', '-q', '-r', 'requirements-lock.txt']
                install += ['--no-index', '--find-links', str(Path(args.wheelhouse).resolve())] if args.wheelhouse else ['--index-url', 'https://pypi.org/simple']
                run(install)
                regression = run(['-m', 'pytest', '-q'])
                print(regression.strip(), flush=True)
                report['regression'] = regression.strip()
                smoke = run(['-c', "import server; c=server.app.test_client(); assert c.get('/').status_code==200; assert c.get('/api/init').status_code==200; assert c.get('/api/summary?user_id=U001&company_id=C001&month=9&year=2026').status_code==200; print('BOOT HTTP OK')"])
                assert 'BOOT HTTP OK' in smoke
                report.update(cleanInstall=True, boot=True, http=True, runtimeDependencies='requirements-lock.txt',
                              dependencySource='local_wheels' if args.wheelhouse else 'pypi')
                run(['scripts/package_submission.py'])
                report['repackageFromExtractedSource'] = True
                print('REAL MODEL semifinal platform acceptance', flush=True)
                run(['tests/semifinal_live_acceptance.py'])
                live = json.loads((project / 'tests/artifacts/semifinal-live.json').read_text(encoding='utf-8'))
                assert live['passed'] and len(live['turns']) >= 10
                report.update(realModel=True, realModelTurns=len(live['turns']), isolatedDatabase=True,
                              python=run(['-c', 'import platform; print(platform.python_version())']).strip(),
                              model=cfg.model.model_name)
                (ROOT / 'tests/artifacts/semifinal-live.json').write_text(
                    json.dumps(live, ensure_ascii=False, indent=2), encoding='utf-8')
                (ROOT / 'tests/artifacts/regression-final.txt').write_text(regression, encoding='utf-8')
                print('REAL MODEL complex document acceptance', flush=True)
                run(['tests/complex_document_acceptance.py'])
                complex_report=json.loads((project/'tests/artifacts/complex-live.json').read_text(encoding='utf-8'))
                assert complex_report['passed'] and len(complex_report['turns'])>=8
                report['complexModelTurns']=len(complex_report['turns'])
                (ROOT/'tests/artifacts/complex-live.json').write_text(
                    json.dumps(complex_report,ensure_ascii=False,indent=2),encoding='utf-8')
                print('REAL MODEL extended bank/payroll Harness acceptance', flush=True)
                run(['tests/extended_live_acceptance.py'])
                extended=json.loads((project/'tests/artifacts/extended-live.json').read_text(encoding='utf-8'))
                assert extended['passed'] and len(extended['cases'])>=11
                assert all(case.get('assertionsPassed') for case in extended['cases'])
                assert all(extended['readOnlyVerified'].values())
                report['extendedModelCases']=len(extended['cases'])
                (ROOT/'tests/artifacts/extended-live.json').write_text(
                    json.dumps(extended,ensure_ascii=False,indent=2),encoding='utf-8')
                print('EXTRACTED REAL MODEL ACCEPTANCE PASSED', flush=True)
    report['passed'] = True
    SUPPORT.mkdir(parents=True, exist_ok=True)
    output = SUPPORT / 'final-integrity.json' if args.integrity_only else ROOT / 'tests/artifacts/submission-clean-verification.json'
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='testedRuntimeSha256'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', default=str(SUBMISSION / '赛题二ai冲冲冲.zip'))
    parser.add_argument('--integrity-only', action='store_true')
    parser.add_argument('--wheelhouse', help='Optional local wheels for a network-independent clean install')
    main(parser.parse_args())
