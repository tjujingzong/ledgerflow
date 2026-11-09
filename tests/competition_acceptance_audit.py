"""Unified acceptance entry; --live adds real-model isolated business verification."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true')
    args=parser.parse_args()
    subprocess.run([sys.executable,'-m','pytest','-q'],cwd=ROOT,check=True)
    if args.live:
        subprocess.run([sys.executable,'-X','utf8',str(ROOT/'tests/competition2_live_acceptance.py')],cwd=ROOT,check=True)

if __name__=='__main__':main()
