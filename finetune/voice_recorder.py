"""문장을 보고 읽으면서 위스퍼 학습용 목소리를 녹음하는 화면.

  python finetune/voice_recorder.py     # 브라우저가 열림. 끝나면 창에서 Ctrl+C

캐런과 같은 마이크 설정(16kHz)으로 녹음해 data/voice_train/recorded/ 에 저장. 중간에 멈춰도 이어서 할 수 있음.
여섯 문장마다 하나는 split=test (학습에 안 넣고, 학습 뒤에 처음 보는 문장도 맞히는지 볼 때 씀).
녹음할 땐 캐런을 꺼 둘 것 ("캐런, ~해줘"를 진짜 명령으로 들음).
"""
from __future__ import annotations

import hashlib
import json
import random
import sys
import threading
import time
import wave
import webbrowser
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clip_editor  # noqa: E402

OUT = clip_editor.OUT / "recorded"
PORT = 8766
RATE = 16000
MAX_SEC = 15.0
END_SILENCE = 1.0  # 말한 뒤 이만큼 조용하면 저절로 끝
TAIL = 0.5  # 스페이스바로 끝내도 이만큼 더 녹음 (바로 멈추면 마지막 글자가 잘렸음)

TEXTS = """
캐런
캐런
캐런
캐런아
캐런아
야 캐런
캐런, 사캠 확인해줘
사캠 확인해줘
사캠 전체 확인해줘
사캠에 새로 올라온 거 있어?
사캠 새 공지 있는지 봐줘
캐런아, 사캠에 과제 올라왔어?
컴구 사캠 확인해줘
블개론 사캠 확인해줘
시프 새 공지 있어?
객지설 과제 올라왔는지 확인해줘
사캠 자료 받아줘
캐런, 컴구 자료 받아줘
시프 자료 받아줘
시프 9주차 자료 받아줘
객지설 3주차 자료 받아줘
블개론 자료 전부 받아줘
블체프 11주차 강의자료 내려받아줘
알고리즘 자료 받아줘
알고리즘 5주차 것만 받아줘
인문고전 자료 받아줘
캐런, 블체프 새 자료 있으면 받아줘
컴퓨터구조 12주차 자료 다운로드해줘
시스템프로그래밍 강의자료 전부 받아줘
객체지향설계 자료 새로 올라온 거 받아줘
블록체인개론 6주차 자료 받아줘
블록체인프로그래밍 자료 받아줘
블록체인 응용 자료 받아줘
블록체인 응용 2주차 강의 틀어줘
강의 틀어줘
캐런, 강의 틀어줘
캐런아, 컴구 강의 틀어줘
시프 강의 틀어줘
시프 10주차 강의 틀어줘
블개론 영상 봐줘
블체프 안 본 강의 틀어줘
객지설 7주차 영상 틀어줘
알고리즘 강의 영상 봐줘
인문고전 13주차 영상 틀어줘
오늘까지인 강의 영상 틀어줘
캐런, 밀린 강의 다 틀어줘
시청 상태 알려줘
캐런, 지금 몇 분 봤어?
강의 얼마나 남았어?
영상 다 봤어?
캡처 시작
캡처 끝
캐런, 컴구 7주차 캡처해줘
시프 4주차 강의 캡처해줘
알고리즘 9주차 영상 캡처해서 PDF로 만들어줘
블개론 8주차 강의 캡처해줘
객지설 2주차 캡처해줘
인문고전 강의 캡처해줘
다운로드 정리해줘
캐런, 다운로드 정리해줘
다운로드 폴더 강의자료 정리해줘
다운로드에 있는 컴구 파일만 정리해줘
시프 파일만 과목 폴더로 옮겨줘
방금 정리한 거 되돌려줘
취소
캐런, 취소해줘
아까 옮긴 파일 원래대로 해줘
할 일 뭐 있어?
캐런, 오늘 할 일 뭐야?
이번 주 할 일 알려줘
이번 주 마감 뭐 있어?
캐런아, 내일까지 해야 되는 거 있어?
이번 주에 볼 영상 뭐 남았어?
컴구 과제 언제까지야?
할 일에 시프 과제 추가해줘
할 일에 알고리즘 복습 넣어줘
내일까지 객지설 보고서 쓰기 추가해줘
금요일까지 블개론 과제 할 일에 적어줘
다음 주 월요일까지 인문고전 에세이 쓰기 추가해줘
컴구 퀴즈 준비 끝냈어
시프 과제 다 했어
블체프 과제 완료로 바꿔줘
인문고전 에세이 마감 일요일로 바꿔줘
알고리즘 복습 할 일에서 지워줘
치과 예약 할 일에서 빼줘
수업 준비 해줘
캐런, 수업준비 스킬 실행해줘
스킬 뭐 있어?
이거 스킬로 저장해줘
내 생일은 십일월 이일이야, 기억해줘
내가 뭐 기억하라고 했지?
방금 기억한 거 잊어줘
클로드한테 물어봐줘
클로드한테 교착 상태가 뭔지 물어봐
캐런, 클로드한테 캐시 미스가 뭔지 물어봐줘
캐시가 뭐야?
페이지 폴트가 뭐야?
스마트 컨트랙트가 뭐야?
이더리움이 뭔지 설명해줘
다형성이 무슨 뜻이야?
동적 계획법 쉽게 설명해줘
파이프라인 해저드가 뭐였지?
시그널 핸들러가 뭐야?
합의 알고리즘 종류 알려줘
응
아니
그래, 해줘
아니, 하지 마
응, 전부 다 받아줘
컴구
시프
블개론
블체프
객지설
알고리즘
인문고전
7주차
십삼 주차
전부 다
알고리즘 말고 시프
컴구 말고 블개론 틀어줘
캐런, 잘 지냈어?
캐런아, 뭐 하고 있어?
안녕 캐런, 좋은 아침
캐런, 넌 누구야?
밥 먹었어?
반갑다
오늘 너무 피곤해
시험 기간이라 힘들어
좋은 말 좀 해줘
고마워, 캐런
캐런, 잘 자
심심한데 얘기 좀 하자
다시 말해줘
방금 뭐라고 했어?
캐런, 조용히 해
이제 그만
지금 몇 시야?
오늘 무슨 요일이야?
캐런, 지금 뭐 받고 있어?
사캠 확인 끝났어?
아까 뭐 했는지 알려줘
오늘 받은 자료 뭐 있어?
사캠 확인하고 새 자료 있으면 받아줘
자료 받고 다운로드 정리까지 해줘
컴구 자료 받고 강의도 틀어줘
다운로드 정리하지 마
강의 틀지 마
컴구 자료는 내일 받을래
"""


def sentences() -> list[dict]:
    """섞어 두어서 중간에 그만둬도 여러 종류가 골고루 모임. 순서와 id 는 매번 같음."""
    seen: dict[str, int] = {}
    rows = []
    for text in filter(None, map(str.strip, TEXTS.splitlines())):
        seen[text] = n = seen.get(text, 0) + 1
        rows.append({"id": hashlib.sha1(f"{text}#{n}".encode()).hexdigest()[:10], "text": text})
    random.Random(7).shuffle(rows)
    first: dict[str, str] = {}
    for i, r in enumerate(rows):  # 같은 말을 여러 번 녹음하는 것은 모두 같은 쪽으로 (학습한 문장으로 채점하지 않게)
        r["split"] = first.setdefault(r["text"], "test" if i % 6 == 5 else "train")
    return rows


def written(text: str) -> str:
    """읽으라고 한글로 적어 둔 숫자 → 위스퍼가 적는 꼴 (학습·채점 정답용)."""
    return text.replace("십삼 주차", "13주차").replace("십일월 이일", "11월 2일")


def load() -> dict:
    p = OUT / "recorded.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


class Mic:
    """녹음 하나씩. 멈추라는 말이 없어도 MAX_SEC 뒤엔 마이크를 끔 (창을 닫아 버린 경우)."""

    def __init__(self):
        self.lock = threading.RLock()
        self.stream = self.timer = None
        self.chunks: list[np.ndarray] = []
        self.spoke = 0.0  # 말소리가 들린 시간(초)
        self.quiet = 0.0  # 마지막 말소리 뒤로 조용한 시간(초)

    def start(self) -> None:
        import sounddevice as sd

        with self.lock:
            self.close()
            self.chunks = chunks = []
            self.spoke = self.quiet = 0.0
            ready = threading.Event()

            def cb(data, frames, t, status):
                chunks.append(data[:, 0].copy())
                sec = len(data) / RATE
                if float(np.sqrt(np.mean(data ** 2))) >= 0.008:
                    self.spoke, self.quiet = self.spoke + sec, 0.0
                else:
                    self.quiet += sec
                ready.set()

            self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", callback=cb)
            self.stream.start()
            self.timer = threading.Timer(MAX_SEC, self.close)
            self.timer.daemon = True
            self.timer.start()
            if not ready.wait(3):  # 소리가 실제로 들어오기 시작해야 "말하세요"를 띄움 (첫 글자 안 잘리게)
                self.close()
                raise OSError("마이크에서 소리가 안 들어와요")

    def close(self) -> None:
        with self.lock:
            if self.timer:
                self.timer.cancel()
            if self.stream:
                self.stream.stop()
                self.stream.close()
            self.stream = self.timer = None

    def stop(self) -> np.ndarray:
        with self.lock:
            if self.stream and self.quiet < TAIL:
                time.sleep(TAIL)
            self.close()
            chunks, self.chunks = self.chunks, []
        return np.concatenate(chunks) if chunks else np.zeros(0, "float32")

    def finished(self) -> bool:
        """말을 했고 그 뒤로 조용한가 (또는 시간이 다 돼서 마이크가 꺼졌나)."""
        return self.stream is None or (self.spoke >= 0.15 and self.quiet >= END_SILENCE)


MIC = Mic()


def problem(audio: np.ndarray) -> str:
    """다시 녹음해야 하면 이유, 괜찮으면 ''."""
    n = audio.size // 800
    if n < 8:
        return "너무 짧아요. 말을 다 한 뒤에 스페이스바를 누르세요"
    rms = np.sqrt(np.mean(audio[: n * 800].reshape(n, 800) ** 2, axis=1))
    if rms.max() < 0.01:
        return "소리가 거의 안 들려요. 조금 더 크게 말하거나 마이크를 확인하세요"
    if rms[-2:].max() > 0.1 * np.percentile(rms, 95):
        return "말이 끝나기 전에 끊겼어요. 다시 읽어 주세요"
    if np.mean(np.abs(audio) > 0.99) > 0.001:
        return "소리가 너무 커서 깨졌어요. 조금 떨어져서 말하세요"
    return ""


def keep(key: str, audio: np.ndarray) -> None:
    row = next(r for r in sentences() if r["id"] == key)
    with clip_editor.LOCK:
        OUT.mkdir(parents=True, exist_ok=True)
        with wave.open(str(OUT / f"{key}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        done = load()
        done[key] = {"file": f"{key}.wav", "text": row["text"], "split": row["split"],
                     "secs": round(audio.size / RATE, 1), "saved": datetime.now().isoformat(timespec="seconds")}
        tmp = OUT / "recorded.tmp"
        tmp.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
        for i in range(5):  # 백신 등이 잠깐 잡고 있으면 다시
            try:
                tmp.replace(OUT / "recorded.json")
                break
            except PermissionError:
                if i == 4:
                    raise
                time.sleep(0.1)


PAGE = """<!DOCTYPE html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>목소리 녹음</title><style>
body{background:#101411;color:#e6ece7;font:16px/1.6 "Malgun Gothic",sans-serif;max-width:760px;margin:0 auto;padding:24px 20px}
h1{font-size:20px;margin:0}p{margin:4px 0;color:#a5b0a7;font-size:14px}progress{width:100%;height:8px;accent-color:#5fd38a}
#card{margin:24px 0 16px;padding:40px 24px;border:2px solid #2c352e;border-radius:10px;text-align:center}
#card.on{border-color:#ff7a66}#text{font-size:32px;line-height:1.4;font-weight:700;word-break:keep-all}
#state{margin-top:16px;font-size:16px;color:#a5b0a7}.on #state{color:#ff9c8c}
.line{display:flex;gap:8px;flex-wrap:wrap;justify-content:center}button{font:inherit;color:inherit;background:#26302a;
border:1px solid #3a463d;border-radius:6px;padding:8px 14px;cursor:pointer}button:hover{background:#334039}
button:disabled{opacity:.4;cursor:default}:focus-visible{outline:2px solid #5fd38a;outline-offset:2px}
#err{color:#ff9c8c;min-height:1.6em;text-align:center}kbd{border:1px solid #3a463d;border-radius:4px;padding:0 5px;font:inherit}
</style><h1>목소리 녹음</h1><p id="count"></p><progress id="bar" value="0"></progress>
<p>평소 캐런에게 말하는 거리와 말투로 읽으세요. 숫자는 편하게 읽으면 돼요. <b>캐런은 꺼 두세요.</b></p>
<div id="card"><div id="text"></div><div id="state" role="status"></div></div><p id="err" role="alert"></p>
<div class="line"><button id="rec">녹음 (스페이스)</button><button id="cancel">이번 것 버리기 (Esc)</button>
<button id="play">들어보기 (P)</button><button id="prev">이전 (←)</button><button id="next">다음 (→)</button></div>
<p style="margin-top:20px"><kbd>스페이스</kbd> 를 누르고 "말하세요"가 뜨면 읽으세요. 다 읽고 1초쯤 가만히 있으면 저절로 저장하고 다음 문장으로 넘어가요.
잘못 읽었으면 <kbd>Esc</kbd>, 이미 저장된 것은 <kbd>←</kbd> 로 돌아가 다시 녹음하면 바뀌어요.</p><script>
const $=id=>document.getElementById(id),au=new Audio();let rows=[],at=0,mode='idle',poll;
function show(){const r=rows[at],n=rows.filter(x=>x.done).length;$('text').textContent=r.text;
 $('count').textContent=`${n} / ${rows.length} 녹음함`+(n==rows.length?' · 다 했어요!':'');$('bar').max=rows.length;$('bar').value=n;
 $('card').className=mode=='rec'?'on':'';
 $('state').textContent={idle:r.done?'녹음돼 있어요 (다시 녹음하면 바뀜)':'스페이스를 누르면 시작',wait:'잠깐만요…',rec:'● 말하세요 (다 읽으면 저절로 저장)'}[mode];
 $('rec').textContent=mode=='rec'?'다 읽음 (스페이스)':'녹음 (스페이스)';$('rec').disabled=mode=='wait';$('cancel').disabled=mode!='rec';
 $('play').disabled=mode!='idle'||!r.done;$('prev').disabled=mode!='idle'||at==0;$('next').disabled=mode!='idle'||at==rows.length-1}
async function post(path,body={}){const q=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 if(!q.ok)throw Error(await q.text())}
function go(i){if(mode!='idle'||i<0||i>=rows.length)return;au.pause();at=i;$('err').textContent='';show()}
async function rec(){if(mode=='wait')return;clearInterval(poll);const was=mode;mode='wait';show();$('err').textContent='';au.pause();
 try{if(was=='idle'){await post('/start');mode='rec';poll=setInterval(async()=>{
   try{if((await (await fetch('/finished')).json())&&mode=='rec')rec()}catch(e){}},200)}
  else{await post('/stop',{id:rows[at].id});rows[at].done=true;mode='idle';
   let n=rows.findIndex((r,i)=>i>at&&!r.done);if(n<0)n=rows.findIndex(r=>!r.done);if(n>=0)at=n}}
 catch(e){mode='idle';$('err').textContent=e.message}show()}
async function cancel(){if(mode!='rec')return;clearInterval(poll);mode='wait';show();try{await post('/cancel')}catch(e){$('err').textContent=e.message}mode='idle';show()}
function play(){if(mode!='idle'||!rows[at].done)return;au.src='/audio?id='+rows[at].id+'&t='+Date.now();
 au.play().catch(e=>{if(e.name!='AbortError')$('err').textContent='소리를 못 틀었어요: '+e.message})}
$('rec').onclick=rec;$('cancel').onclick=cancel;$('play').onclick=play;$('prev').onclick=()=>go(at-1);$('next').onclick=()=>go(at+1);
document.onkeydown=e=>{const f={Space:rec,Escape:cancel,KeyP:play,ArrowLeft:()=>go(at-1),ArrowRight:()=>go(at+1)}[e.code];
 if(!f||e.ctrlKey||e.altKey||e.metaKey)return;e.preventDefault();if(!e.repeat)f()};
document.onkeyup=e=>{if(e.code=='Space')e.preventDefault()};
addEventListener('pagehide',()=>{if(mode!='idle')navigator.sendBeacon('/cancel','{}')});
fetch('/list').then(r=>r.json()).then(d=>{rows=d;at=Math.max(0,rows.findIndex(r=>!r.done));show()}).catch(e=>$('err').textContent='문장을 못 읽었어요: '+e.message);
</script></html>"""


class Handler(clip_editor.Handler):
    hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}

    def do_GET(self):
        if not self._local():
            return
        u = urlparse(self.path)
        if u.path == "/":
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif u.path == "/list":
            done = load()
            self._send(200, json.dumps([{**r, "done": r["id"] in done and not done[r["id"]].get("redo")} for r in sentences()], ensure_ascii=False),
                       "application/json")
        elif u.path == "/finished":
            self._send(200, json.dumps(MIC.finished()), "application/json")
        elif u.path == "/audio" and (row := load().get(parse_qs(u.query).get("id", [""])[0])):
            self._send(200, clip_editor.playable(OUT / row["file"]), "audio/wav")
        else:
            self._send(404, "없음")

    def do_POST(self):
        if not self._local():
            return
        try:
            d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if self.path == "/start":
                MIC.start()
            elif self.path == "/cancel":
                MIC.stop()
            elif self.path == "/stop":
                audio = MIC.stop()
                if why := problem(audio):
                    self._send(400, why)
                    return
                keep(d["id"], audio)
            else:
                self._send(404, "없음")
                return
            self._send(200, "ok")
        except Exception as e:  # 마이크 오류 종류가 많아서 모두 화면에 보여 줌
            self._send(400, f"안 됐어요: {e}")


def main() -> None:
    ThreadingHTTPServer.allow_reuse_address = False
    url = f"http://127.0.0.1:{PORT}/"
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        sys.exit(f"이미 켜져 있는 것 같아요: {url}")
    print(f"목소리 녹음: {url}  (끝내기: Ctrl+C)", flush=True)
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        MIC.close()


if __name__ == "__main__":
    main()
