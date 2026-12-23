"""저장된 녹음을 들으면서 받아쓴 글을 고치는 화면 (위스퍼 학습·채점용 정답 만들기).

  python finetune/clip_editor.py     # 브라우저가 열림. 끝나면 창에서 Ctrl+C

명령 녹음(data/cmd_clips)과 호출 녹음(data/wake_clips)을 보여 줌. 원본은 안 고치고,
고친 글은 data/voice_train/labels.json 에, 소리는 같은 폴더에 복사해 둠 (원본은 오래되면 자동으로 지워져서).
이 컴퓨터 안에서만 열림 (127.0.0.1).
"""
from __future__ import annotations

import io
import json
import re
import shutil
import sys
import time
import wave
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

import numpy as np

DATA = Path(__file__).resolve().parent.parent / "data"
OUT = DATA / "voice_train"
LABELS = OUT / "labels.json"
PORT = 8765
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
LOCK = Lock()


def load_labels() -> dict:
    return json.loads(LABELS.read_text(encoding="utf-8")) if LABELS.exists() else {}


def wake_texts() -> dict[str, str]:
    """wake.log 에서 '1128_203702' → 그때 받아쓴 글."""
    out = {}
    for p in (DATA / "wake.old.log", DATA / "wake.log"):
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d) .*?→ (['\"])(.*?)\6", line)
            if m:
                g = m.groups()
                out[f"{g[0]}{g[1]}_{g[2]}{g[3]}{g[4]}"] = g[6].split(" (의심")[0]
    return out


def sources() -> dict[str, Path]:
    """이름 → wav. 원본이 지워졌으면 복사해 둔 것."""
    found = {f"{d}/{p.stem}": p for d in ("cmd_clips", "wake_clips") for p in sorted((DATA / d).glob("*.wav"))}
    for key in load_labels():
        copy = OUT / (key.replace("/", "_") + ".wav")
        if key not in found and copy.exists():
            found[key] = copy
    return found


def listing() -> list[dict]:
    labels, wakes, rows = load_labels(), wake_texts(), []
    for key, path in sources().items():
        kind, stem = key.split("/")
        old = labels.get(key, {})
        heard = old.get("heard")
        if heard is None:
            if kind == "cmd_clips":
                txt = path.with_suffix(".txt")
                heard = txt.read_text(encoding="utf-8").strip() if txt.exists() else ""
            else:
                heard = wakes.get(stem[:11], "")
        with wave.open(str(path)) as w:
            secs = w.getnframes() / w.getframerate()
        rows.append({"id": key, "kind": "명령" if kind == "cmd_clips" else "호출", "secs": round(secs, 1),
                     "when": f"{stem[:2]}/{stem[2:4]} {stem[5:7]}:{stem[7:9]}", "heard": heard,
                     "text": old.get("text", heard), "status": old.get("status", "")})
    return rows


def playable(path: Path) -> bytes:
    """작게 녹음된 것도 들리게 소리를 키운 wav (저장된 파일은 그대로)."""
    with wave.open(str(path)) as w:
        rate, a = w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("float32")
    peak = float(np.abs(a).max()) if a.size else 0.0
    a = a * min(12.0, 26000 / max(peak, 1.0))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(a.astype("<i2").tobytes())
    return buf.getvalue()


def save(key: str, text: str, status: str, heard: str) -> None:
    """status: ok(쓸 것) / drop(안 쓸 것) / ''(표시 취소)."""
    path = sources()[key]
    text = " ".join(text.split())
    if status not in ("ok", "drop", "") or (status == "ok" and not text):
        raise ValueError("저장할 글이 비어 있어요")
    with LOCK:
        OUT.mkdir(parents=True, exist_ok=True)
        labels = load_labels()
        copy = OUT / (key.replace("/", "_") + ".wav")
        if status == "":
            labels.pop(key, None)
        else:
            if path != copy:
                shutil.copy2(path, copy)
            labels[key] = {"file": copy.name, "text": text, "status": status, "heard": heard,
                           "saved": datetime.now().isoformat(timespec="seconds")}
        tmp = LABELS.with_suffix(".tmp")
        tmp.write_text(json.dumps(labels, ensure_ascii=False, indent=1), encoding="utf-8")
        for i in range(5):  # 백신 등이 잠깐 잡고 있으면 다시
            try:
                tmp.replace(LABELS)
                break
            except PermissionError:
                if i == 4:
                    raise
                time.sleep(0.1)


PAGE = """<!DOCTYPE html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>녹음 편집</title><style>
body{background:#101411;color:#e6ece7;font:16px/1.5 "Malgun Gothic",sans-serif;max-width:860px;margin:0 auto;padding:20px}
header{position:sticky;top:0;background:#101411;padding:8px 0 12px;border-bottom:1px solid #2c352e;z-index:1}
h1{font-size:20px;margin:0 0 4px}p{margin:4px 0;color:#a5b0a7;font-size:14px}
.row{padding:12px;border-left:3px solid transparent;border-bottom:1px solid #222a24}
.row.now{background:#19201b;border-left-color:#5fd38a}.meta{font-size:13px;color:#a5b0a7;margin-bottom:6px}
.line{display:flex;gap:8px;flex-wrap:wrap}input[type=text]{flex:1 1 300px;min-width:0;font:inherit;color:inherit;background:#0b0e0c;
border:1px solid #3a463d;border-radius:6px;padding:7px 10px}button{font:inherit;font-size:14px;color:inherit;background:#26302a;
border:1px solid #3a463d;border-radius:6px;padding:6px 12px;cursor:pointer}button:hover{background:#334039}
:focus-visible{outline:2px solid #5fd38a;outline-offset:1px}
.ok .st{color:#5fd38a}.drop .st{color:#e0a058}.drop input{opacity:.5;text-decoration:line-through}#err{color:#ff8f80}
</style><header><h1>녹음 편집</h1><p id="count"></p>
<p>칸을 누르면 소리가 나요. 들린 그대로 고치고 <b>Enter</b> = 저장하고 다음 · <b>Ctrl+Space</b> = 다시 듣기 · <b>Ctrl+Delete</b> = 안 쓰기</p>
<p>내 목소리가 아니거나(TV, 다른 사람) 무슨 말인지 모르겠으면 '안 쓰기'를 누르세요.</p>
<label><input type="checkbox" id="left"> 남은 것만 보기</label><p id="err" role="alert"></p></header><main></main><script>
const main=document.querySelector('main'),au=new Audio();let rows=[],cur=null;
const $=id=>document.getElementById(id);
function play(r){au.src='/audio?id='+encodeURIComponent(r.id);au.play().catch(e=>{if(e.name!='AbortError')$('err').textContent='소리를 못 틀었어요: '+e.message})}
function paint(r){r.el.className='row '+r.status+(r===cur?' now':'');
 r.el.querySelector('.st').textContent={ok:'저장됨',drop:'안 씀'}[r.status]||'';
 r.el.hidden=$('left').checked&&!!r.status&&r!==cur}
function count(){const n=s=>rows.filter(r=>r.status==s).length;
 $('count').textContent=`전체 ${rows.length}개 · 저장 ${n('ok')} · 안 씀 ${n('drop')} · 남음 ${n('')}`}
function focus(r){if(cur===r)return;const old=cur;cur=r;if(old)paint(old);paint(r);play(r)}
async function save(r,status){$('err').textContent='';
 try{const q=await fetch('/save',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({id:r.id,text:r.inp.value,status,heard:r.heard})});if(!q.ok)throw Error(await q.text())}
 catch(e){$('err').textContent='저장 못 했어요: '+e.message;return}
 r.status=status;paint(r);count();if(!status)return;
 const i=rows.indexOf(r),n=rows.slice(i+1).find(x=>!x.status)||rows.find(x=>!x.status);
 if(n){n.el.hidden=false;n.inp.focus();n.el.scrollIntoView({block:'center'})}else $('count').textContent+=' · 다 했어요!'}
function btn(t,f){const b=document.createElement('button');b.textContent=t;b.onclick=f;return b}
fetch('/list').then(r=>r.json()).then(d=>{rows=d;for(const r of rows){
 const el=r.el=document.createElement('div'),m=document.createElement('div'),l=document.createElement('div'),i=r.inp=document.createElement('input');
 m.className='meta';m.append(`${r.kind} · ${r.when} · ${r.secs}초 · 캐런이 들은 말: ${r.heard||'(없음)'} `);
 const s=document.createElement('b');s.className='st';m.append(s);
 i.type='text';i.value=r.text;i.setAttribute('aria-label','들린 말 '+r.when);i.onfocus=()=>focus(r);
 i.onkeydown=e=>{if(e.isComposing)return;if(e.key=='Enter'){e.preventDefault();save(r,'ok')}
  else if(e.ctrlKey&&e.code=='Space'){e.preventDefault();play(r)}else if(e.ctrlKey&&e.key=='Delete'){e.preventDefault();save(r,'drop')}};
 l.className='line';l.append(btn('듣기',()=>{if(cur===r)play(r);else focus(r)}),i,btn('저장',()=>save(r,'ok')),btn('안 쓰기',()=>save(r,'drop')),btn('되돌리기',()=>{i.value=r.heard;save(r,'')}));
 el.append(m,l);main.append(el);paint(r)}count()}).catch(e=>$('err').textContent='목록을 못 읽었어요: '+e.message);
$('left').onchange=()=>rows.forEach(paint);
</script></html>"""


class Handler(BaseHTTPRequestHandler):
    hosts = HOSTS

    def _send(self, code: int, body: bytes | str, kind: str = "text/plain; charset=utf-8") -> None:
        body = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _local(self) -> bool:
        """다른 사이트가 이 주소로 녹음을 읽거나 저장하지 못하게."""
        origin = self.headers.get("Origin")
        ok = self.headers.get("Host") in self.hosts and (origin is None or origin.removeprefix("http://") in self.hosts)
        if not ok:
            self._send(403, "막힘")
        return ok

    def do_GET(self):
        if not self._local():
            return
        from urllib.parse import parse_qs, urlparse

        u = urlparse(self.path)
        if u.path == "/":
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif u.path == "/list":
            self._send(200, json.dumps(listing(), ensure_ascii=False), "application/json")
        elif u.path == "/audio" and (p := sources().get(parse_qs(u.query).get("id", [""])[0])):
            self._send(200, playable(p), "audio/wav")
        else:
            self._send(404, "없음")

    def do_POST(self):
        if not self._local():
            return
        try:
            d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            save(d["id"], d["text"], d["status"], d["heard"])
            self._send(200, "ok")
        except (KeyError, ValueError, OSError) as e:
            self._send(400, str(e))

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer.allow_reuse_address = False  # 윈도우에선 켜져 있으면 두 번 떠 버림
    url = f"http://127.0.0.1:{PORT}/"
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        sys.exit(f"이미 켜져 있는 것 같아요: {url}")
    print(f"녹음 편집: {url}  (끝내기: Ctrl+C)", flush=True)
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
