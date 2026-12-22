"""대화 데이터 검사: python finetune/check_chat.py [파일…]  (형식, 말투 규칙, 반복, 벤치 겹침)."""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from karen.bench_cases import CHAT_CASES, HARD_CHAT_CASES  # noqa: E402
from karen.chat_style import FEWSHOT, FEWSHOT_V3, reply_problems  # noqa: E402

DIR = Path(__file__).resolve().parent / "data" / "chat"
HABITS = {"좀": r"(?<!\S)좀(?!\S)", "~겠다/겠네": r"겠[다네]", "~나 보다/보네": r"[나가] 보[다네]", "~네.": r"네[.,]", "너(는/도)": r"(?<!\S)너(?!\S)",
          "쉬어/누워/자": r"쉬[어자]|누워|푹 자"}
CANNOT = re.compile(r"내가 (?:직접 )?(?:못|할 수 없|볼 수 없|확인할 수 없|조회하지|지원하지|알 수 없|알지 못)|나한테 (?:없|권한|확인|접근)|기능이? (?:없|나한테)")
SEARCH = re.compile(r"찾아\s?(?:서|봐)?[^.]{0,8}줄게|검색해 줄게|알람[^.]*줄게")
flat = lambda t: re.sub(r"[^\w]", "", t)  # noqa: E731


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    files = [Path(p) for p in sys.argv[1:]] or sorted(DIR.glob("*.jsonl"))
    bench = {flat(t): t for t in (*CHAT_CASES, *HARD_CHAT_CASES, *(u for u, _ in (*FEWSHOT, *FEWSHOT_V3)))}
    seen: dict[str, str] = {}
    for f in files:
        rows = [json.loads(ln)["messages"] for ln in open(f, encoding="utf-8") if ln.strip()]
        reps = [m["content"] for r in rows for m in r if m["role"] == "assistant"]
        print(f"\n== {f.name}: 대화 {len(rows)}개, 대답 {len(reps)}개, 여러 번 주고받기 {sum(len(r) > 2 for r in rows)}개")
        for r in rows:
            roles = [m["role"] for m in r]
            if roles != ["user", "assistant"] * (len(r) // 2) or not all(m["content"].strip() for m in r):
                print("  ❌ 형식:", r)
            for m in r:
                if m["role"] == "assistant" and (p := reply_problems(m["content"])):
                    print("  ⚠ 말투", p, m["content"])
                if m["role"] == "assistant" and SEARCH.search(m["content"]):
                    print("  ⚠ 찾아 준다고 약속:", m["content"])
            k = flat(r[0]["content"])
            for b, t in bench.items():
                if (len(b) >= 4 and b in k) or SequenceMatcher(None, k, b).ratio() >= 0.7:
                    print(f"  ⚠ 벤치와 비슷: {r[0]['content']}  ≈  {t}")
            for o, t in seen.items():
                if SequenceMatcher(None, k, o).ratio() >= 0.75:
                    print(f"  ⚠ 서로 비슷: {r[0]['content']}  ≈  {t}")
            seen[k] = r[0]["content"]
        n = len(reps)
        print("  버릇:", ", ".join(f"{k} {c} ({c / n:.0%})" for k, p in HABITS.items() if (c := sum(bool(re.search(p, x)) for x in reps))))
        cant = [x for x in reps if CANNOT.search(x)]
        print(f"  '못 한다' 대답 {len(cant)}개 ({len(cant) / n:.0%}), 그중 '직접/앱/확인'으로 떠넘김 {sum(bool(re.search('직접|앱|확인|찾아봐', x)) for x in cant)}개")
        two = sum(len(re.findall(r"[.!?](?:\s|$)", x)) == 2 for x in reps)
        print(f"  정확히 두 문장 {two / n:.0%}, 되묻는 대답 {sum('?' in x for x in reps) / n:.0%}, 평균 {sum(map(len, reps)) / n:.0f}자")
        ends = Counter(re.split(r"(?<=[.!?])\s+", x.strip())[-1].split()[-1] for x in reps)
        print("  마지막 말:", ends.most_common(12))


if __name__ == "__main__":
    main()
