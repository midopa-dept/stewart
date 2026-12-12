"""판 179 P4: 찾고도 고치지 않음 — 읽기만 이어지면 한 번 "찾은 것으로 지금 고치고 확인하라"(내부 설계 4절).

Q4E9b 과제 8 은 4–7걸음에 고칠 곳을 다 찾고도 8–15걸음을 grep 만 하다 시간 상한에 닿았다.
Q4 dev16 16실행에서 읽기만 한 걸음이 6 이상 이어진 실행은 4개(넷 다 실패), 통과 실행의 최대는 5였다(dev 에서 고른 문턱).

STEWART_ACT_NUDGE(무인 기본 켬, 사람 있는 차례 끔): 걸음의 모든 호출이 읽기(읽기 도구 · 쓰기 꼴 없는 run_shell)면 셈을 하나 올리고,
파일 바꿈이나 쓰기 꼴 셸이 있으면 0 으로 되돌린다. 할 일 도구만 쓴 걸음은 셈을 건드리지 않는다.
셈이 ACT_AFTER 에 닿으면 차례당 한 번 알린다. 바로 앞 TODO_GAP 걸음 안에 할 일 알림(todo_nudge · todo_final_nudge)이 나갔으면 미룬다.
"""

from __future__ import annotations

import json
import os
import re

ENV = "STEWART_ACT_NUDGE"
ACT_AFTER = 6
TODO_GAP = 2
READS = frozenset({"read_file", "list_dir", "search", "glob", "shell_output", "view_image", "doc_search", "peek"})
NEUTRAL = frozenset({"todo_write", "todo_read"})
WRITE_RX = re.compile(r"(^|[^0-9&2<])>(?!&)|\btee\b|\bsed\s+(-\w*\s+)*-i|\bperl\s+(-\w*\s+)*-\w*i|\bmv\s|\bcp\s|\brm\s|\bln\s|"
                      r"\bgit\s+(commit|filter-|rebase|reset|checkout|switch|add|rm|mv|apply|am|stash|merge|cherry-pick|push)|"
                      r"\bpatch\b|\bchmod\b|\bchown\b|\bmkdir\b|\btouch\b|\bunzip\b|\btar\s+-?\w*x|\bpip\s+install|\bapt(-get)?\s+install|"
                      r"\bnpm\s+(i|install)\b|\bmake\b|\bdd\s+[^|;&]*\bof=|\btruncate\b|\binstall\s")

NOTE = {
    "ko": ("[엔진] 파일을 바꾸지 않고 읽기만 {n}걸음째다. 고칠 곳을 이미 찾았으면 찾은 것으로 지금 고치고 확인하라. "
           "아직 못 찾았으면 무엇이 빠졌는지 한 줄로 적고 이어 가라."),
    "en": ("[engine] {n} steps in a row only read and changed nothing. If you have already found what to change, change it now "
           "with what you found and check it. If not, say in one line what is still missing, then continue."),
}


def on(unattended: bool, env=None) -> bool:
    if not unattended:
        return False
    v = str((os.environ if env is None else env).get(ENV, "")).strip().lower()
    return v not in ("0", "off", "false", "no")


def _cmd(c: dict) -> str:
    a = c.get("args")
    if isinstance(a, dict):
        return str(a.get("command") or "")
    try:
        return str(json.loads(c.get("raw_arguments") or "{}").get("command") or "")
    except (ValueError, AttributeError):
        return ""


def kind(calls: list) -> str:
    """걸음의 꼴: read(모두 읽기) · write(바꿈이 하나라도) · neutral(할 일 도구만 · 호출 없음)."""
    cs = [c for c in calls or [] if isinstance(c, dict) and c.get("name") not in NEUTRAL]
    if not cs:
        return "neutral"
    for c in cs:
        n = c.get("name")
        if n in READS:
            continue
        if n == "run_shell" and not WRITE_RX.search(_cmd(c)):
            continue
        return "write"
    return "read"


class ReadStreak:
    def __init__(self, on: bool, lang: str = "ko"):
        self.on = bool(on)
        self.lang = "en" if lang == "en" else "ko"
        self.n = 0
        self.fired = False
        self.count = 0

    def new_turn(self) -> None:
        self.n, self.fired = 0, False

    def step(self, calls: list, todo_gap: int | None) -> str | None:
        """걸음 끝: 알릴 말(없으면 None). todo_gap = 마지막 할 일 알림에서 지난 걸음 수(없으면 None)."""
        if not self.on:
            return None
        k = kind(calls)
        if k == "write":
            self.n = 0
            return None
        if k == "read":
            self.n += 1
        if self.fired or self.n < ACT_AFTER:
            return None
        if todo_gap is not None and todo_gap <= TODO_GAP:
            return None
        self.fired = True
        self.count += 1
        return NOTE[self.lang].format(n=self.n)

    def summary(self) -> int | None:
        return self.count if self.on and self.count else None
