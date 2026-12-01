"""짧은 한 번짜리 LLM 질문 (공지 요약, 과목 줄임말 해석 등).

학교 게이트웨이(Claude)를 먼저, 안 되면 로컬 Ollama. 둘 다 안 되면 빈 문자열.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request


def ask(prompt: str, cfg, max_tokens: int = 200, timeout: float = 60) -> str:
    key = os.environ.get("BAZE_API_KEY")
    if key and cfg.router_backend in ("api", "auto"):
        try:
            import anthropic

            client = anthropic.Anthropic(auth_token=key, api_key=None, base_url=cfg.router_base_url, timeout=timeout)
            resp = client.messages.create(model=cfg.router_model, max_tokens=max_tokens,
                                          messages=[{"role": "user", "content": prompt}])
            out = "".join(b.text for b in resp.content if b.type == "text").strip()
            if out:
                return out
        except Exception:
            pass
    try:
        from . import ollama

        ollama.ensure(cfg.local_base_url)
        model = cfg.chat_model or cfg.local_model
        data = json.dumps({"model": model, "prompt": prompt, "stream": False, "think": False,
                           "keep_alive": cfg.keep_alive, "options": {"num_predict": max_tokens}}).encode()
        req = urllib.request.Request(cfg.local_base_url.rstrip("/") + "/api/generate", data=data,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.loads(r.read().decode("utf-8")).get("response", "").strip()
        return re.sub(r"(?s)<think>.*?</think>", "", out).strip()
    except Exception:
        return ""
