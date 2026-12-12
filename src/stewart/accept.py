"""판 179 P3: 끝내기 앞 조건 대조(설계 내부 기록 3절).

개발 과제 하나에서 끝 문은 `cat` 한 번을 근거로 받았다. 과제 글은 길이 · 시작 글 · 끝 글 · 글자 꼴을 정했는데
쓴 줄은 길이부터 맞지 않았다. 명령의 꼴로는 약한 근거를 가를 수 없어, 과제 글에서 기계로 뽑을 수 있는 조건만 뽑고
엔진이 출력 파일을 직접 읽어 대조한다(명령은 돌리지 않는다).

STEWART_ACCEPT_CHECK(무인 기본 켬, 사람 있는 차례 끔): 맞지 않는 조건이 있으면 차례당 ACCEPT_MAX 번 모델에게 되돌린다.
뽑는 조건: 출력 경로, 정확한 길이, 시작 · 끝 글, 글자 꼴(대문자+숫자 · 숫자 · 소문자 · 16진), 정확한 줄 수, JSON.
줄 조건(길이 · 시작 · 끝 · 글자 꼴)은 한 줄이라도 모두 맞으면 통과다(줄 전체 또는 `KEY=` 뒤 값). 못 뽑으면 아무것도 하지 않는다.

판 182 ①(STEWART_ACCEPT_WHOLE, 기본 켬): 줄 **전체**가 조건을 모두 맞춰야 통과다. 개발 과제 하나에서 맞는 값을 찾고도
`KEY=값` 꼴로 써서 졌는데, 판 179 는 `=` 뒤 값이 맞는다고 통과시켰다(내부 설계).
줄 전체가 맞는 줄이 없으면 줄 안에서 조건에 맞는 값(`=` · `:` 뒤, 낱말, 글자 꼴 덩어리, 시작…끝)을 찾아,
있으면 앞뒤 덧붙임을 짚어 되돌린다(사유 wrap). 없으면 판 179 알림 그대로. =0 이면 판 179 – 181 판정.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

ENV = "STEWART_ACCEPT_CHECK"
ENV_WHOLE = "STEWART_ACCEPT_WHOLE"   # 판 182 ①
ACCEPT_MAX = 1
READ_MAX = 1_000_000

_PATH = r"((?:/|\./)?[\w.\-/]*\w\.\w{1,8}|/[\w.\-/]+)"
_PATH_RX = [
    re.compile(r"(?:to|into|in|as)\s+(?:the\s+)?(?:file|path)\s*[:=]?\s*`?" + _PATH, re.I),
    re.compile(r"(?:write|save|output|store|put)\b[^.\n]{0,80}?\b(?:to|into|in|as)\s+`?" + _PATH, re.I),
    re.compile(r"`?" + _PATH + r"`?\s*(?:에|으로|로)\s*(?:써|쓰|저장|남겨|적어)"),
]
_LEN_RX = [re.compile(r"exactly\s+(\d{1,4})\s+(?:characters|chars|letters)", re.I),
           re.compile(r"(\d{1,4})\s+characters?\s+long", re.I),
           re.compile(r"(?:정확히|길이(?:는|가)?)\s*(\d{1,4})\s*자")]
_START_RX = [re.compile(r"starts?\s+with\s+[\"'`“]([^\"'`”\n]{1,40})[\"'`”]", re.I),
             re.compile(r"[\"'`“]([^\"'`”\n]{1,40})[\"'`”]\s*(?:로|으로)\s*시작")]
_END_RX = [re.compile(r"ends?\s+with\s+[\"'`“]([^\"'`”\n]{1,40})[\"'`”]", re.I),
           re.compile(r"[\"'`“]([^\"'`”\n]{1,40})[\"'`”]\s*(?:로|으로)\s*끝")]
_CHARSET = [
    (re.compile(r"only\s+(?:contains?\s+)?uppercase\s+letters\s+and\s+(?:digits|numbers)|contains\s+only\s+uppercase\s+letters\s+and\s+(?:digits|numbers)|대문자(?:와|와\s*|\s*·\s*)숫자", re.I),
     "upper_digits", re.compile(r"^[A-Z0-9]+$")),
    (re.compile(r"only\s+(?:contains?\s+)?lowercase\s+letters\s+and\s+(?:digits|numbers)|contains\s+only\s+lowercase\s+letters\s+and\s+(?:digits|numbers)", re.I),
     "lower_digits", re.compile(r"^[a-z0-9]+$")),
    (re.compile(r"(?:only|contains\s+only)\s+(?:digits|numbers)|숫자만", re.I), "digits", re.compile(r"^[0-9]+$")),
    (re.compile(r"(?:only|contains\s+only)\s+hex(?:adecimal)?\s+(?:digits|characters)", re.I), "hex", re.compile(r"^[0-9a-fA-F]+$")),
]
_LINES_RX = [re.compile(r"exactly\s+(\d{1,5})\s+lines", re.I), re.compile(r"정확히\s*(\d{1,5})\s*줄")]
_JSON_RX = re.compile(r"valid\s+json|올바른\s*json", re.I)

NOTE = {
    "ko": ("[엔진] 과제 글의 조건과 {path} 가 맞지 않는다: {fails}. 조건에 맞게 고치고 그 파일로 확인하라. "
           "엔진의 조건 읽기가 틀렸으면 그대로 끝내도 된다."),
    "en": ("[engine] {path} does not meet the conditions in the task text: {fails}. Fix it to meet them and check the file. "
           "If the engine misread a condition, you may finish as is."),
}


def on(unattended: bool, env=None) -> bool:
    if not unattended:
        return False
    v = str((os.environ if env is None else env).get(ENV, "")).strip().lower()
    return v not in ("0", "off", "false", "no")


def whole_on(env=None) -> bool:
    """판 182 ①: 줄 전체 판정. 기본 켬, 0 · off 면 판 179 판정(`=` 뒤 값도 통과)."""
    v = str((os.environ if env is None else env).get(ENV_WHOLE, "")).strip().lower()
    return v not in ("0", "off", "false", "no")


def _first(rxs, text):
    for rx in rxs:
        m = rx.search(text)
        if m:
            return m.group(1)
    return None


def conditions(task: str) -> dict:
    """과제 글에서 뽑은 조건. 경로가 없으면 {}(대조할 파일이 없다)."""
    t = task or ""
    path = _first(_PATH_RX, t)
    if not path:
        return {}
    path = path.rstrip(".,:;)`'\"")
    c: dict = {"path": path}
    v = _first(_LEN_RX, t)
    if v:
        c["length"] = int(v)
    v = _first(_START_RX, t)
    if v:
        c["starts"] = v
    v = _first(_END_RX, t)
    if v:
        c["ends"] = v
    for rx, name, _ in _CHARSET:
        if rx.search(t):
            c["charset"] = name
            break
    v = _first(_LINES_RX, t)
    if v:
        c["lines"] = int(v)
    if _JSON_RX.search(t) or path.lower().endswith(".json"):
        c["json"] = True
    return c if len(c) > 1 else {}


def _line_ok(s: str, c: dict) -> dict:
    out = {}
    if "length" in c:
        out["length"] = len(s) == c["length"]
    if "starts" in c:
        out["starts"] = s.startswith(c["starts"])
    if "ends" in c:
        out["ends"] = s.endswith(c["ends"])
    if "charset" in c:
        rx = next(r for _, n, r in _CHARSET if n == c["charset"])
        out["charset"] = bool(rx.match(s))
    return out


LINE_KEYS = ("length", "starts", "ends", "charset")
CS_CLASS = {"upper_digits": "A-Z0-9", "lower_digits": "a-z0-9", "digits": "0-9", "hex": "0-9a-fA-F"}
_TOKEN_SPLIT = re.compile(r"[\s\"'`“”‘’,;()\[\]{}<>=:]+")


def _wrap_cands(ln: str, c: dict) -> list[str]:
    """판 182 ①: 줄 안에서 값 후보(줄 순서). `=` · `:` 뒤, 낱말, 글자 꼴 덩어리, 시작…끝(길이를 알면 그 길이로도)."""
    out: list[str] = []
    for sep in ("=", ":"):
        if sep in ln:
            out.append(ln.split(sep, 1)[1].strip())
    out += [t for t in _TOKEN_SPLIT.split(ln) if t]
    if c.get("charset") in CS_CLASS:
        out += re.findall(f"[{CS_CLASS[c['charset']]}]+", ln)
    st, en = c.get("starts"), c.get("ends")
    if st:
        i = ln.find(st)
        while i >= 0:
            if "length" in c:
                out.append(ln[i:i + c["length"]])
            if en:
                j = ln.find(en, i + len(st))
                if j >= 0:
                    out.append(ln[i:j + len(en)])
            i = ln.find(st, i + 1)
    return out


def find_wrap(lines: list[str], c: dict) -> dict | None:
    """줄 전체가 맞는 줄이 없을 때: 조건을 모두 맞추는 값이 든 첫 줄 {line, value, pre, post}."""
    for ln in lines:
        s = ln.strip()
        for v in _wrap_cands(s, c):
            if v and v != s and all(_line_ok(v, c).values()):
                k = s.find(v)
                return {"line": s, "value": v, "pre": s[:k], "post": s[k + len(v):]}
    return None


def _mask(v: str) -> str:
    return v if len(v) <= 20 else v[:12] + "…" + v[-6:]


def _cut(t: str, n: int = 30, left: bool = False) -> str:
    return t if len(t) <= n else ("…" + t[-n:] if left else t[:n] + "…")


def check(c: dict, workdir) -> dict:
    """{cond: "ok" | "fail" | "unchecked"} 와 어긋남 설명. 파일이 없거나 읽을 수 없으면 path 가 fail."""
    p = Path(c["path"]).expanduser()
    p = p if p.is_absolute() else Path(workdir) / p
    res: dict = {}
    why: list = []
    try:
        with open(p, encoding="utf-8", errors="replace") as fh:
            text = fh.read(READ_MAX)
    except OSError:
        return {"result": {"path": "fail"}, "why": [("path", "no file")]}
    if not text.strip():
        return {"result": {"path": "fail"}, "why": [("path", "empty")]}
    res["path"] = "ok"
    lines = [ln.rstrip("\r") for ln in text.splitlines() if ln.strip()]
    keys = [k for k in LINE_KEYS if k in c]
    if keys and whole_on():   # 판 182 ①: 줄 전체만 통과
        if any(all(_line_ok(ln.strip(), c).values()) for ln in lines):
            for k in keys:
                res[k] = "ok"
            keys = []
        else:
            w = find_wrap(lines, c)
            if w:
                for k in keys:
                    res[k] = "ok"
                res["wrap"] = "fail"
                why.append(("wrap", w))
                keys = []
    if keys:
        best = None
        for ln in lines:
            for cand in ([ln, ln.split("=", 1)[1]] if "=" in ln else [ln]):
                r = _line_ok(cand.strip(), c)
                if all(r.values()):
                    best = r
                    break
            if best:
                break
        if best:
            for k in keys:
                res[k] = "ok"
        else:
            first = lines[0] if lines else ""
            val = first.split("=", 1)[1].strip() if "=" in first else None
            for k in keys:
                anyok = any(_line_ok(x.strip(), c)[k] for ln in lines for x in ([ln, ln.split("=", 1)[1]] if "=" in ln else [ln]))
                res[k] = "fail"
                if k == "length":
                    why.append((k, f"{len(first)}" + (f"/{len(val)}" if val is not None else "")))
                else:
                    why.append((k, "some line" if anyok else "none"))
    if "lines" in c:
        res["lines"] = "ok" if len(lines) == c["lines"] else "fail"
        if res["lines"] == "fail":
            why.append(("lines", str(len(lines))))
    if c.get("json"):
        try:
            json.loads(text)
            res["json"] = "ok"
        except ValueError:
            res["json"] = "fail"
            why.append(("json", "invalid"))
    return {"result": res, "why": why}


CS_NAME = {"upper_digits": ("uppercase letters and digits", "대문자와 숫자"), "lower_digits": ("lowercase letters and digits", "소문자와 숫자"),
           "digits": ("digits", "숫자"), "hex": ("hex digits", "16진 글자")}


def _desc(k: str, c: dict, got: str, lang: str) -> str:
    en = lang == "en"
    some = ("some line meets it, but no line meets all conditions" if en else "이것만 맞는 줄은 있으나 모두 맞는 줄은 없음")
    none = ("no line meets it" if en else "맞는 줄 없음")
    if k == "length":
        return (f"'exactly {c['length']} characters' — first line is {got} chars (whole line/value after '=')" if en
                else f"'정확히 {c['length']}자' — 첫 줄 {got}자(줄 전체/'=' 뒤 값)")
    if k in ("starts", "ends", "charset"):
        what = {"starts": (f"starts with {c.get('starts')}", f"{c.get('starts')} 로 시작"),
                "ends": (f"ends with {c.get('ends')}", f"{c.get('ends')} 로 끝"),
                "charset": (f"only {CS_NAME.get(c.get('charset'), ('', ''))[0]}", f"{CS_NAME.get(c.get('charset'), ('', ''))[1]}만")}[k]
        return f"'{what[0 if en else 1]}' — {some if got == 'some line' else none}"
    if k == "lines":
        return f"'exactly {c['lines']} lines' — {got} lines" if en else f"'정확히 {c['lines']}줄' — {got}줄"
    if k == "json":
        return "'valid JSON' — does not parse" if en else "'올바른 JSON' — 읽히지 않음"
    return "file missing or empty" if en else "파일이 없거나 비었음"


WRAP_NOTE = {
    "ko": ("[엔진] {path} 의 줄 `{line}` 는 그 안의 `{value}` 만 과제 조건({conds})에 맞는다. 줄 전체가 조건 꼴이어야 하면 "
           "{cut} 떼고 다시 확인하라. 과제가 그 꼴 그대로를 원하면 그대로 끝내도 된다."),
    "en": ("[engine] In {path}, the line `{line}` meets the task conditions ({conds}) only through `{value}` inside it. If each line must "
           "itself meet them, remove {cut} and check again. If the task wants that exact form, you may finish as is."),
}


def _conds_text(c: dict, lang: str) -> str:
    en = lang == "en"
    out = []
    if "length" in c:
        out.append(f"exactly {c['length']} characters" if en else f"정확히 {c['length']}자")
    if "starts" in c:
        out.append(f"starts with {c['starts']}" if en else f"{c['starts']} 로 시작")
    if "ends" in c:
        out.append(f"ends with {c['ends']}" if en else f"{c['ends']} 로 끝")
    if "charset" in c:
        nm = CS_NAME.get(c["charset"], ("", ""))
        out.append(f"only {nm[0]}" if en else f"{nm[1]}만")
    return (", " if en else " · ").join(out)


def _wrap_note(c: dict, w: dict, lang: str) -> str:
    en = lang == "en"
    pre, post = _cut(w["pre"], left=True), _cut(w["post"])
    cuts = [f"`{x}`" for x in (pre, post) if x]
    if en:
        cut = ("the leading " + cuts[0] if w["pre"] and not w["post"] else "the trailing " + cuts[0] if w["post"] and not w["pre"]
               else " and ".join(cuts))
    else:
        cut = ("앞 " + cuts[0] if w["pre"] and not w["post"] else "뒤 " + cuts[0] if w["post"] and not w["pre"]
               else "앞 " + cuts[0] + " · 뒤 " + cuts[1]) + " 를"
    line = pre + _mask(w["value"]) + post
    return WRAP_NOTE[lang].format(path=c["path"], line=line, value=_mask(w["value"]), conds=_conds_text(c, lang), cut=cut)


def note(c: dict, chk: dict, lang: str) -> str:
    lang = "en" if lang == "en" else "ko"
    w = next((g for k, g in chk["why"] if k == "wrap"), None)
    if w is not None and chk["result"].get("path") != "fail":   # 판 182 ①
        return _wrap_note(c, w, lang)
    fails = "; ".join(_desc(k, c, g, lang) for k, g in chk["why"]) or ("file missing or empty" if lang == "en" else "파일이 없거나 비었음")
    if chk["result"].get("path") == "fail":
        fails = "file missing or empty" if lang == "en" else "파일이 없거나 비었음"
    return NOTE[lang].format(path=c["path"], fails=fails)


def failed(chk: dict) -> bool:
    return any(v == "fail" for v in chk["result"].values())
