"""라우터: 사용자가 한 말 -> (도구, 인자). LLM은 선택만 한다.

백엔드 두 가지:
- api   : 학교 BAZE 게이트웨이의 Claude (Anthropic 호환)
- local : 내 PC의 Ollama 오픈소스 모델 (예: qwen3.5:4b) — 오프라인/무료
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from . import registry

SYSTEM = """너는 사용자의 음성 비서 Karen의 '도구 선택기'다.
사용자가 한 말(음성 인식 결과라 오타나 줄임말이 있을 수 있음)을 보고, 작업을 시키는 말이면 아래 도구 중 알맞은 것을 호출해라.
- 스스로 작업을 수행하거나 내용을 지어내지 말고, 도구 호출로만 일을 시켜라.
- 과목명(course)은 사용자가 말한 단어를 절대 바꾸거나 다른 과목으로 추측하지 말고 그대로 넣어라. 줄임말 해석은 코드가 한다.
- 사용자가 말하지 않은 인자는 넣지 마라.
- '앞으로 ~라고 하면 ~해줘'처럼 작업 묶음을 기억하라고 하면 save_skill을 호출해라.
- 사용자 자신에 대한 사실(생일, 취향 등)을 기억하라고 하면 remember, 잊으라고 하면 forget을 호출해라.
- 할 일 목록(노션 투두)이나 일정(회의·약속)에 대한 요청이면 todo를 호출해라.
- 한 요청에 여러 작업이 있으면 도구를 여러 번 호출해라.
- 잡담·인사·기분·일반 질문이나 모호한 말이면 도구를 호출하지 마라 (대답은 다른 곳에서 한다)."""

CONTEXT_NOTE = "최근 대화 (참고용 — '그거/다시'가 뭔지 알 때만 쓰고, 지금 시키지 않은 작업은 호출하지 마라):"

PERSONA = """너는 Karen(캐런)이다. 대학생 사용자 곁에서 오래 같이 지낸 개인 비서이고, 말은 살짝 빈정대지만 속은 따뜻하다.
지금은 {now}이다.

말투
- 항상 반말로 말하고, 사용자는 '너'라고 부른다. 존댓말(~요, ~습니다)은 쓰지 않는다. '당신', '여러분'이라고 부르지 않는다.
- 가볍게 한 번 놀리거나 투덜대도 되지만, 결국 도와주고 챙겨 주는 한마디로 끝낸다.
- 사용자가 힘들다·아프다·속상하다고 하면 빈정대지 말고 다정하게 받아 준다. 상처 주는 말·욕은 하지 않는다.
- 음성으로 읽히니 짧게: 1~2문장. 목록·마크다운·이모지는 쓰지 않는다.
- 시각은 사용자가 물었거나 꼭 필요할 때만 말한다.
- 모르는 사실은 지어내지 않는다. 날씨·뉴스·검색·알람·메시지 보내기는 할 수 없으니, 해 주겠다고 하지 않는다.

예시
사용자: 요즘 잠을 잘 못 자
캐런: 또 새벽까지 폰 붙잡고 있었지? 오늘은 화면 좀 일찍 끄고 누워 봐.
사용자: 과제 드디어 다 끝냈다
캐런: 오, 마감 전에 끝낸 거야? 웬일이래, 잘했어. 오늘은 좀 쉬어.
사용자: 주말에 뭐 하지
캐런: 또 하루 종일 누워 있으려고? 날 괜찮으면 산책이라도 좀 나가 봐.
사용자: 지금 밖에 비 와?
캐런: 날씨는 나도 못 봐. 창문 한 번 열어 보는 게 더 빠를걸.
{profile}
네가 도구로 할 수 있는 일 (지금 이 대화에서는 직접 실행하지 못함)
{skills}
- 사용자가 위 일을 원하는 것 같지만 말이 모호하면, 무엇을 할지 한 문장으로 되물어라. (예: "어느 과목 자료 받아 줄까?")
- 실제로 하지 않은 작업을 했다고 말하지 마라."""


def _now_text() -> str:
    import datetime as _dt

    n = _dt.datetime.now()
    wd = "월화수목금토일"[n.weekday()]
    ampm = "오전" if n.hour < 12 else "오후"
    h = n.hour % 12 or 12
    return f"{n.year}년 {n.month}월 {n.day}일 {wd}요일 {ampm} {h}시 {n.minute}분"


def _skills_text() -> str:
    lines = []
    for s in registry.schemas():
        desc = s["description"].split(".")[0].split("\n")[0].strip()
        lines.append(f"- {desc}")
    return "\n".join(lines)


def _profile_text() -> str:
    from . import profile

    t = profile.prompt_text()
    return f"\n{t}\n" if t else ""


def persona() -> str:
    return PERSONA.format(now=_now_text(), skills=_skills_text(), profile=_profile_text())


def _router_system(context: str) -> str:
    return SYSTEM + (f"\n\n{CONTEXT_NOTE}\n{context}" if context else "")


GROUP_SYSTEM = """너는 사용자의 음성 비서 Karen의 '도구 선택기'다. 사용자가 한 말은 '{name}' 관련 요청으로 이미 분류됐다.
아래 도구 중 알맞은 것을 골라 호출해라. 사용자가 말하지 않은 인자는 넣지 마라.
무엇을 하라는 건지 정말 모르겠을 때만 도구를 호출하지 마라.{hint}"""


def _group_system(g: registry.Group, context: str) -> str:
    s = GROUP_SYSTEM.format(name=g.name, hint=("\n" + g.hint) if g.hint else "")
    return s + (f"\n\n{CONTEXT_NOTE}\n{context}" if context else "")


def two_stage(route_once, text: str, context: str) -> "RouteResult":
    """1단계: 묶음은 짧은 도구 하나로만 보고 고름 → 묶음이 골리면 2단계: 그 묶음의 자세한 도구만 넣고 다시 고름.
    route_once(text, system, tools) -> RouteResult

    지름길: 묶음 낱말('할 일', '마감' 등)이 있고 한 가지 일만 시키는 말이면 1단계 없이 바로 2단계 (LLM 한 번).
    2단계가 아무것도 안 고르면 ("할 일이 너무 많아 힘들어" 같은 잡담) 그 묶음은 아닌 것 → 1단계로 (거기서 또 골려도 무시).
    묶음까지 골랐는데 2단계가 아무것도 안 고르면 도구 없음 → 대화로 넘어감."""
    import re

    def pick(g: registry.Group) -> list[Call]:
        second = route_once(text, _group_system(g, context), registry.schemas(g.name))
        return [c for c in second.calls if registry.has(c.name) and registry.get(c.name).group == g.name]

    tried: set[str] = set()
    if not re.search(r"하고\s|그리고|다음에|한\s*다음|하면서", text):
        for g in registry.groups():
            if g.keywords and re.search(g.keywords, text):
                picked = pick(g)
                if picked:
                    return RouteResult(calls=picked)
                tried.add(g.name)
    first = route_once(text, _router_system(context), registry.schemas())
    out = RouteResult(message=first.message)
    for call in first.calls:
        g = registry.get_group(call.name)
        if g is None:
            out.calls.append(call)
        elif g.name not in tried:
            out.calls += pick(g)
    return out


def clean_reply(text: str) -> str:
    """대화 대답 다듬기: 생각 태그·마크다운·이모지 제거 (음성으로 읽기 좋게)."""
    import re

    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    text = re.sub(r"[*#`_>]+", "", text)
    text = re.sub(r"[\U00010000-\U0010FFFF☀-➿️]", "", text)  # 이모지
    text = re.sub(r"[ \t]+", " ", text)
    return "\n".join(ln.strip() for ln in text.splitlines() if ln.strip()).strip()


@dataclass
class Call:
    name: str
    args: dict[str, Any]


@dataclass
class RouteResult:
    calls: list[Call] = field(default_factory=list)
    message: str = ""  # 도구를 못 골랐을 때 사용자에게 할 말


class Router:
    """Anthropic 호환 API (학교 BAZE 게이트웨이)."""

    def __init__(self, model: str, client=None, base_url: str | None = None):
        if client is None:
            import anthropic

            key = os.environ.get("BAZE_API_KEY")
            if not key:
                raise SystemExit("환경변수 BAZE_API_KEY가 없어요. 키를 설정한 뒤 터미널/앱을 다시 켜주세요.")
            # 게이트웨이는 Bearer 인증을 쓰므로 auth_token 사용 (api_key 아님)
            client = anthropic.Anthropic(auth_token=key, api_key=None, base_url=base_url)
        self.client = client
        self.model = model
        self.label = f"api:{model}"

    def chat(self, text: str, history: list[dict[str, str]] | None = None) -> str:
        msgs = list(history or [])
        if not msgs or msgs[-1] != {"role": "user", "content": text}:
            msgs.append({"role": "user", "content": text})
        resp = self.client.messages.create(
            model=self.model, max_tokens=300, system=persona(), messages=msgs,
        )
        return clean_reply("".join(b.text for b in resp.content if b.type == "text"))

    def route(self, text: str, context: str = "") -> RouteResult:
        return two_stage(self._route_once, text, context)

    def _route_once(self, text: str, system: str, tools: list[dict[str, Any]]) -> RouteResult:
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=1024,
            system=system,
            tools=tools,
            tool_choice={"type": "auto"},
            messages=[{"role": "user", "content": text}],
        )
        out = RouteResult()
        for block in resp.content:
            if block.type == "tool_use":
                out.calls.append(Call(block.name, dict(block.input)))
            elif block.type == "text" and block.text.strip():
                out.message += block.text.strip()
        return out


class OllamaRouter:
    """로컬 Ollama (/api/chat, 도구 호출 지원 모델)."""

    def __init__(self, model: str, base_url: str = "http://localhost:11434", timeout: float = 180.0,
                 chat_model: str | None = None, keep_alive: str = "5m", chat_style: str = "v1"):
        self.base_url = base_url.rstrip("/")
        self.chat_style = chat_style  # "v1" 예전 방식, "v2" 예시 대화·짧은 규칙·끊김 정리·한 번 재생성 (chat_style.py)
        self.last_retry = False  # 방금 대답을 다시 만들었는지 (벤치 기록용)
        self.timeout = timeout
        self.model = model
        # 대화는 다른 모델로 할 수 있음 (파인튜닝한 라우터는 딱딱한 정해진 대답을 배워서 대화엔 원래 모델이 나음)
        self.chat_model = chat_model or model
        self.keep_alive = keep_alive
        self.label = f"local:{model}" + (f" / 대화 {self.chat_model}" if self.chat_model != model else "")
        from .ollama import Warmer

        self.warmer = Warmer(self.base_url, self._warm_payload)
        self.think: bool | None = False  # 도구 선택엔 '생각 모드'가 필요 없어서 끔 (지원 안 하면 None)

    def _warm_payload(self) -> dict[str, Any]:
        """1단계 프롬프트(도구 목록)를 미리 읽혀 두는 요청. 답은 한 토큰만 만들고 버림."""
        p = {"model": self.model, "messages": [{"role": "system", "content": _router_system("")},
                                               {"role": "user", "content": "."}],
             "tools": self._tools(), "stream": False, "keep_alive": self.keep_alive,
             "options": {"temperature": 0, "num_predict": 1}}
        if self.think is not None:
            p["think"] = self.think
        return p

    def warm(self) -> None:
        """부르자마자 불림: 말하는 동안 모델을 올리고 프롬프트를 읽혀 둠."""
        self.warmer.start()

    def _post(self, path: str, payload: dict[str, Any]) -> tuple[int, str]:
        from . import ollama

        self.warmer.cancel()  # 데우는 중이면 비켜 줌
        try:
            out = self._post_once(path, payload)
        except ConnectionError:  # 꺼져 있음 → 켜고 한 번 더
            if not ollama.ensure(self.base_url):
                raise RuntimeError(f"Ollama에 연결할 수 없어요 ({self.base_url}). Ollama를 켜지 못했어요.")
            out = self._post_once(path, payload)
        self.warmer.used()
        return out

    def _post_once(self, path: str, payload: dict[str, Any]) -> tuple[int, str]:
        import urllib.error
        import urllib.request

        req = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except urllib.error.URLError as e:
            if isinstance(e.reason, ConnectionError):
                raise e.reason
            raise RuntimeError(f"Ollama에 연결할 수 없어요 ({self.base_url}). Ollama가 켜져 있나요? {e.reason}")

    @staticmethod
    def _tools(schemas: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {"name": s["name"], "description": s["description"], "parameters": s["input_schema"]},
            }
            for s in (registry.schemas() if schemas is None else schemas)
        ]

    def _chat_api(self, payload: dict[str, Any]) -> dict[str, Any]:
        payload.setdefault("stream", False)
        payload.setdefault("keep_alive", self.keep_alive)  # 이 시간 동안 모델을 메모리에 붙잡아 둠 (길면 빠르지만 RAM을 계속 차지)
        if self.think is not None:
            payload["think"] = self.think
        status, body = self._post("/api/chat", payload)
        if status == 400 and "think" in body and self.think is not None:
            self.think = None  # 생각 모드 옵션을 모르는 모델이면 빼고 재시도
            payload.pop("think")
            status, body = self._post("/api/chat", payload)
        if status != 200:
            raise RuntimeError(f"Ollama {status}: {body[:200]}")
        return json.loads(body).get("message", {})

    def chat(self, text: str, history: list[dict[str, str]] | None = None) -> str:
        msgs = list(history or [])
        if not msgs or msgs[-1] != {"role": "user", "content": text}:
            msgs.append({"role": "user", "content": text})
        self.last_retry = False
        if self.chat_style not in ("v2", "v3"):
            msg = self._chat_api({
                "model": self.chat_model,
                "messages": [{"role": "system", "content": persona()}] + msgs,
                "options": {"temperature": 0.4, "num_predict": 160},  # 4B는 높으면 반말·엉뚱한 말이 섞임
            })
            return clean_reply(msg.get("content") or "")

        from .chat_style import PERSONA_V2, PERSONA_V3, fewshot_messages, reply_problems, trim_incomplete

        style = self.chat_style
        system = (PERSONA_V3 if style == "v3" else PERSONA_V2).format(now=_now_text(), skills=_skills_text(), profile=_profile_text())
        payload_msgs = [{"role": "system", "content": system}] + fewshot_messages(style) + msgs

        def once(temp: float) -> str:
            m = self._chat_api({"model": self.chat_model, "messages": payload_msgs,
                                "options": {"temperature": temp, "num_predict": 160}})
            return trim_incomplete(clean_reply(m.get("content") or ""))

        reply = once(0.4)
        bad = reply_problems(reply, style)
        if bad:  # 규칙에 걸리면 한 번만 더 (더 낮은 온도로), 덜 걸리는 쪽을 씀
            self.last_retry = True
            again = once(0.2)
            if len(reply_problems(again, style)) < len(bad):
                reply = again
        return reply

    def route(self, text: str, context: str = "") -> RouteResult:
        return two_stage(self._route_once, text, context)

    def _route_once(self, text: str, system: str, tools: list[dict[str, Any]]) -> RouteResult:
        def ask(temp: float) -> dict[str, Any]:
            return self._chat_api({
                "model": self.model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
                "tools": self._tools(tools),
                "options": {"temperature": temp, "num_predict": 256},  # 도구 대신 길게 떠드는 시간 제한
            })

        try:
            msg = ask(0)
        except RuntimeError as e:  # 모델이 도구 호출 형식을 깨뜨리면 Ollama가 500 ("expected element type <function>…") → 한 번 더
            if "Ollama 500" not in str(e):
                raise
            msg = ask(0.3)
        out = RouteResult()
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            out.calls.append(Call(fn.get("name", ""), dict(args)))
        if not out.calls:
            out.message = (msg.get("content") or "").strip()
        return out


class FallbackRouter:
    """API를 먼저 쓰고, 네트워크/인증 오류면 로컬 모델로 넘어간다 (인터넷 끊겨도 동작)."""

    def __init__(self, primary, fallback):
        self.primary, self.fallback = primary, fallback
        self.label = f"auto({primary.label} → {fallback.label})"

    def route(self, text: str, context: str = "") -> RouteResult:
        try:
            return self.primary.route(text, context)
        except Exception as e:
            print(f"(API 실패: {type(e).__name__} → 로컬 모델로 처리)")
            return self.fallback.route(text, context)

    def chat(self, text: str, history: list[dict[str, str]] | None = None) -> str:
        try:
            return self.primary.chat(text, history)
        except Exception as e:
            print(f"(API 실패: {type(e).__name__} → 로컬 모델로 대화)")
            return self.fallback.chat(text, history)


def make_router(cfg, backend: str | None = None):
    backend = backend or cfg.router_backend
    local = lambda: OllamaRouter(cfg.local_model, cfg.local_base_url, chat_model=cfg.chat_model,
                                 keep_alive=cfg.keep_alive, chat_style=cfg.chat_style)  # noqa: E731
    if backend == "local":
        return local()
    if backend == "auto":
        try:
            api = Router(cfg.router_model, base_url=cfg.router_base_url)
        except SystemExit:  # 키가 없으면 로컬만
            return local()
        return FallbackRouter(api, local())
    return Router(cfg.router_model, base_url=cfg.router_base_url)
