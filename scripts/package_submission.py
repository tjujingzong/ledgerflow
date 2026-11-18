"""Build the reviewed submission package outside the source workspace."""
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SUBMISSION = ROOT.parent / '提交材料'
SUPPORT = SUBMISSION / '辅助材料'
sys.path.insert(0, str(ROOT))
from src.config.settings import get_config


def main():
    cfg = get_config()
    SUBMISSION.mkdir(exist_ok=True)
    SUPPORT.mkdir(exist_ok=True)
    archive = SUBMISSION / '赛题二ai冲冲冲.zip'
    entries = []

    def add(path, archive_path=None):
        path = Path(path)
        entries.append((path, archive_path or 'LedgerFlow/' + path.relative_to(ROOT).as_posix()))

    for name in [
        'server.py', 'README.md', '00_评审入口.md', '作品使用说明.md', '自主创新说明.md',
        '.gitignore', '.gitattributes', 'requirements.txt', 'requirements-lock.txt',
        'pytest.ini', '.env.example', 'data/README.md',
    ]:
        add(ROOT / name)
    for directory in ['src', 'static', 'templates', 'assets', 'scripts', 'docs', 'tools']:
        for path in (ROOT / directory).rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts and 'archive' not in path.parts:
                add(path)
    for path in sorted((ROOT / 'tests').glob('*.py')):
        add(path)
    for name in [
        'README.md', 'regression-final.txt', 'semifinal-live.json', 'semifinal-browser.json',
        'complex-live.json', 'gateway-qwen-verification.json',
        'extended-live.json',
        'semifinal-comparison-before.json', 'semifinal-comparison-after.json',
        'provider-failure-example.json', 'submission-clean-verification.json',
    ]:
        path = ROOT / 'tests/artifacts' / name
        if path.exists():
            add(path)
    add(SUBMISSION / '赛题二ai冲冲冲.mp4', '提交材料/赛题二ai冲冲冲.mp4')
    for name in ['LedgerFlow-demo.srt', 'narration.json', 'video-verification.json', 'DEMO.md']:
        add(SUPPORT / name, '提交材料/辅助材料/' + name)

    dedup = {}
    for source, archive_path in entries:
        dedup[archive_path] = source
    entries = sorted(dedup.items())
    manifest = []
    secret = cfg.model.api_key.encode() if cfg.model.api_key else None
    for archive_path, source in entries:
        assert source.is_file(), f'Missing deliverable: {source}'
        source_parts = set(source.relative_to(ROOT).parts) if source.is_relative_to(ROOT) else set()
        assert not source_parts.intersection({'.env', '.venv', 'node_modules', '__pycache__', 'runtime'})
        data = source.read_bytes()
        assert not secret or secret not in data, f'Credential detected in {archive_path}'
        manifest.append({'path': archive_path, 'bytes': len(data),
                         'sha256': hashlib.sha256(data).hexdigest()})

    live = json.loads((ROOT / 'tests/artifacts/semifinal-live.json').read_text(encoding='utf-8'))
    browser = json.loads((ROOT / 'tests/artifacts/semifinal-browser.json').read_text(encoding='utf-8'))
    comparison = json.loads((ROOT / 'tests/artifacts/semifinal-comparison-after.json').read_text(encoding='utf-8'))
    video = json.loads((SUPPORT / 'video-verification.json').read_text(encoding='utf-8'))
    demo = SUBMISSION / '赛题二ai冲冲冲.mp4'
    assert live['passed'] and len(live['turns']) >= 10
    complex_report=json.loads((ROOT/'tests/artifacts/complex-live.json').read_text(encoding='utf-8'))
    assert complex_report['passed'] and len(complex_report['turns']) >= 8
    assert all(turn.get('assertionsPassed') for turn in complex_report['turns'])
    extended = json.loads((ROOT/'tests/artifacts/extended-live.json').read_text(encoding='utf-8'))
    assert extended['passed'] and len(extended['cases']) >= 11
    assert all(case.get('assertionsPassed') for case in extended['cases'])
    assert browser['passed']
    assert comparison['completed'] and comparison['passedCriteria'] == comparison['totalCriteria']
    assert video['passed'] and video['seconds'] < 300
    assert video['sha256'] == hashlib.sha256(demo.read_bytes()).hexdigest()

    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for archive_path, source in entries:
            z.write(source, archive_path)
        z.writestr('MANIFEST.json', json.dumps(manifest, ensure_ascii=False, indent=2))
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        assert len(z.namelist()) == len(entries) + 1
    assert archive.stat().st_size < 500_000_000

    final_video = SUBMISSION / '赛题二ai冲冲冲.mp4'
    assert final_video.stat().st_size < 500_000_000
    assert hashlib.sha256(final_video.read_bytes()).hexdigest() == video['sha256']
    info = {
        'file': archive.name, 'files': len(entries) + 1, 'bytes': archive.stat().st_size,
        'sha256': hashlib.sha256(archive.read_bytes()).hexdigest(), 'credentialScan': 'passed',
        'liveTurns': len(live['turns']), 'comparison': f"{comparison['passedCriteria']}/{comparison['totalCriteria']}",
        'complexModelTurns': len(complex_report['turns']), 'extendedModelCases': len(extended['cases']),
        'demoSeconds': video['seconds'], 'team': 'ai冲冲冲', 'participation': '个人参赛',
        'challenge': '赛题二',
        'video': {'file': final_video.name, 'bytes': final_video.stat().st_size,
                  'sha256': video['sha256']},
    }
    (SUPPORT / 'submission-manifest.json').write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding='utf-8')
    (SUBMISSION / '提交说明.txt').write_text(
        '个人参赛 | ai冲冲冲 | 赛题二\n\n'
        '上传：赛题二ai冲冲冲.mp4、赛题二ai冲冲冲.zip\n\n'
        '两个文件均低于500MB，视频含中文解说和字幕。\n'
        'ZIP中 LedgerFlow/ 为源码项目，提交材料/ 为同一视频、字幕和解说说明；两者分开存放。\n'
        '源码含依赖版本、启动指南、复赛设计与创新说明、原始材料及验收证据。\n'
        '辅助材料/ 保存字幕、解说稿、视频校验与最终文件清单；无需单独上传。\n'
        '启动需由评审填写自己的API；真实密钥和日常数据库不随包提交。\n\n'
        + json.dumps(info, ensure_ascii=False, indent=2) + '\n', encoding='utf-8-sig')
    print(json.dumps(info, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
