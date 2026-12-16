"""판 172: 영어 과제에서 엔진 알림을 영어로(무인 가벼운 꼴, autonomy.py).

- 대화(self.messages)는 한국어 원문 그대로 두고, 모델에 보낼 때(chat._clean) 알려진 [엔진] 알림 꼴만 영어로 바꾼다.
  같은 글은 늘 같은 영어가 되므로 접두 캐시는 깨지지 않는다. 기록(transcript · events)은 원문이다.
- 꼴은 원문 틀(모듈 상수)에서 만든다: {이름} 자리는 아무 글(가장 짧게)로 맞추고, 그 값도 아는 값이면 옮긴다.
- 표에 없는 글은 그대로 둔다(도구 결과 본문 · 사람 말 · 모델 말).
"""

from __future__ import annotations

import re

_PAIRS: list[tuple[str, str]] | None = None
_RX: list[tuple[re.Pattern, str]] | None = None

# 자리 값으로 들어가는 짧은 한국어(까닭 문구 등)
VALUES = {
    "같은 호출을 결과가 같은 채로 {n}번 되풀이해": "the same call was repeated {n} times with the same result, so",
    "생각이 단계 생성 상한에 {n}걸음 연달아 닿아": "thinking hit the per-step output limit {n} steps in a row, so",
    "본문 없이 멈춰": "the model stopped without any text, so",
    "(파이썬은 `{p}`)": " (for Python use `{p}`)",   # SW-59: webnudge.missing_note 의 alt
    "모델 출력이 거듭 깨져": "the model output was garbled repeatedly, so",
    "주어진 시간이 거의 다 되어": "the time budget is almost used up, so",
    "도구 호출이 모두 실패한 단계가 이어짐": "several steps in a row where every tool call failed",
    "똑같은 호출이 거듭 실패함": "the identical call failed again and again",
    "같은 호출을 결과가 같은 채로 되풀이함(결과는 이미 받았다 — 새로 알게 된 것이 없다)":
        "the same call was repeated with the same result (you already have that result — nothing new was learned)",
    "할 일을 말로만 하고 도구를 부르지 않은 채 두 번 멈춤": "twice you described the work in words and stopped without calling a tool",
    "다른 명령인데 같은 오류가 거듭 나옴(같은 계열을 또 돌려도 새로 알 것이 없다)":
        "different commands keep giving the same error (running more of the same kind will not tell you anything new)",
    "생각이 단계 생성 상한에 연달아 닿아 답(도구 호출·글)을 내지 못함":
        "thinking hit the per-step output limit repeatedly and produced no answer (no tool call, no text)",
}


def _pairs() -> list[tuple[str, str]]:
    from . import compact as CP, cutoff as CO, guard as G, hooks as HK, intent as IN, reflect as RF, selfcheck as SC, steer as ST
    from . import unattended as UN, webnudge as WN
    from .chat import DUP_NOTE, NARRATE_NOTE
    return [
        (G.NOTE, "[engine] You made the same call {n} times (no file-changing call in between) and got the same result. Nothing new "
                 "was learned. Do not repeat it; move on to the next thing (fix, a different check, or the final report)."),
        (G.STRONG_NOTE, "[engine] Same call, same result {n} times. One more repeat and the engine removes the tools and takes the "
                        "final report. Write your next reply without tools: the final report of what you did and what is left."),
        (G.EARLY_NOTE, "[engine] Same as the call right before, with the same result (you already have it). Unless there is a reason "
                       "to call it again, take the next step using that result."),
        (G.CHAT_FINAL_PROMPT, "[engine] {why} this turn ends here. No more tool calls. Answer the original request using only the "
                              "results you have. Say what you could not verify; if you do not know, say so. Do not invent calls or "
                              "results you did not see."),
        (RF.CHAT_PROMPT, "[engine] This turn is about to get stuck (reason: {why}). In this reply do not call tools; reflect in text "
                         "only.\nWhat the engine saw (newest first):\n{facts}\nFirst line: one or two sentences on what you will do. "
                         "Then:\n1) What you did so far and what came out (actually read the results above, one or two lines).\n"
                         "2) Why it is stuck: narrow the cause to one. For each hypothesis write one cheap check that tells them apart; "
                         "until you run it, mark it \"guess\". If you do not know what an error code or message means, find that out "
                         "first.\n3) What you do not know yet that you need, and which tool will tell you (read, search, run, web).\n"
                         "4) Two or three different ways forward, one line each.\n5) Is this step needed for the goal? If not, skip it "
                         "and go to the main goal.\n6) The way you choose and its first call. Do not propose the identical call again "
                         "(the engine blocks it).\nEnd with exactly these two lines (the engine reads them):\n금지: <tool name> <shape "
                         "of the call not to repeat>   (one per line, or 금지: 없음)\n다음: <tool name> <gist of the first call's "
                         "arguments>\nAt most 30 lines, in English."),
        (RF.CHAT_GO, "[engine] Reflection done. Continue on the way in 6) (the \"다음:\" line). The identical earlier call and the "
                     "shapes under \"금지:\" are blocked by the engine."),
        (RF.BLOCKED_NOTE, "[engine] After the reflection, the identical call repeated before was not run in this turn (its result "
                          "would be the same). Continue on the other way you wrote in the reflection."),
        (IN.NOTE, "[engine] You described the work in words and ended without calling a tool. Run that first step with a tool now."),
        (UN.HUMAN_NOTE, "\n\n[engine] This looks like a limit only a person can lift ({what}). There is no person in this run. Do not "
                        "try more commands of the same kind; finish another way, or, if the answer format is not fixed, note briefly "
                        "at the end what you could not do and why. {how}"),
        (WN.NOTE_MISSING, "\n\n[engine] The command `{name}` is not in this shell. Use what the environment info lists{alt}."),   # SW-59
        (ST.SECRET_READ_NOTE, "[engine] {paths} is a secret-looking file. The contents of secret-looking files are not read by default. "
                              "For the name and size use `ls -l <file>`; for key names, instead of `sed -E 's/=.*$/=<hidden>/' <file>`, "
                              "ask the person. Read it only if the person clearly says so."),   # SW-59
        (ST.SOFT_NOTE, "\n\n[engine] Output received · exit code 1 — the last condition was false (a [ ] test ending with &&) or "
                       "grep found no match. This may not be a failure. Read the output above and move on (no need to run the same "
                       "command again)."),
        (ST.SAME_ERROR_NOTE, "\n\n[engine] A different command, the same error ({sig}) again (count: {n}). Do not run more commands "
                             "of the same kind; first find out what the error means — `<command> --help` or `man <command>`, errno "
                             "with `python3 -c 'import os; print(os.strerror(N))'`, or search the error text if you have web tools."),
        (HK.STOP_BLOCK, "[hook Stop] A hook blocked finishing:\n{why}\n\nAddress this, then finish. If it is outside the task, "
                        "leave it and say so in the final report."),
        (HK.FEEDBACK, "[engine] Before finishing, the check command `{command}` was run and failed (exit {exit}). End of output:\n"
                      "{output}\n\nIf the task is to fix this failure, fix it and check again. If the task says not to touch it, leave "
                      "it and say so in the final report. Keep the answer format the task asks for."),
        (SC.REVIEW, "[engine] One check before finishing: split the task into its requirements and write, one line each, what "
                    "(command run, test output) verified each one. Verify any unverified requirement now with a small run or a "
                    "temporary test, and fix what is wrong. Delete temporary test files or keep them in a temp folder. When "
                    "everything is verified, write the final report again."),
        (CO.GARBLED_NOTE, "[engine] The previous reply came out as garbled characters and was left out of the context. With what you "
                          "know now, call a tool or write the final answer right away."),
        (CP.NOTE, "\n…(compacted: originally {n} chars. Read it again if you need it)"),
        (CP.NOTE_LINES, "\n…(compacted: originally {n} chars · {lines} lines — only lines 1–{kept} kept. Read it again if you need it)"),   # SW-59 ④
        (DUP_NOTE, "[engine] Identical to an earlier call in this reply, so it was not run again. See the result of that call."),
        (NARRATE_NOTE, "[engine] Say in one sentence what you are doing and what you found, then continue."),
        ("\n\n[엔진] 똑같은 호출이 {n}번 실패했다. 되풀이하지 말고 현재 상태를 확인하거나 다른 방법을 써라.",
         "\n\n[engine] The identical call failed {n} times. Do not repeat it; check the current state or use another way."),
        ("[엔진] 할 일 목록이 도구 {n}번 동안 그대로다(지금 '{doing}' 진행 중). 그 항목을 끝냈으면 todo_write 로 done 으로, 다음 항목을 "
         "in_progress 로 고쳐라 — 사람 화면이 이 목록을 본다.",
         "[engine] The todo list has not changed for {n} tool calls (now in progress: '{doing}'). If that item is done, mark it done "
         "with todo_write and set the next one in_progress."),
        ("[엔진] 사람에게 보이기 전에 할 일 목록을 지금 상태로 맞춰라: {why}. todo_write 로 끝낸 항목은 done, 지금 항목은 in_progress 로 "
         "고치고, 앞 답은 이미 사람에게 갔으니 다시 쓰지 말고 짧게 끝낸다.",
         "[engine] Bring the todo list up to date: {why}. Use todo_write to mark finished items done and the current one "
         "in_progress; do not rewrite your previous answer, finish briefly."),
        ("[엔진] 할 일 목록에 끝나지 않은 항목이 {n}개 있다: {items}. 남은 일을 하라. 이미 끝냈으면 todo_write 로 done 으로 바꾸고, "
         "하지 않기로 했으면 그 까닭을 최종 보고에 적어라.",
         "[engine] {n} items in the todo list are not done: {items}. Do the remaining work. If they are already done, mark them done "
         "with todo_write; if you decided not to do them, say why in the final report."),
        ("[엔진이 붙인 환경 정보 — 과제가 아니다]", "[environment info added by the engine — not part of the task]"),
    ]


def _compile(t: str) -> re.Pattern:
    parts = re.split(r"(\{[a-z_]+\})", t)
    out = []
    seen = set()
    for p in parts:
        m = re.fullmatch(r"\{([a-z_]+)\}", p)
        if m:
            name = m.group(1)
            out.append(f"(?P={name})" if name in seen else f"(?P<{name}>.*?)")
            seen.add(name)
        else:
            out.append(re.escape(p))
    rx = "".join(out)
    if rx.endswith(".*?)"):   # 꼬리 자리: 다음 알림(빈 줄 + [) 앞 또는 글 끝까지
        rx += r"(?=\n\n\[|\Z)"
    return re.compile(rx, re.S)


def _table() -> list[tuple[re.Pattern, str]]:
    global _RX
    if _RX is None:
        _RX = [(_compile(ko), en) for ko, en in _pairs()]
        _RX += [(_compile(ko), en) for ko, en in VALUES.items()]
    return _RX


def _value(v: str) -> str:
    for rx, en in _table()[-len(VALUES):]:
        m = rx.fullmatch(v)
        if m:
            return en.format(**m.groupdict())
    return v


def text(s: str) -> str:
    """알려진 엔진 알림 꼴을 영어로(없으면 그대로)."""
    if not isinstance(s, str) or ("[엔진" not in s and "[hook Stop]" not in s and "(압축:" not in s):
        return s
    for rx, en in _table()[:-len(VALUES)]:
        if rx.search(s) is None:
            continue
        s = rx.sub(lambda m, en=en: en.format(**{k: _value(v) for k, v in m.groupdict().items()}), s)
    return s


def messages(msgs: list[dict]) -> list[dict]:
    """보낼 메시지 사본: user · tool 글의 엔진 알림만 영어로. 원본은 건드리지 않는다."""
    out = []
    for m in msgs:
        c = m.get("content")
        if m.get("role") in ("user", "tool") and isinstance(c, str):
            t = text(c)
            if t is not c:
                m = {**m, "content": t}
        out.append(m)
    return out
