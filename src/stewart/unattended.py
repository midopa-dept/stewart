"""판 170: 사람 없는 차례(무인 실행) — 묻지 않고 스스로 끝까지 한다.

무인 실행은 run · bench(engine.run 맨 위), chat --once(작업자 꼴 --worker · 허브 메인 꼴 --hub-main 포함), 그리고 그 안에서 띄운
작업자다. 사람과 차례로 대화하는 자리(chat · 허브, 그 작업자)는 그대로 묻고 경계를 건다.

무인 실행에서 바뀌는 것
- 작업 폴더 밖 쓰기(파일 도구 · 셸의 흔한 쓰기 꼴, bounds.py): 묻거나 거부하지 않고 실행하고, 어디에 썼는지 남긴다
  (사건 unattended_outside_write, 요약 solo, 실행 폴더 solo.md).
  stewart 사용자 설정 폴더(cfgguard)는 무인 실행에서도 그대로 거부한다(자기 설정을 바꾸는 것은 사람 몫).
  셸 deny 규칙 · 비밀 파일 막기 · 읽기 경계(read_outside)는 그대로다.
- 설치 명령(pip · uv · npm · brew · apt 등): 전처럼 돌고, 무엇을 깔았는지 남긴다(사건 unattended_install).
- 지시문: "먼저 사람에게 묻는다" · "사람 손 카드로 넘긴다" · "ask_user 로 묻고 멈춘다" 줄을 빼고 NOTE 한 줄을 넣는다.
- 도구: ask_user 를 뺀다(되묻기 판단 받침 ask_check 도 따라 꺼진다).
- 사람 경계(sudo · 키체인 등) 알림: 사람 손 카드 대신 다른 길 또는 못 한 것을 끝 보고에 적으라는 알림.
- 끝 보고(판 170.1): 기록한 것이 있으면 실행 폴더에 따로 solo.md("혼자 정한 것")를 쓰고, 요약에 solo · solo_file 을 둔다.
  최종 답(output.md)에는 붙이지 않는다(답 형식이 정해진 과제 · output.md 를 그대로 읽는 채점을 깨지 않게).
  사람이 읽는 transcript.md 와 명령 끝 줄(run 의 안내 줄, chat --once 의 JSON 줄 solo_file)이 그 파일을 잇는다.

끄기: STEWART_UNATTENDED=0 이면 판 169 까지처럼 run 은 밖 쓰기를 거부하고 ask_user 로 묻고 끝낸다(옛 기록과 같은 조건으로 잴 때).
"""

from __future__ import annotations

import os
import re
import shlex

ENV = "STEWART_UNATTENDED"


def on(env=None) -> bool:
    """사람 없는 길(run · chat --once)을 무인 실행으로 돌리나. 기본 켬, STEWART_UNATTENDED=0 이면 끔."""
    v = str((os.environ if env is None else env).get(ENV, "")).strip().lower()
    return v not in ("0", "off", "false", "no")

NOTE = ("- 사람이 없다. 스스로 정해서 끝까지 한다. 답의 길이·형식이 정해져 있으면 그 형식만 지키고 정한 것은 답에 적지 않는다. "
        "형식이 없으면 끝에 정한 것을 짧게 적는다.")   # 판 170.2(메인 문구)
HEAD = "# 혼자 정한 것"
FILE = "solo.md"

HUMAN_NOTE = ("\n\n[엔진] 사람만 풀 수 있는 경계로 보인다({what}). 이 실행에는 사람이 없다. 같은 계열 명령을 더 시도하지 말고, "
              "다른 길로 끝까지 하거나, 답 형식이 정해져 있지 않으면 못 한 것과 까닭을 끝에 짧게 적어라. {how}")

# 알려진 줄 → 무인판(빈 글이면 그 줄을 뺀다). 원문은 공개 프로필(chat · code · code-min · talk)의 줄과 같다.
REPLACE = {
    "- 명령은 run_shell로 돌린다. 오래 걸리거나 되돌릴 수 없는 명령(삭제·push·설치)은 먼저 사람에게 묻는다.":
        "- 명령은 run_shell로 돌린다.",
    "- 단계 세우고 묻기(판 67): 큰 일(파일 셋 넘게 고침·걸음 다섯 넘음·되돌리기 어려움)은 먼저 todo_write 로 단계 계획을 내고, 단계 묶음(한두 항목)을 끝낼 때마다 무엇을 했고 무엇이 나왔는지 짧게 요약한 뒤 \"다음은 …입니다. 진행할까요?\"로 차례를 마친다. 사람이 \"끝까지\"·\"쭉 해\"·\"멈추지 말고\"라고 하면 그 차례는 묻지 않고 끝까지 간다. 작은 일·물음·한두 걸음 일은 계획 없이 바로 한다.":
        "- 큰 일(파일 셋 넘게 고침·걸음 다섯 넘음·되돌리기 어려움)은 먼저 todo_write 로 단계 계획을 내고, 묻지 않고 끝까지 간다. 작은 일·물음·한두 걸음 일은 계획 없이 바로 한다.",
    "- 한 차례가 끝나면 도구 호출 없이, 무엇을 했고 무엇이 남았는지 한국어로 짧게 말한다. 모르는 것은 묻는다.":
        "- 한 차례가 끝나면 도구 호출 없이, 무엇을 했고 무엇이 남았는지 한국어로 짧게 말한다.",
    "- 꼭 필요한 값이 없으면 ask_user 로 짧게 묻는다. 답은 사람이 쓰는 말로 짧게.":
        "- 답은 사람이 쓰는 말로 짧게.",
}

# 무인판 줄의 영어(promptlang 이 함께 본다)
EN = {
    NOTE: "- There is no person. Decide for yourself and finish the work. If the length or format of the answer is fixed, keep only "
          "that format and do not write your decisions in the answer. If there is no fixed format, note your decisions briefly at the end.",
    "- 명령은 run_shell로 돌린다.": "- Run commands with run_shell.",
    REPLACE["- 단계 세우고 묻기(판 67): 큰 일(파일 셋 넘게 고침·걸음 다섯 넘음·되돌리기 어려움)은 먼저 todo_write 로 단계 계획을 내고, 단계 묶음(한두 항목)을 끝낼 때마다 무엇을 했고 무엇이 나왔는지 짧게 요약한 뒤 \"다음은 …입니다. 진행할까요?\"로 차례를 마친다. 사람이 \"끝까지\"·\"쭉 해\"·\"멈추지 말고\"라고 하면 그 차례는 묻지 않고 끝까지 간다. 작은 일·물음·한두 걸음 일은 계획 없이 바로 한다."]:
        "- For big jobs (changing more than three files, more than five steps, hard to undo), first write a step plan with todo_write, "
        "then go to the end without asking. Small jobs, questions and one- or two-step jobs are done right away without a plan.",
    "- 한 차례가 끝나면 도구 호출 없이, 무엇을 했고 무엇이 남았는지 한국어로 짧게 말한다.":
        "- When a turn ends, say briefly in Korean, without tool calls, what you did and what is left.",
    "- 답은 사람이 쓰는 말로 짧게.": "- Keep answers short, in the words people use.",
}

# 줄 전체(이어지는 들여쓴 줄 포함)를 빼는 꼴: 사람 손 카드 · 바깥에 넘기는 카드
_DROP_BULLET = ("사람 손 카드", "카드 하나로")
# 문장을 빼는 꼴: 묻고 멈추기 · 사람에게 먼저 묻기 · 차례마다 진행 묻기
_DROP_SENT = re.compile(r"ask_user|사람에게 묻|진행할까요|모르는 것은 묻는다|묻고 멈춘다|사람이 \"끝까지\"")


def _sentences(body: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.。])\s+", body) if s]


def system(text: str) -> tuple[str, list[str]]:
    """무인판 지시문과 바꾼 줄 목록(원문 앞 80자). 한국어 원문에 건다(영어판은 그 뒤 promptlang 이 줄마다 옮긴다)."""
    out, changed = [], []
    lines = (text or "").split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i]
        cont = []
        if ln.startswith("- "):
            j = i + 1
            while j < len(lines) and lines[j].startswith("  ") and not lines[j].startswith("- "):
                cont.append(lines[j])
                j += 1
        else:
            j = i + 1
        if ln in REPLACE:
            changed.append(ln[:80])
            if REPLACE[ln]:
                out.append(REPLACE[ln])
            out += cont
        elif ln.startswith("- ") and any(k in ln for k in _DROP_BULLET):
            changed.append(ln[:80])   # 이어지는 줄까지 뺀다
        elif ln.startswith("- ") and _DROP_SENT.search(ln):
            sents = _sentences(ln[2:])   # 첫 문장이 묻기면 줄 전체가 묻는 법이다(뒤 문장은 질문 꼴) — 다 뺀다
            keep = [] if _DROP_SENT.search(sents[0]) else [s for s in sents if not _DROP_SENT.search(s)]
            changed.append(ln[:80])
            if keep:
                out.append("- " + " ".join(keep))
                out += cont
        else:
            out.append(ln)
            out += cont
        i = j
    body = "\n".join(out).rstrip()
    return body + "\n" + NOTE, changed


def new_solo() -> dict:
    return {"installs": [], "outside_writes": []}


# 설치로 보는 명령 머리(앞 낱말 꼴). 실행을 막지 않는다 — 무엇을 깔았는지 남기기만 한다
INSTALL = ("pip install", "pip3 install", "python -m pip install", "python3 -m pip install", "uv pip install", "uv add",
           "uv tool install", "uv sync", "pipx install", "npm install", "npm i", "npm add", "npm ci", "pnpm add", "pnpm install",
           "pnpm i", "yarn add", "yarn install", "bun add", "bun install", "brew install", "brew reinstall", "apt install",
           "apt-get install", "dnf install", "yum install", "apk add", "pacman -S", "port install", "gem install",
           "cargo install", "cargo add", "go install", "go get", "conda install", "mamba install", "mise install", "mise use",
           "winget install", "choco install", "scoop install")
_PRE = {"sudo", "env", "command", "nice", "nohup", "time", "exec", "doas"}
_SPLIT = re.compile(r"\n|;|&&|\|\||\||&")


def installs(command: str) -> list[str]:
    """셸 명령 안의 설치 조각들(정규화한 글). 못 읽는 꼴은 빈 목록."""
    found = []
    for seg in _SPLIT.split(command or ""):
        try:
            w = shlex.split(seg, posix=True)
        except ValueError:
            w = seg.split()
        pre = False
        while w and (w[0] in _PRE or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]) or (pre and w[0].startswith("-"))):
            pre = pre or w[0] in _PRE   # sudo -E 처럼 머리 낱말의 선택지도 넘긴다
            w = w[1:]
        if w:
            w[0] = w[0].rsplit("/", 1)[-1]   # /usr/bin/pip → pip
        for p in INSTALL:
            pw = p.split()
            if w[:len(pw)] == pw:
                found.append(" ".join(w)[:300])
                break
    return found


# 판 182 ③: 저장소 기록을 다시 쓰는 명령(내부 설계 ③). 개발 과제 하나에서 모델이 다 끝낸 뒤 git filter-repo 로 기록을
# 다시 써 채점이 기준으로 보는 원래 커밋을 지웠다. 무인 차례에서 그 동사를 처음 보내면 한 번 되돌린다(같은 동사를 다시 보내면 돈다).
# amend · force push · update-ref 는 넣지 않는다 — P-* 40칸에서 git-multibranch · fix-git 통과 칸의 정상 흐름에서만 나왔다.
ENV_REWRITE = "STEWART_REWRITE_CHECK"
_GIT_OPT_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
_ASK_ONLY = {"--version", "--help", "-h", "--analyze", "--dry-run"}   # 묻기만 하는 꼴 — 되돌림 한 번을 쓰지 않게(E11 과제 8 은 --version 부터)
_REBASE_GO_ON = {"--abort", "--continue", "--quit", "--skip", "--edit-todo", "--show-current-patch"}
REWRITE_NOTE = ("[엔진] `{verb}` 는 저장소 기록을 다시 쓴다 — 원래 커밋 sha 가 사라져 그 sha 를 기준으로 보는 확인 · 채점이 깨질 수 있다. "
                "과제가 기록 고치기(예: \"기록에서도 지워라\")를 말하지 않았으면 작업 트리를 고치고 새 커밋으로 끝내라. "
                "그래도 필요하면 같은 명령을 다시 보내면 그대로 돈다. (보내지 않았다)")


def rewrite_on(env=None) -> bool:
    v = str((os.environ if env is None else env).get(ENV_REWRITE, "")).strip().lower()
    return v not in ("0", "off", "false", "no")


def _words(seg: str) -> list[str]:
    try:
        w = shlex.split(seg, posix=True)
    except ValueError:
        w = seg.split()
    pre = False
    while w and (w[0] in _PRE or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w[0]) or (pre and w[0].startswith("-"))):
        pre = pre or w[0] in _PRE
        w = w[1:]
    return w


def rewrite_verb(command: str) -> str | None:
    """명령 안의 첫 기록 다시 쓰기 동사(filter-repo · filter-branch · bfg · rebase · reset-hard) 또는 None."""
    for seg in _SPLIT.split(command or ""):
        w = _words(seg)
        if not w:
            continue
        head = w[0].rsplit("/", 1)[-1]
        if set(w[1:]) & _ASK_ONLY:
            continue
        if head == "git-filter-repo" or (head.startswith("python") and "-m" in w and "git_filter_repo" in w):
            return "filter-repo"
        if head.startswith("bfg") or (head == "java" and any(re.search(r"bfg[^/]*\.jar$", t) for t in w[1:])):
            return "bfg"
        if head != "git":
            continue
        i = 1
        while i < len(w) and w[i].startswith("-"):
            i += 2 if w[i] in _GIT_OPT_ARG else 1
        if i >= len(w):
            continue
        sub, rest = w[i], w[i + 1:]
        if sub in ("filter-repo", "filter-branch"):
            return sub
        if sub == "rebase" and not (set(rest) & _REBASE_GO_ON):
            return "rebase"
        if sub == "reset" and "--hard" in rest:
            tgt = [t for t in rest if not t.startswith("-")]
            if tgt and tgt[0] not in ("HEAD", "@"):
                return "reset-hard"
    return None


def note_install(solo: dict, rec, step: int, command: str) -> list[str]:
    got = installs(command)
    for g in got:
        if g not in solo["installs"]:
            solo["installs"].append(g)
    if got:
        rec.event("unattended_install", step=step, commands=got)
    return got


def note_outside(solo: dict, rec, step: int, tool: str, paths: list[str]) -> None:
    for p in paths:
        if p not in solo["outside_writes"]:
            solo["outside_writes"].append(p)
    rec.event("unattended_outside_write", step=step, tool=tool, paths=paths)


def summary(solo: dict | None) -> dict | None:
    if solo is None:
        return None
    out = {"installs": list(solo["installs"]), "outside_writes": list(solo["outside_writes"])}
    if solo.get("rewrites"):   # 판 182 ③: 확인 뒤 실제로 보낸 기록 다시 쓰기(있을 때만 — 옛 요약 꼴 그대로)
        out["rewrites"] = list(solo["rewrites"])
    return out


def section(solo: dict | None) -> str:
    """엔진이 기록한 "혼자 정한 것"(기록이 없으면 빈 글). 고른 갈래는 모델이 제 최종 보고에 쓴다(답 형식이 없을 때만, 판 170.2)."""
    if not solo or not (solo["installs"] or solo["outside_writes"] or solo.get("rewrites")):
        return ""
    ls = [HEAD + "(엔진 기록)", ""]
    if solo["installs"]:
        ls.append("- 설치: " + " · ".join(f"`{c}`" for c in solo["installs"]))
    if solo["outside_writes"]:
        ls.append("- 작업 폴더 밖에 쓴 경로(쓰려 한 경로 — 셸 deny 규칙에 막힌 시도도 든다): "
                  + " · ".join(f"`{p}`" for p in solo["outside_writes"]))
    if solo.get("rewrites"):
        ls.append("- 저장소 기록 다시 쓰기(엔진이 한 번 되돌린 뒤 다시 보냄): " + " · ".join(f"`{c}`" for c in solo["rewrites"]))
    ls.append("- 고른 갈래: 답 형식이 정해져 있지 않으면 모델이 최종 보고(output.md) 끝에 짧게 쓴다.")
    return "\n".join(ls) + "\n"


def write_file(run_dir, solo: dict | None) -> str | None:
    """기록이 있으면 실행 폴더에 solo.md 를 쓰고 그 이름을, 없으면 None(파일을 만들지 않는다)."""
    text = section(solo)
    if not text:
        return None
    from pathlib import Path
    (Path(run_dir) / FILE).write_text(text, encoding="utf-8")
    return FILE
