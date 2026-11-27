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
사용자가 한 말(음성 인식 결과라 오타나 줄임말이 있을 수 있음)을 보고, 아래 도구 중 알맞은 것을 호출해라.
- 스스로 작업을 수행하거나 내용을 지어내지 말고, 도구 호출로만 일을 시켜라.
- 과목명(course)은 사용자가 말한 단어를 절대 바꾸거나 다른 과목으로 추측하지 말고 그대로 넣어라. 줄임말 해석은 코드가 한다.
- 사용자가 말하지 않은 인자는 넣지 마라.
- '앞으로 ~라고 하면 ~해줘'처럼 작업 묶음을 기억하라고 하면 save_skill을 호출해라.
- 맞는 도구가 없거나 요청이 모호하면 도구를 호출하지 말고, 한두 문장으로 짧게 되물어라.
- 한 요청에 여러 작업이 있으면 도구를 여러 번 호출해라."""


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

    def route(self, text: str) -> RouteResult:
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=1024,
            system=SYSTEM,
            tools=registry.schemas(),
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

    def __init__(self, model: str, base_url: str = "http://localhost:11434", timeout: float = 180.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.model = model
        self.label = f"local:{model}"
        self.think: bool | None = False  # 도구 선택엔 '생각 모드'가 필요 없어서 끔 (지원 안 하면 None)

    def _post(self, path: str, payload: dict[str, Any]) -> tuple[int, str]:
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
            raise RuntimeError(f"Ollama에 연결할 수 없어요 ({self.base_url}). Ollama가 켜져 있나요? {e.reason}")

    @staticmethod
    def _tools() -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {"name": s["name"], "description": s["description"], "parameters": s["input_schema"]},
            }
            for s in registry.schemas()
        ]

    def route(self, text: str) -> RouteResult:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
            "tools": self._tools(),
            "stream": False,
            "options": {"temperature": 0, "num_predict": 256},  # 도구 대신 길게 떠드는 시간 제한
            "keep_alive": "30m",  # 모델을 메모리에 붙잡아 두어 두 번째부터 빠르게
        }
        if self.think is not None:
            payload["think"] = self.think
        status, body = self._post("/api/chat", payload)
        if status == 400 and "think" in body and self.think is not None:
            self.think = None  # 생각 모드 옵션을 모르는 모델이면 빼고 재시도
            payload.pop("think")
            status, body = self._post("/api/chat", payload)
        if status != 200:
            raise RuntimeError(f"Ollama {status}: {body[:200]}")
        msg = json.loads(body).get("message", {})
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

    def route(self, text: str) -> RouteResult:
        try:
            return self.primary.route(text)
        except Exception as e:
            print(f"(API 실패: {type(e).__name__} → 로컬 모델로 처리)")
            return self.fallback.route(text)


def make_router(cfg, backend: str | None = None):
    backend = backend or cfg.router_backend
    local = lambda: OllamaRouter(cfg.local_model, cfg.local_base_url)  # noqa: E731
    if backend == "local":
        return local()
    if backend == "auto":
        try:
            api = Router(cfg.router_model, base_url=cfg.router_base_url)
        except SystemExit:  # 키가 없으면 로컬만
            return local()
        return FallbackRouter(api, local())
    return Router(cfg.router_model, base_url=cfg.router_base_url)
