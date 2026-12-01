import tempfile
from pathlib import Path

from karen import talklog

# 테스트가 실제 대화 기록(data/talk.jsonl)에 섞이지 않게
_tmp = tempfile.TemporaryDirectory()
talklog.LOG = Path(_tmp.name) / "talk.jsonl"
talklog.STATE = Path(_tmp.name) / "talk_review.json"
