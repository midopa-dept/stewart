"""SW-59 외과적 조각 1차의 손잡이(모두 기본 끔 — 값이 없으면 지금과 같다).

근거: 개발 과제 궤적 분석 메모와 외부 검토(비공개 작업 기록).

- ① STEWART_NOTE_IN_TOOL: 엔진 알림을 role:user 말로 넣지 않고 바로 앞 role:tool 결과 꼬리에 붙인다(앞이 tool 결과가 아니면 지금처럼 user).
  current_turn 사고 되돌려 넣기는 마지막 user 말 뒤의 assistant 사고만 싣는다 — 알림이 user 로 끼면 앞 사고가 빠졌다(SW-49 떨굼).
- ② STEWART_KIND_AWARE: 최종 답이 JSON 으로 읽히면 한국어 비율 검사를 건너뛴다. 도구 목록에 run_shell 이 없으면 환경 글의
  셸 · 파이썬 · .venv · 찾은 시험 명령 줄과 "읽기만 N단계" 재촉(guard.READ_STREAK_NUDGE)을 뺀다.
- ③ 프로필 oneshot = true: 단발 무도구 길(oneshot.py).
- ④ STEWART_OUTPUT_LINECUT=whole(longrun) · STEWART_COMPACT_CLIP_LINES(compact).
- ⑤ STEWART_THINKING_BUDGET_KEY(think): 서버 생각 예산을 싣는 키 이름.
"""
from __future__ import annotations

import json
import os

ENV_NOTE_IN_TOOL = "STEWART_NOTE_IN_TOOL"
ENV_KIND_AWARE = "STEWART_KIND_AWARE"
SHELL_LINE_HEADS = ("- 셸:", "- shell:", "- 파이썬:", "- python:", "- 작업 폴더 .venv", "- project .venv", "- 찾은 시험 명령",
                    "- test commands found")


def _on(name: str, env=None) -> bool:
    return str((os.environ if env is None else env).get(name, "")).strip().lower() in ("1", "on", "true", "yes")


def note_in_tool(env=None) -> bool:
    return _on(ENV_NOTE_IN_TOOL, env)


def kind_aware(env=None) -> bool:
    return _on(ENV_KIND_AWARE, env)


def no_shell(tool_names) -> bool:
    """② 를 켰고 도구 목록에 run_shell 이 없다."""
    return kind_aware() and tool_names is not None and "run_shell" not in set(tool_names)


def drop_shell_lines(note: str | None) -> str | None:
    """환경 글에서 셸을 전제한 줄을 뺀다(셸이 없는 프로필에 "run_shell 은 /bin/bash 에서 돈다 · python3 있음"을 알리지 않게)."""
    if not note:
        return note
    return "\n".join(ln for ln in note.split("\n") if not ln.strip().lower().startswith(tuple(h.lower() for h in SHELL_LINE_HEADS)))


def is_json_answer(content: str) -> bool:
    """최종 답 전체가 JSON 값으로 읽히는가(앞뒤 ``` 울타리 하나는 벗긴다)."""
    s = (content or "").strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else ""
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
    s = s.strip()
    if not s or s[0] not in "{[":
        return False
    try:
        json.loads(s)
        return True
    except ValueError:
        return False


def add_note(messages: list, note: str) -> str:
    """① 엔진 알림 넣기. 켜져 있고 바로 앞이 tool 결과면 그 꼬리에 붙이고 "tool", 아니면 user 말로 넣고 "user"."""
    if note_in_tool() and messages and messages[-1].get("role") == "tool" and isinstance(messages[-1].get("content"), str):
        messages[-1]["content"] = messages[-1]["content"] + "\n\n" + note
        return "tool"
    messages.append({"role": "user", "content": note})
    return "user"
