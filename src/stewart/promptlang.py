"""판 169 가5: 지시문·도구 설명 언어 — 전역 한 칸 `prompt_lang = "ko" | "en"`(backends 표 맨 위, 기본 ko). STEWART_PROMPT_LANG 이 이긴다.

- 프로필·등급과 무관하다(같은 프로필을 두 언어로). 한국어 원문이 정본이고, 영어는 prompt_en.py 의 표로 옮긴다.
- 지시문은 줄 단위로 옮긴다: 절 빼기(promptparts)·역할 글 줄이기가 한국어 원문에 먼저 걸리고, 남은 줄을 바꾼다.
  표에 없는 줄(기억 글·스킬 색인·작업 폴더 규칙 파일처럼 그때그때 붙는 자료)은 그대로 둔다.
- 도구 설명은 description 글 단위로 옮긴다. 이름·인자·enum·필수 칸은 건드리지 않는다(시험이 본다).
- "사람에게는 한국어로 답한다" 줄은 두 판 모두 지시문 끝에 남는다.
- 대화 도중 엔진이 붙이는 [엔진] 알림·넛지는 이 판에서는 한국어 그대로다.
"""

from __future__ import annotations

import copy
import re

ENV = "STEWART_PROMPT_LANG"
CHOICES = ("ko", "en")

# 엔진·대화가 지시문 끝에 붙이는 고정 줄(프로필 밖) — 원문은 각 모듈의 글과 같다
EXTRA_LINES = {
    "최종 보고(사람이 읽는 글)는 반드시 한국어로 쓴다. 코드·파일 이름·명령은 원문 그대로 둔다.":
        "Always write the final report (the text a person reads) in Korean. Keep code, file names and commands as they are.",
    "사람에게 하는 말은 한국어로 쓴다. 코드·파일 이름·명령은 원문 그대로 둔다.":
        "Write everything you say to the person in Korean. Keep code, file names and commands as they are.",
    "최종 답은 도구 호출 없이 아래 JSON 스키마에 맞는 JSON 하나만 출력한다(설명 문장 없이).":
        "For the final answer, output only one JSON value that fits the JSON schema below, without tool calls (no explanatory sentences).",
}


def _templates():
    from .chat import OFF_TOOLS_NOTE
    off_en = ("Tools that are off (the person turns them on with the tool chips at the top of the hub): {names}. If you need one, "
              "do not work around it with other tools; ask the person to turn it on. When a chip changes, the engine tells you in the "
              "conversation with an [엔진] line — that line is newer than this list.")
    pat = re.escape(OFF_TOOLS_NOTE).replace(re.escape("{names}"), "(?P<names>.+?)")
    code_pat = r"(?P<why>.+)\(run_code 없음\)\. 계산·그래프를 부탁받으면 그렇다고 말하고 손으로 계산하거나 표로 답한다\."
    code_en = ("{why} (no run_code). If asked for calculations or charts, say so and calculate by hand or answer with a table.")
    return [(re.compile("^" + pat + "$"), off_en), (re.compile("^" + code_pat + "$"), code_en)]


def lang(path=None, env=None) -> str:
    from .config import top_choice
    return top_choice("prompt_lang", CHOICES, "ko", ENV, path=path, env=env)


def line(ln: str) -> str:
    """한 줄(앞 들여쓰기 포함)을 영어로. 표에 없으면 그대로."""
    from .prompt_en import LINES
    if ln in LINES:
        return LINES[ln]
    if ln in EXTRA_LINES:
        return EXTRA_LINES[ln]
    from .unattended import EN as _UN   # 판 170: 무인 실행 지시문 줄
    if ln in _UN:
        return _UN[ln]
    for rx, fmt in _templates():
        m = rx.match(ln)
        if m:
            return fmt.format(**m.groupdict())
    return ln


def system(text: str) -> str:
    return "\n".join(line(ln) for ln in (text or "").split("\n"))


def desc(s: str) -> str:
    from .prompt_en import DESCS
    return DESCS.get(s, s)


def _walk(o):
    if isinstance(o, dict):
        return {k: (desc(v) if k == "description" and isinstance(v, str) else _walk(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [_walk(x) for x in o]
    return o


def defs(tool_defs: list) -> list:
    """도구 정의 목록의 description 만 영어로(새 목록)."""
    return [_walk(copy.deepcopy(d)) for d in tool_defs or []]


def missing(text: str = "", tool_defs=None) -> dict:
    """옮기지 못한(표에 없는) 한글 줄·설명 — 시험·화면용."""
    from .prompt_en import DESCS
    hang = re.compile(r"[가-힣]")
    from .prompt_en import LINES
    lines = [ln for ln in (text or "").split("\n") if hang.search(ln) and ln not in LINES and line(ln) == ln]
    ds = []

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "description" and isinstance(v, str):
                    if hang.search(v) and v not in DESCS:
                        ds.append(v)
                else:
                    walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)
    walk(tool_defs or [])
    return {"lines": lines, "descs": ds}
