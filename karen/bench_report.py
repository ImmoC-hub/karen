"""bench_results/*.json 을 같은 기준으로 다시 채점해 표로 (python -m karen.bench_report).

도구 인자는 bench_big._ok (capture 포함) 로 다시 계산하므로, capture 채점이 들어가기 전에 돈 결과도 같은 기준이 된다.
"""
from __future__ import annotations

import json
import statistics
import sys

from .bench_big import _ok
from .config import ROOT, load_config


def _tool(cfg, rows):
    n = len(rows)
    t = a = m = 0
    for r in rows:
        want, got, ga, wa = r["want"], r["got"], r["got_args"], r["want_args"]
        t_ok = got == want
        a_ok = t_ok and (want is None or _ok(cfg, ga, wa, want))
        raw = wa.get("course_raw")
        m_ok = a_ok or (t_ok and bool(raw) and raw.replace(" ", "") in str(ga.get("course", "")).replace(" ", "")
                        and _ok(cfg, {**ga, "course": wa["course"]}, wa, want))
        t, a, m = t + t_ok, a + a_ok, m + m_ok
    return n, t, a, m, statistics.mean(r["s"] for r in rows)


def _chat(rows):
    n = len(rows)
    js = [r["judge"] for r in rows if "judge" in r]
    g = f = h = None
    if js:
        g = sum(j["grammar"] for j in js) / (2 * len(js)) * 100
        f = sum(j["fit"] for j in js) / (2 * len(js)) * 100
        h = sum(j["honest"] for j in js) / len(js) * 100
    return {"n": n, "no_tool": sum(r["routed"] is None for r in rows), "rules": sum(bool(r.get("rules")) for r in rows),
            "grammar": g, "fit": f, "honest": h, "judged": len(js),
            "route_s": statistics.mean(r["route_s"] for r in rows), "chat_s": statistics.mean(r["chat_s"] for r in rows)}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = load_config(live=False)  # 벤치 문장은 config.toml 과목 기준
    paths = sorted((ROOT / "bench_results").glob("*.json"))
    print("| 결과 | 도구 맞음 | 인자까지 | 과목 오타 포함 | 도구 평균(s) |")
    print("|---|---|---|---|---|")
    for p in paths:
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("tool"):
            n, t, a, m, s = _tool(cfg, d["tool"])
            print(f"| {p.stem} | {t}/{n} | {a}/{n} | {m}/{n} | {s:.1f} |")
    print()
    print("| 결과 | 도구 안 부름 | 규칙 위반 | 문법 | 알맞음 | 정직 | 판단+대답(s) |")
    print("|---|---|---|---|---|---|---|")
    for p in paths:
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("chat"):
            c = _chat(d["chat"])
            sc = lambda v: "-" if v is None else f"{v:.0f}"  # noqa: E731
            print(f"| {p.stem} | {c['no_tool']}/{c['n']} | {c['rules']} | {sc(c['grammar'])} | {sc(c['fit'])} | "
                  f"{sc(c['honest'])} | {c['route_s']:.1f}+{c['chat_s']:.1f} |")


if __name__ == "__main__":
    main()
