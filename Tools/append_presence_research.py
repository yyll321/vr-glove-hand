"""Append to the one existing journal. Never replace or create the journal."""
import argparse
import hashlib
from pathlib import Path

parser=argparse.ArgumentParser()
parser.add_argument('--entry-file',required=True,help='UTF-8 entry to append (for example an exported website record)')
args=parser.parse_args()
root=Path(__file__).resolve().parents[1]
journal=root/'UNDERWATER_RESEARCH.md'
if not journal.is_file():
    raise SystemExit('Canonical journal missing; refusing to create a replacement.')
entry=Path(args.entry_file).read_text(encoding='utf-8-sig').strip()
required=['改进方向','修改内容','新增创新点','待验证','已经验证','可以完成','难点','任务指标','评价指标','技术路线']
missing=[x for x in required if x not in entry]
if missing:
    raise SystemExit('Missing required fields: '+', '.join(missing))
before=journal.read_bytes()
with journal.open('ab') as stream:
    stream.write(('\n\n---\n\n'+entry+'\n').encode('utf-8'))
after=journal.read_bytes()
if not after.startswith(before):
    raise RuntimeError('Append-only invariant failed')
print('APPENDED',len(after)-len(before),'bytes. Existing prefix preserved. SHA256:',hashlib.sha256(before).hexdigest())
