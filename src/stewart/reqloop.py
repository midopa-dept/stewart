"""판 173: 35B-A3B 전용 고리 — 요구 목록 → 실행 → 요구별 근거 → 고침(설계 내부 기록).

엔진이 강제하는 것은 셋뿐이다.
1. 첫 쓰기 · 셸 바꿈 호출 직전에 요구 목록(todo_write 항목 kind = "req")이 있어야 한다(없으면 그 호출을 돌리지 않고 한 번 되돌림).
2. 최종 답 앞에 요구마다 근거가 있어야 한다: done 이고, evidence 에 적은 명령이 이번 차례 장부(run_shell)에 있고,
   마지막 파일 바꿈 뒤에 돌았다(없으면 그 요구를 짚어 되돌림, 차례당 2번).
3. 근거 명령은 실행 꼴만 친다(EVIDENCE_STRICT). 판정은 막는 목록: 보기 명령(ls · cat …)만으로 된 명령이 보기 꼴, 나머지는 실행 꼴.

손잡이 다섯은 기본 0(끔)이다 — 모두 끄면 판 172.1 과 같다. 사람 있는 차례(대화 · 허브)에는 걸지 않는다.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

ENV_PLAN = "STEWART_REQ_PLAN"            # 첫 쓰기 앞 요구 목록 문
ENV_EVIDENCE = "STEWART_REQ_EVIDENCE"    # 최종 답 앞 요구별 근거 문(판 171 gate verify 를 갈음)
ENV_STRICT = "STEWART_EVIDENCE_STRICT"   # 근거 명령을 실행 꼴로 좁힘(0 = 아무 run_shell)
ENV_CHECK = "STEWART_CHECK_DIR"          # 확인 스크립트 자리를 지시에 알림(1 = $TMPDIR/stewart-check, 경로 = 그 자리)
ENV_HINTS = "STEWART_TASK_HINTS"         # 과제 글의 예시 명령 · 기대 출력 꼴 단서를 알림에 싣기

PLAN_MAX = 1          # 요구 목록 문: 차례당 되돌림
EVIDENCE_MAX = 2      # 근거 문: 차례당 되돌림
OPEN_TIME = 0.85      # 시간 예산 이만큼 쓰면 문을 연다
OPEN_STEPS = 3        # 걸음 상한 이만큼 남으면 문을 연다

WRITE_TOOLS = ("write_file", "edit_file", "multi_edit", "notebook_edit")
VIEW_CMDS = frozenset("ls cat head tail wc find echo pwd stat file tree less more which type".split())
NEUTRAL_CMDS = frozenset({"cd", "export", "set", "true"})   # 자리 · 환경만 바꾼다 — 판정에서 건너뛴다(판 173.1: export · set · true 더함)
_SPLIT = re.compile(r"&&|\|\||[;|\n]")
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _flag(name: str, env=None) -> bool:
    v = str((env if env is not None else os.environ).get(name, "0")).strip().lower()
    return v not in ("", "0", "off", "false", "no")


def check_dir(env=None) -> str | None:
    """확인 스크립트 자리. 끔이면 None. 1 이면 $TMPDIR/stewart-check(TMPDIR 이 비면 /tmp/stewart-check), 경로면 그 경로."""
    e = env if env is not None else os.environ
    v = str(e.get(ENV_CHECK, "0")).strip()
    if v.lower() in ("", "0", "off", "false", "no"):
        return None
    if v.lower() in ("1", "on", "true", "yes"):
        tmp = str(e.get("TMPDIR") or "").strip()
        return str(Path(tmp) / "stewart-check") if tmp else "/tmp/stewart-check"
    return v


def settings(env=None) -> dict:
    s = {"plan": _flag(ENV_PLAN, env), "evidence": _flag(ENV_EVIDENCE, env), "strict": _flag(ENV_STRICT, env),
         "check_dir": check_dir(env), "hints": _flag(ENV_HINTS, env)}
    s["any"] = bool(s["plan"] or s["evidence"] or s["strict"] or s["check_dir"] or s["hints"])
    s["kinds"] = bool(s["plan"] or s["evidence"])   # todo_write 가 kind · evidence 칸을 받는가
    return s


def judge(cmd: str) -> str:
    """'exec' | 'view'. 보기 명령(VIEW_CMDS)만 && ; | 로 이은 명령이면 view, 나머지는 모두 exec(과제가 만든 실행 파일 ·
    bash x.sh · make · sqlite3 포함). 앞에 붙인 VAR=값 은 건너뛴다. 빈 명령은 view."""
    for seg in _SPLIT.split(cmd or ""):
        words = seg.strip().split()
        while words and _ASSIGN.match(words[0]):
            words = words[1:]
        if not words or words[0] in NEUTRAL_CMDS or words[0].startswith("#"):   # 주석 줄도 건너뜀(판 173.1)
            continue
        if words[0] not in VIEW_CMDS:   # ./ls 같은 경로 실행은 과제가 만든 실행 파일로 본다(exec)
            return "exec"
    return "view"


def _norm(s: str) -> str:
    return " ".join(str(s or "").split())


def call_cmd(c: dict) -> str:
    try:
        return str(json.loads(c.get("raw_arguments") or "{}").get("command") or "")
    except (ValueError, AttributeError):
        return str((c.get("arguments") or {}).get("command") or "") if isinstance(c.get("arguments"), dict) else ""


def ledger(calls: list[dict]) -> tuple[list[dict], int]:
    """이번 차례 run_shell 장부 [(i, cmd, judge)] 와 마지막 파일 바꿈 자리(-1 = 없음). 엔진이 막은 호출은 뺀다."""
    rows, last_write = [], -1
    for i, c in enumerate(calls):
        if c.get("name") in WRITE_TOOLS and c.get("ok"):
            last_write = i
        elif c.get("name") == "run_shell" and not c.get("denied") and not c.get("parse_error") and not c.get("req_hold"):
            cmd = call_cmd(c)
            rows.append({"i": i, "cmd": _norm(cmd), "judge": judge(cmd)})
    return rows, last_write


def reqs(todos: list) -> list[dict]:
    """요구 항목. kind 를 하나라도 적었으면 kind = req 만, 아무도 안 적었으면 목록 전체를 요구로 본다(느슨하게)."""
    todos = [t for t in (todos or []) if isinstance(t, dict)]
    if any(t.get("kind") for t in todos):
        return [t for t in todos if t.get("kind") == "req"]
    return todos


def has_evidence(item: dict, rows: list[dict], last_write: int, strict: bool) -> bool:
    if item.get("status") != "done":
        return False
    ev = _norm(item.get("evidence") or "")
    if len(ev) < 2:
        return False
    for r in rows:
        if r["i"] <= last_write:
            continue
        if not (ev in r["cmd"] or (len(r["cmd"]) >= 2 and r["cmd"] in ev)):
            continue
        if strict and r["judge"] != "exec":
            continue
        return True
    return False


def status(todos: list, calls: list[dict], strict: bool) -> dict:
    """요구 장부: total · with_evidence · without · open(아직 done 아님) · missing(이름, 근거 없는 것)."""
    rq = reqs(todos)
    rows, lw = ledger(calls)
    ok = [t for t in rq if has_evidence(t, rows, lw, strict)]
    bad = [t for t in rq if t not in ok]
    return {"total": len(rq), "with_evidence": len(ok), "without": len(bad),
            "open": sum(1 for t in rq if t.get("status") != "done"),
            "missing": [str(t.get("content") or "")[:80] for t in bad]}


# ---- 과제 글 단서(정규식, 엔진 몫) ----
_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
_DOLLAR = re.compile(r"^\s*\$ (.+)$", re.M)
_INLINE = re.compile(r"`([^`\n]{3,120})`")
_SENT = re.compile(r"[^.\n!?。]*\b(?:should|must|expected|exactly|output|print|prints|return|returns)\b[^.\n!?。]*[.!?。]?"
                   r"|[^.\n。]*(?:해야|출력|반환|돌려|기대)[^.\n。]*[.。]?", re.I)
HINT_MAX = 900


def hints(task: str) -> list[str]:
    """과제 글의 예시 명령 · 기대 출력 꼴 단서(코드 블록 · `$ ` 줄 · 인라인 코드 · must/should 문장). 모델에 그대로 옮긴다."""
    t = task or ""
    out: list[str] = []

    def add(s: str) -> None:
        s = " ".join(s.split())[:200]
        if s and s not in out:
            out.append(s)
    for b in _FENCE.findall(t)[:3]:
        for ln in [x for x in b.splitlines() if x.strip()][:5]:
            add(ln)
    for m in _DOLLAR.findall(t)[:5]:
        add("$ " + m)
    for m in _INLINE.findall(t):
        if ("/" in m or " " in m or "." in m) and len(out) < 16:
            add("`" + m + "`")
    for m in _SENT.findall(t)[:6]:
        if len(m.strip()) >= 12:
            add(m.strip())
    res, n = [], 0
    for s in out:
        if n + len(s) > HINT_MAX:
            break
        res.append(s)
        n += len(s)
    return res


# ---- 알림(과제 말로) ----
SYSTEM_LINE = {
    "ko": "요구 목록: 파일을 바꾸기 전에 todo_write 로 과제가 요구하는 결과를 kind: \"req\" 항목으로 적는다(확인할 수 있게 구체적으로, "
          "작업 단계는 kind: \"step\"). 요구를 done 으로 바꿀 때 evidence 에 그것을 확인한 실행 명령(시험 · 프로그램 실행 · 출력 대조)을 적는다.",
    "en": "Requirement list: before changing files, record what the task requires as todo_write items with kind: \"req\" (concrete and "
          "checkable; work steps use kind: \"step\"). When you mark a requirement done, put the command that verified it (a test, a "
          "program run, an output comparison) in evidence.",
}
PLAN_NOTE = {
    "ko": "[엔진] 파일을 바꾸기 전에 과제의 요구 목록부터 적는다. 이 호출은 돌리지 않았다.\n"
          "todo_write 항목마다 kind 를 단다: \"req\" = 과제가 요구하는 결과(예: 어느 파일에 무엇, 어떤 명령이 무엇을 낸다 — 확인할 수 있게), "
          "\"step\" = 작업 단계. 요구가 답 하나뿐이면 req 하나로 적는다. 적은 뒤 방금 호출을 다시 부른다.",
    "en": "[engine] Write the task's requirement list before changing files. This call was not run.\n"
          "Give each todo_write item a kind: \"req\" = a result the task requires (e.g. what goes in which file, what a command must "
          "print — checkable), \"step\" = a work step. If the task needs only an answer, write one req. Then call it again.",
}
EVIDENCE_NOTE = {
    "ko": "[엔진] 끝내기 전에 요구마다 실행으로 확인한 근거가 필요하다. 근거 없는 요구:\n{items}\n"
          "마지막 파일 바꿈 뒤에 확인 명령(시험 · 프로그램 실행 · 출력 대조{strict})을 돌리고, todo_write 로 그 요구를 done 으로 바꾸며 "
          "evidence 에 돌린 명령을 그대로 적는다. 확인이 실패하면 고친 뒤 다시 돌린다.",
    "en": "[engine] Before finishing, every requirement needs evidence from a command you ran. Requirements without evidence:\n{items}\n"
          "After your last file change, run a check (a test, a program run, an output comparison{strict}), then use todo_write to "
          "mark that requirement done with the exact command in evidence. If the check fails, fix and run it again.",
}
STRICT_ADD = {"ko": "; ls · cat 같은 보기 명령은 근거가 아니다", "en": "; viewing commands such as ls or cat do not count"}
CHECK_NOTE = {
    "ko": "작업 폴더에 시험이 없으면 작업 폴더 밖 {dir}/ 에 요구별 작은 확인 스크립트(check_<번호>.py 또는 .sh, assert 몇 줄, "
          "기대값은 과제 글에서 그대로 옮긴다)를 쓰고 돌린다. 작업 폴더에는 남기지 않는다.",
    "en": "If the work folder has no tests, write a small check script per requirement outside it in {dir}/ (check_<n>.py or .sh, "
          "a few asserts, expected values copied from the task text) and run it. Do not leave them in the work folder.",
}
HINTS_HEAD = {"ko": "과제 글의 단서(그대로 확인에 쓴다):", "en": "Cues from the task text (use them as-is when checking):"}


def _k(lang: str) -> str:
    return "en" if lang == "en" else "ko"


def extra(s: dict, lang: str, task: str = "") -> str:
    """알림 끝에 붙는 확인 자리 · 과제 단서(손잡이가 켜진 것만)."""
    k, parts = _k(lang), []
    if s.get("check_dir"):
        parts.append(CHECK_NOTE[k].format(dir=s["check_dir"]))
    if s.get("hints"):
        h = hints(task)
        if h:
            parts.append(HINTS_HEAD[k] + "\n" + "\n".join("- " + x for x in h))
    return ("\n\n" + "\n\n".join(parts)) if parts else ""


def plan_note(s: dict, lang: str, task: str = "") -> str:
    return PLAN_NOTE[_k(lang)] + extra(s, lang, task)


def evidence_note(s: dict, lang: str, missing: list[str], task: str = "", with_extra: bool = True) -> str:
    k = _k(lang)
    items = "\n".join(f"- {m}" for m in missing[:8]) or "-"
    body = EVIDENCE_NOTE[k].format(items=items, strict=STRICT_ADD[k] if s.get("strict") else "")
    return body + (extra(s, lang, task) if with_extra else "")


def todo_def(d: dict, lang: str) -> dict:
    """todo_write 정의에 kind · evidence 칸을 더한 사본(손잡이가 켜진 때만 부른다 — 끄면 정의 바이트 그대로)."""
    en = _k(lang) == "en"
    f = d["function"]
    params = json.loads(json.dumps(f["parameters"]))
    item = params["properties"]["items"]["items"]
    item["properties"]["kind"] = {"type": "string", "enum": ["req", "step"],
                                  "description": "req = a result the task requires, step = a work step" if en
                                  else "req = 과제가 요구하는 결과, step = 작업 단계"}
    item["properties"]["evidence"] = {"type": "string",
                                      "description": "for a done req: the command you ran that verified it" if en
                                      else "done 인 req: 그것을 확인한 실행 명령"}
    return {**d, "function": {**f, "parameters": params}}


def check_files(path: str | None) -> int | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_dir():
        return 0
    try:
        return sum(1 for x in p.rglob("*") if x.is_file())
    except OSError:
        return None
