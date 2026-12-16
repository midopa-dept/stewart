"""판 171: 사람 없는 차례(chat --once · run)의 장기 실행 기본값 — 생각을 버리지 않고, 잘린 쓰기를 살리고, 확인한 뒤 끝낸다.

무인 실행(unattended.py, 판 170)에 더하는 것. 손잡이는 모두 기본 켬이고 0 이면 판 170.2 그대로다.

| 손잡이 | 환경 변수 | 하는 일 |
|---|---|---|
| 생각 잇기 | STEWART_KEEP_THOUGHT | 생각 되풀이 끊개는 같은 글(exact)과 가까운 되풀이(near)를 끊는다(판 177; STEWART_THINK_REPEAT_NEAR=0 이면 판 171 꼴 exact 만). |
|  |  | 끊으면 그때까지의 생각(되풀이 문단은 한 번만)을 [엔진] 알림으로 대화에 넣고 생각 켠 채 이어 가게 한다. "생각 끄고 다시"는 없다. |
|  |  | 끊기는 걸음당 REPEAT_CONT_MAX 번(STEWART_THINK_REPEAT_CONT), 그 뒤로는 그 걸음에서 끊지 않는다. |
|  |  | 생각만 하다 상한에 닿거나(빈 잘림) 생각만 내고 멈추면, 받은 생각을 넣고 생각 켠 채 한 번 잇는다. 그래도 비면 마지막 길로 생각 끔(받은 생각은 대화에 남아 있다). |
| 가벼운 지시문 | STEWART_UNATTENDED_LEAN | chat --once(작업자 꼴 · 허브 메인 꼴 밖)는 프로필 지시문 대신 짧은 자율 지시문(LEAN_SYSTEM)과 핵심 도구(LEAN_TOOLS)만 싣는다. |
|  |  | 스킬 색인 · 기억 · 에이전트 · forge · 자리 힌트 · 꺼진 도구 줄은 싣지 않는다. 프로필 lean = false 면 끔. |
| 과제 말 | STEWART_TASK_LANG | auto(기본) = 가벼운 지시문일 때 과제 글에 한글이 거의 없으면 지시문 · 도구 설명 · 엔진 알림을 영어로, 최종 답 한국어 강제 줄도 뺀다. |
|  |  | ko | en 으로 박을 수 있고, STEWART_PROMPT_LANG 이 있으면 그것이 이긴다. |
| 끝내기 앞 확인 | STEWART_AUTO_GATE | 무인 차례의 최종 답을 받기 전에 (가) 사람에게 묻고 끝내면 한 번 되돌리고 (나) 마지막 파일 바꿈 뒤 실행(run_shell)으로 확인한 |
|  |  | 근거가 없으면 한 번 되돌린다(찾은 시험 명령을 알려 준다). 차례당 GATE_MAX 번, 시간 예산을 넘긴 뒤에는 걸지 않는다. |
|  | STEWART_GATE_VERIFY | 0 이면 (나)만 끈다(엔진 시험 · gate_verify 알림 없음). (가)는 STEWART_AUTO_GATE 를 따른다. 기본 켬. |

잘린 쓰기 살리기(cutoff.salvage)는 사람 있는 차례에도 걸린다(STEWART_CUT_SALVAGE=0 이면 끔).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ENV_KEEP, ENV_LEAN, ENV_LANG, ENV_GATE = "STEWART_KEEP_THOUGHT", "STEWART_UNATTENDED_LEAN", "STEWART_TASK_LANG", "STEWART_AUTO_GATE"
ENV_CONT = "STEWART_THINK_REPEAT_CONT"
ENV_GATE_VERIFY = "STEWART_GATE_VERIFY"   # SW-52(12-12): 0 이면 끝내기 앞 확인 (나) 실행 근거 되돌림(gate_verify · 엔진 시험)만 끈다. (가) 묻고 끝냄은 그대로
REPEAT_CONT_MAX = 2      # 한 걸음에서 되풀이로 끊고 이어 가게 하는 수(그 뒤로는 그 걸음에서 끊지 않는다)
EMPTY_CONT_MAX = 1       # 빈 잘림 · 빈 멈춤에서 생각 켠 채 잇는 수(그 뒤는 생각 끔 — 마지막 길)
KEEP_HEAD, KEEP_TAIL = 1500, 4500   # 넣어 주는 생각의 머리 · 꼬리 글자 수(가운데는 줄임)
GATE_MAX = 2
LEAN_TOOLS = ("read_file", "list_dir", "write_file", "edit_file", "search", "glob", "run_shell", "shell_output", "shell_kill",
              "todo_write")


def on(name: str, env=None) -> bool:
    v = str((os.environ if env is None else env).get(name, "")).strip().lower()
    return v not in ("0", "off", "false", "no")


def cont_max(env=None) -> int:
    v = str((os.environ if env is None else env).get(ENV_CONT, "")).strip()
    return int(v) if v.isdigit() and int(v) <= 5 else REPEAT_CONT_MAX


def task_lang(text: str | None, env=None) -> str:
    """과제 글의 말: STEWART_TASK_LANG = ko | en 이면 그것, auto(기본)면 글자 가운데 한글이 3% 미만이면 en."""
    env = os.environ if env is None else env
    v = str(env.get(ENV_LANG, "auto")).strip().lower()
    if v in ("ko", "en"):
        return v
    t = text or ""
    letters = [c for c in t if c.isalpha()]
    if not letters:
        return "ko"
    hangul = sum(1 for c in letters if "가" <= c <= "힣" or "ㄱ" <= c <= "ㆎ")
    return "en" if hangul / len(letters) < 0.03 else "ko"


LEAN_SYSTEM = {
    "en": """You are stewart, an autonomous coding agent working alone in a terminal. No person will answer questions: decide for yourself and finish the task.

How to work:
1. Look first: read the task carefully, list the working folder, read the relevant files, tests and instructions.
2. Plan: if the job takes more than a few steps, write a short plan with todo_write and keep it updated.
3. Act: change files with the file tools and run commands with run_shell. Install what you need.
4. Verify: run the tests or the program and compare the real output with every requirement of the task. If there are no tests, write a quick check and run it.
5. Fix and run again until it works. Never repeat a failing command unchanged: read the error and change something.
6. Finish only after you verified the result. Then reply briefly: what you did and how you verified it.

Rules:
- Write big files in parts: write_file with the first part (at most about 150 lines), then write_file with append=true for each next part. Do not put long code inside a shell command.
- Start long-running commands with background=true and check them with shell_output.
- If the task fixes the format or length of the answer, output exactly that format.
- Do not stop to ask. Choose the most reasonable option and say what you chose at the end (unless the answer format is fixed).""",
    "ko": """너는 stewart, 터미널에서 혼자 일하는 자율 코딩 에이전트다. 물음에 답할 사람이 없다. 스스로 정해서 과제를 끝낸다.

일하는 법:
1. 먼저 본다: 과제 글을 꼼꼼히 읽고, 작업 폴더 목록과 관련 파일 · 시험 · 안내 글을 읽는다.
2. 계획: 몇 걸음 넘는 일이면 todo_write 로 짧은 계획을 쓰고 고쳐 가며 쓴다.
3. 한다: 파일은 파일 도구로 고치고 명령은 run_shell 로 돌린다. 필요한 것은 설치한다.
4. 확인: 시험이나 프로그램을 돌려 실제 출력을 과제의 요구 하나하나와 대 본다. 시험이 없으면 빠른 확인을 써서 돌린다.
5. 고치고 다시 돌린다. 될 때까지. 실패한 명령을 그대로 되풀이하지 말고 오류를 읽고 무언가를 바꾼다.
6. 확인한 뒤에만 끝낸다. 끝에는 무엇을 했고 어떻게 확인했는지 짧게 답한다.

규칙:
- 큰 파일은 나눠 쓴다: 첫 몫(150줄 안팎까지)을 write_file 로, 다음 몫마다 write_file(append=true)로 이어 붙인다. 긴 코드를 셸 명령에 넣지 않는다.
- 오래 걸리는 명령은 background=true 로 띄우고 shell_output 으로 본다.
- 답의 형식 · 길이가 정해져 있으면 그 형식만 낸다.
- 멈춰서 묻지 않는다. 가장 그럴듯한 쪽을 고르고, 고른 것을 끝에 적는다(답 형식이 정해져 있으면 적지 않는다).""",
}

NOTES = {
    "cont_repeat": (
        "[엔진] 앞 걸음의 생각이 같은 문단을 되풀이해 거기서 끊었다. 아래는 그때까지의 생각이다(되풀이한 문단은 한 번만 남겼다). "
        "처음부터 다시 생각하지 말고 이 생각에 이어서, 되풀이하던 고민은 정하고 넘어가 바로 다음 행동(도구 호출 또는 최종 답)으로 가라.\n"
        "<앞 생각>\n{kept}\n</앞 생각>",
        "[engine] Your previous thinking repeated the same paragraph, so it was cut there. Below is your thinking up to that point "
        "(the repeated paragraph is kept once). Do not start over: continue from it, settle the question you were looping on, and go "
        "straight to the next action (a tool call or the final answer).\n<previous thinking>\n{kept}\n</previous thinking>"),
    "cont_length": (
        "[엔진] 앞 걸음은 생각만 하다 생성 상한(max_tokens {mt})에 닿아 본문 · 도구 호출 없이 끊겼다. 아래는 그때까지의 생각이다. "
        "처음부터 다시 생각하지 말고 여기서 이어, 짧게 마무리하고 바로 도구를 부르거나 최종 답을 써라.\n<앞 생각>\n{kept}\n</앞 생각>",
        "[engine] Your previous step only thought and hit the output limit (max_tokens {mt}) with no text and no tool call. Below is "
        "your thinking so far. Do not start over: continue from here, conclude briefly and call a tool or write the final answer "
        "right away.\n<previous thinking>\n{kept}\n</previous thinking>"),
    "cont_empty": (
        "[엔진] 앞 걸음은 생각만 내고 본문 · 도구 호출 없이 멈췄다. 아래는 그 생각이다. 이어서 바로 도구를 부르거나 최종 답을 써라.\n"
        "<앞 생각>\n{kept}\n</앞 생각>",
        "[engine] Your previous step produced only thinking, with no text and no tool call. Below is that thinking. Continue from it "
        "and call a tool or write the final answer right away.\n<previous thinking>\n{kept}\n</previous thinking>"),
    "gate_ask": (
        "[엔진] 사람이 없다 — 이 물음에 답할 사람이 없다. 가장 그럴듯한 쪽으로 스스로 정하고 이어서 과제를 끝까지 하라. "
        "고른 것은 끝 보고에 짧게 적는다(답 형식이 정해져 있으면 적지 않는다).",
        "[engine] There is no person to answer this question. Choose the most reasonable option yourself and continue until the task "
        "is done. Mention your choice briefly in the final report (not if the answer format is fixed)."),
    "gate_verify": (
        "[엔진] 끝내기 전 확인: {why} 끝내기 전에 실행으로 확인하라 — 과제의 요구를 하나씩 적고, 각 요구를 시험이나 프로그램 실행으로 "
        "대 본다. 틀린 것은 고치고 다시 돌린다.{tests} 다 확인됐으면 최종 보고를 다시 써라(무엇을 어떻게 확인했는지 포함).",
        "[engine] Check before finishing: {why} Verify by running things before you finish — list the task's requirements one by one "
        "and check each with a test or by running the program. Fix what is wrong and run again.{tests} When everything is verified, "
        "write the final report again (including what you ran to verify it)."),
    "why_changed": ("마지막으로 파일을 바꾼 뒤 아무것도 실행해 보지 않았다.", "you changed files and ran nothing after the last change."),
    "why_none": ("이번 차례에 실행(run_shell)으로 확인한 근거가 없다.", "there is no evidence from running anything (run_shell) in this task."),
    "tests": (" 찾은 시험 명령: {cmds}.", " Test commands found: {cmds}."),
    "salvage": (
        "[엔진] 응답이 생성 상한(max_tokens {mt})에 닿아 이 write_file 인자가 끊겼다. 받은 데까지의 완성된 {lines}줄({chars}자)을 "
        "{path} 에 {how}(끊긴 마지막 줄 {dropped}자는 버렸다). 마지막으로 쓴 줄: `{last}`\n"
        "처음부터 다시 쓰지 말고, 그 다음 줄부터 write_file(path=\"{path}\", content=나머지, append=true)로 이어 붙여라. "
        "한 번에 150줄 안쪽으로 나눠 쓴다.",
        "[engine] The response hit the output limit (max_tokens {mt}) and this write_file call was cut. The complete {lines} lines "
        "({chars} chars) received so far were {how_en} {path} (the cut last line, {dropped} chars, was dropped). Last line written: "
        "`{last}`\nDo not rewrite from the start: continue from the next line with write_file(path=\"{path}\", content=<the rest>, "
        "append=true). Write at most about 150 lines per call."),
}

# 엔진이 끼우는 옛 알림의 영어(가벼운 지시문 · 영어 과제일 때)
EN_NOTES = {
    "[엔진] 답이 생성 상한(max_tokens {mt})에 닿아 중간에서 끊겼다. 앞 글을 되풀이하지 말고 끊긴 자리부터 이어 써라. "
    "도구를 쓰려던 것이면 지금 도구를 불러라.":
        "[engine] The answer hit the output limit (max_tokens {mt}) and was cut in the middle. Do not repeat what you wrote; continue "
        "from where it was cut. If you meant to use a tool, call it now.",
    "[엔진] 생각이 단계당 생성 상한에 닿아 답이 비었다. 더 생각하지 말고 지금 아는 것으로 바로 도구를 부르거나 최종 답을 써라.":
        "[engine] Your thinking hit the per-step output limit and the answer was empty. Stop thinking and, with what you know now, "
        "call a tool or write the final answer right away.",
    "[엔진] 생각만 하고 본문도 도구 호출도 없이 멈췄다. 더 생각하지 말고 지금 아는 것으로 바로 도구를 부르거나 최종 답을 써라.":
        "[engine] You stopped after thinking, with no text and no tool call. Stop thinking and, with what you know now, call a tool or "
        "write the final answer right away.",
    "[엔진] 생각이 같은 문단을 되풀이해 그 걸음을 끊었다. 더 생각하지 말고 지금 아는 것으로 바로 도구를 부르거나 최종 답을 써라.":
        "[engine] Your thinking repeated the same paragraph, so that step was cut. Stop thinking and, with what you know now, call a "
        "tool or write the final answer right away.",
}


def note(lang: str, key: str, **kw) -> str:
    ko, en = NOTES[key]
    return (en if lang == "en" else ko).format(**kw)


def tr(lang: str, text: str) -> str:
    return EN_NOTES.get(text, text) if lang == "en" else text


def _norm(p: str) -> str:
    return " ".join(p.split()).lower()


def kept_thought(think: str) -> tuple[str, int]:
    """끊은 생각에서 넣어 줄 몫과 버린 글자 수. 같은 문단(공백 접고 소문자)은 처음 한 번만 남기고,
    길면 머리 KEEP_HEAD · 꼬리 KEEP_TAIL 자만 남긴다(가운데 줄임 표시)."""
    seen, out = set(), []
    for p in re.split(r"\n[ \t]*\n", think or ""):
        n = _norm(p)
        if not n:
            continue
        if n in seen:
            continue
        seen.add(n)
        out.append(p.strip("\n"))
    kept = "\n\n".join(out)
    if len(kept) > KEEP_HEAD + KEEP_TAIL + 40:
        kept = kept[:KEEP_HEAD] + "\n\n[… 가운데 생략 …]\n\n" + kept[-KEEP_TAIL:]
    return kept, max(0, len(think or "") - len(kept))


_ASK = re.compile(r"(진행할까요|할까요\?|하시겠습니까|원하시|알려\s*주세요|말씀해\s*주세요|어떻게 할까요|괜찮을까요|"
                  r"would you like|shall i\b|should i\b|do you want|let me know|please confirm|can you (?:confirm|provide|tell)|"
                  r"which (?:one|option) (?:do|would) you)", re.I)


def asks_person(content: str) -> bool:
    """최종 답이 사람에게 묻고 끝나는가(끝 400자에 물음 꼴 · 물음표로 끝나는 문장)."""
    tail = (content or "").strip()[-400:]
    if not tail:
        return False
    if _ASK.search(tail):
        return True
    last = [ln.strip() for ln in tail.splitlines() if ln.strip()]
    return bool(last) and last[-1].rstrip("*_`) ").endswith(("?", "？"))


def find_tests(workdir) -> list[str]:
    """작업 폴더에서 시험 명령 후보(많아야 3개): 문서 · Makefile(testcmds.find) 다음 흔한 꼴(pytest · npm test · cargo · go)."""
    from . import testcmds as TC
    wd = Path(workdir)
    out = []
    try:
        out += TC.find(wd)
    except Exception:  # noqa: BLE001 — 찾기는 힌트일 뿐
        pass
    try:
        names = {p.name for p in wd.iterdir()}
        pyt = any(n in names for n in ("pytest.ini", "conftest.py", "tox.ini")) or "tests" in names or "test" in names \
            or any(n.startswith("test_") and n.endswith(".py") for n in names)
        if pyt:
            out.append("python3 -m pytest -q")
        if "package.json" in names:
            import json
            s = json.loads((wd / "package.json").read_text(encoding="utf-8", errors="replace")).get("scripts") or {}
            if s.get("test") and "no test specified" not in str(s.get("test")):
                out.append("npm test")
        if "Cargo.toml" in names:
            out.append("cargo test")
        if "go.mod" in names:
            out.append("go test ./...")
    except (OSError, ValueError):
        pass
    seen = []
    for c in out:
        if c not in seen:
            seen.append(c)
    return seen[:3]


def _ran_shell(c: dict) -> bool:
    """실제로 돈 run_shell 호출인가. 거부(denied) · 인자 파싱 실패 · 없는 도구(프로필에 run_shell 이 없어 돌지 않음)는 근거가 아니다."""
    if c.get("name") != "run_shell" or c.get("denied") or c.get("parse_error") or c.get("unknown_tool"):
        return False
    return not str(c.get("result") or "").startswith("없는 도구:")


def evidence(calls: list[dict], tools: list[str] | None = None) -> str | None:
    """확인 근거가 없으면 그 까닭 키(why_changed | why_none), 있으면 None. calls = 이번 차례 도구 호출(차례 순).
    tools = 이 차례에 쓸 수 있는 도구 이름(주면). 거기에 run_shell 이 없으면 why_none 은 걸지 않는다 — 실행할 길이 없는
    읽기 전용 프로필에 "실행으로 확인한 근거가 없다"를 넣지 않는다(SW-53 2단계에서 찾음). why_changed 는 그대로."""
    last_write = last_run = -1
    for i, c in enumerate(calls):
        if c.get("name") in ("write_file", "edit_file", "multi_edit", "notebook_edit") and c.get("ok"):
            last_write = i
        elif _ran_shell(c):
            last_run = i
    if last_write >= 0 and last_run < last_write:
        return "why_changed"
    if last_run < 0:
        return None if tools is not None and "run_shell" not in tools else "why_none"
    return None


def evidence_cmd(calls: list[dict]) -> str | None:
    """확인 근거로 친 run_shell 명령(마지막 파일 바꿈 뒤 마지막 것)의 머리 80자. 없으면 None(판 172, eval 이 셀 수 있게)."""
    last_write, cmd = -1, None
    for i, c in enumerate(calls):
        if c.get("name") in ("write_file", "edit_file", "multi_edit", "notebook_edit") and c.get("ok"):
            last_write, cmd = i, None
        elif _ran_shell(c) and i > last_write:
            try:
                import json
                cmd = str(json.loads(c.get("raw_arguments") or "{}").get("command") or "")
            except ValueError:
                cmd = ""
    return " ".join(cmd.split())[:80] if cmd is not None else None


def env_note(info: dict, lang: str, tests: list[str]) -> str:
    """판 172: 가벼운 꼴의 첫 사람 입력 앞 환경 글(과제 말로) + 찾은 시험 명령."""
    from . import envinfo as EI
    if lang != "en":
        t = EI.user_note(info)
        return t + (f"\n- 찾은 시험 명령: {', '.join(f'`{c}`' for c in tests)}" if tests else "")
    pys = info["python"]
    have = [p["name"] for p in pys if p["path"]]
    py = " · ".join(f"{p['name']} {p['version'] or '(version unknown)'}" if p["path"] else f"{p['name']} missing" for p in pys)
    git = {True: "yes", False: "no", None: "unknown"}[info["git"]]
    lines = ["[environment info added by the engine — not part of the task]",
             f"- OS: {info['os']}", f"- shell: run_shell runs in {info['shell']}", f"- working folder: {info['workdir']}",
             f"- inside a git repository: {git}", f"- date: {info['date']}",
             f"- python: {py}" + (f" → call python as `{have[0]}`" if have and len(have) < len(pys) else "")]
    if info.get("project_venv"):
        lines.append(f"- project .venv python: `{info['project_venv']}`")
    if tests:
        lines.append(f"- test commands found: {', '.join(f'`{c}`' for c in tests)}")
    return "\n".join(lines)
