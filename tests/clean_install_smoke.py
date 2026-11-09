"""Create an empty venv, install only runtime requirements and boot an isolated app."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT=Path(__file__).resolve().parents[1]


def main():
    began=time.monotonic()
    with TemporaryDirectory(prefix='ledgerflow-clean-install-') as directory:
        venv=Path(directory)/'venv'
        subprocess.run([sys.executable,'-m','venv',str(venv)],check=True)
        python=venv/('Scripts/python.exe' if sys.platform=='win32' else 'bin/python')
        subprocess.run([str(python),'-m','pip','--isolated','install','--index-url','https://pypi.org/simple',
                        '--retries','1','--timeout','20','--disable-pip-version-check','-q',
                        '-r',str(ROOT/'requirements.txt')],check=True)
        code="""
import asyncio,json,sys
from src.config.settings import get_config
from src.core.llm_client import LLMClient
import server
cfg=get_config();cfg.database.path=sys.argv[1]
client=server.create_app(cfg).test_client()
assert client.get('/').status_code==200
assert client.get('/api/init').status_code==200
assert client.get('/api/summary?user_id=U001&company_id=C001&month=9&year=2026').status_code==200
result=asyncio.run(LLMClient(cfg).chat([{'role':'user','content':'请只回复：连接正常'}],max_tokens=20))
assert result.get('content') and not result.get('error'), 'Real API connection failed'
print(json.dumps({'boot':True,'http':True,'realModel':True,'python':sys.version.split()[0]}))
"""
        result=subprocess.run([str(python),'-X','utf8','-c',code,str(Path(directory)/'clean.db')],
                              cwd=ROOT,check=True,capture_output=True,text=True,encoding='utf-8')
        report=json.loads(result.stdout.strip().splitlines()[-1])
        report['seconds']=round(time.monotonic()-began,2)
        (ROOT/'tests/artifacts/clean-install-report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps(report))


if __name__=='__main__':main()
