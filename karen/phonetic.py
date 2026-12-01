"""소리 나는 대로 적힌 영어 이름 찾기: '멀록랩' ↔ 'Malloclab', '솔리디티' ↔ 'Solidity'.

모음은 음성 인식마다 흔들리므로(멀록/말록/멜록) 자음 뼈대만 비교한다. 짧은 말은 우연히 겹치기 쉬워 자음 3개부터.
"""
from __future__ import annotations

import re

_LEAD = ["k", "k", "n", "d", "d", "l", "m", "b", "b", "s", "s", "", "j", "j", "j", "k", "d", "b", "h"]
_TAIL = ["", "k", "k", "k", "n", "n", "n", "d", "l", "k", "m", "b", "l", "l", "b", "l", "m", "b", "b", "d", "d", "N",
         "j", "j", "k", "d", "b", "h"]
_ENG = {"b": "b", "p": "b", "v": "b", "f": "b", "d": "d", "t": "d", "k": "k", "g": "k", "q": "k", "l": "l", "r": "l",
        "m": "m", "n": "n", "s": "s", "j": "j", "z": "j", "x": "ks", "h": "h"}


def _squeeze(s: str) -> str:
    return re.sub(r"(.)\1+", r"\1", s)


def hangul(s: str) -> str:
    out = ""
    for ch in s:
        i = ord(ch) - 0xAC00
        if 0 <= i < 11172:
            out += _LEAD[i // 588] + _TAIL[i % 28]
    return _squeeze(out)


def english(s: str) -> str:
    s = s.lower()
    for a, b in (("ck", "k"), ("sh", "s"), ("ch", "j"), ("ph", "f"), ("th", "s"), ("ng", "N"), ("wh", "w")):
        s = s.replace(a, b)
    s = re.sub(r"c(?=[eiy])", "s", s).replace("c", "k")
    return _squeeze("".join(ch if ch == "N" else _ENG.get(ch, "") for ch in s))


def respell(text: str, title: str) -> str:
    """text의 한글 낱말 중 title의 영어 낱말과 소리가 같은 것을 그 영어로 바꾼다. ('멀록 랩'처럼 띄어도 됨)"""
    names = {sk: w for w in re.findall(r"[A-Za-z]{3,}", title or "") if len(sk := english(w)) >= 3}
    if not names:
        return text

    def swap(m: re.Match) -> str:
        return names.get(hangul(m.group()), m.group()) if len(hangul(m.group())) >= 3 else m.group()

    out = re.sub(r"[가-힣]+", swap, text)
    if out != text:
        return out
    words = text.split()
    for i in range(len(words) - 1):  # 띄어 적힌 것: 이웃한 두 낱말을 붙여 봄
        m = re.fullmatch(r"([가-힣]+)(\d*)", words[i + 1])
        if m and re.fullmatch(r"[가-힣]+", words[i]):
            sk = hangul(words[i] + m[1])
            if len(sk) >= 3 and sk in names:
                return " ".join([*words[:i], names[sk] + m[2], *words[i + 2:]])
    return text
