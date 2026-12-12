"""판 177: D2b 지문 시험 — 판 171–177 손잡이를 모두 끄면 판 170.2(d5bb504)와 같은 요청을 보낸다.

labs 대본 d2b_bytes.py(12-02, sha256 f3db14ed…)를 옮긴 것이다. 무인 · 스트리밍 chat --once 꼴 ChatSession 에 가짜 모델 대본 둘을 흘려
서버로 간 요청(메시지 · 도구 정의 · 인자)을 정규화해 해시한다.
  S1: 쓰기 → 9,000자 셸 출력 → 사람에게 묻는 꼴의 답 → 끝 답(확인 문 · 출력 줄이기 · 가벼운 지시문이 켜지면 갈림).
  S2: 생각이 같은 문단을 6번(끊개 3) → 끝 답(이음 · near 가 켜지면 갈림).
금 해시는 git archive d5bb504 트리에서 같은 대본 · 같은 환경으로 두 번 돌려 얻은 값이다(12-03). 판 176(되짚기 금지 풀기)은 이 대본에 닿지 않는다.
설정 자리는 비운다(빈 STEWART_HUB_CONFIG · XDG_CONFIG_HOME) — 실사용 hub.toml 의 [forge] 가 있으면 forge 도구 · 지시문 줄이 붙어 해시가 기계마다 갈린다.
이 시험이 깨지면 새 판이 "손잡이 다 끄면 170.2" 를 어긴 것이다 — 새 동작에 손잡이를 달고 아래 OFF 에 더한다(측정 D2b 칸의 env 줄도 함께).
"""

import hashlib
import inspect
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import chat as C
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI

GOLD = {"S1": (3, "c6570017fd11b33a338d1146abe32f47467e290f861c99d6b1c26cba3daf2a5a"),
        "S2": (3, "e6f3a108569022aa091e8e1f73fecd4fbb3c0b4fe6aa2bdf7f016597a0f05bad")}
COMMON = {"STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0", "STEWART_UNATTENDED": "1", "STEWART_PROMPT_LANG": "en",
          "STEWART_THINK_REPEAT_CUT": "3"}
OFF = {"STEWART_KEEP_THOUGHT": "0", "STEWART_UNATTENDED_LEAN": "0", "STEWART_AUTO_GATE": "0", "STEWART_CUT_SALVAGE": "0",   # 171
       "STEWART_PROGRESS": "0", "STEWART_LIMIT_NOTE": "0", "STEWART_AUTO_TEST": "0",                                     # 172
       "STEWART_RUN_AUTONOMY": "0",                                                                                       # 175
       "STEWART_KEEP_BACKGROUND": "0",                                                                                    # 177 D
       "STEWART_OUTPUT_LINECUT": "0", "STEWART_ACCEPT_CHECK": "0", "STEWART_ACT_NUDGE": "0",                               # 179 P1 · P3 · P4
       "STEWART_THINKOFF_PREFILL": "0", "STEWART_PUBKEY_READ": "0",                                                       # 180 A · B
       "STEWART_PIPE_HANG": "0",                                                                                          # 181
       "STEWART_PASSBACK_AUTO": "0",                                                                                      # 183
       "STEWART_CONT_THINK_CAP": "0"}                                                                                     # 184
DEFAULT_OFF = {"STEWART_THINK_BUDGET": "0", "STEWART_ARG_CAP": "0",   # 174 · 177 C: 기본 끔(측정 env 줄에는 적는다)
               "STEWART_THINK_BUDGET_SECS": "0", "STEWART_THINK_CUT_MODE": "residual"}   # 179 P2: 무인 기본 끔 · residual
# 대본 밖에서 들어오면 안 되는 손잡이(이 시험은 없는 것을 기본으로 본다)
CLEAR = ("STEWART_TASK_LANG", "STEWART_THINK_REPEAT_CONT", "STEWART_THINK_REPEAT_NEAR", "STEWART_COMPACT_AT", "STEWART_COMPACT_TARGET",
         "STEWART_COMPACT_BACKEND", "STEWART_TOOL_OUTPUT_MAX", "STEWART_TOOL_OUTPUT_MODE", "STEWART_REQ_PLAN", "STEWART_REQ_EVIDENCE",
         "STEWART_EVIDENCE_STRICT", "STEWART_CHECK_DIR", "STEWART_TASK_HINTS", "STEWART_THINK_BUDGET", "STEWART_THINK_BUDGET_TIME",
         "STEWART_ARG_CAP", "STEWART_OUTPUT_LINECUT", "STEWART_ACCEPT_CHECK", "STEWART_ACT_NUDGE", "STEWART_THINK_BUDGET_SECS",
         "STEWART_THINK_CUT_MODE", "STEWART_THINKOFF_PREFILL", "STEWART_PUBKEY_READ",
         "STEWART_PIPE_HANG", "STEWART_ACCEPT_WHOLE", "STEWART_SHELL_HANDOFF", "STEWART_REWRITE_CHECK",
         "STEWART_PASSBACK_AUTO", "STEWART_ZERO_THINK_WATCH", "STEWART_THINK_TEMPERATURE", "STEWART_CONT_THINK_CAP")

TASK = "Create file out.txt containing the word hi, then make sure it is right."
PARA = "I need to check whether the file exists before writing anything to it, so let me look at it once more."


def tc(i, name, args):
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


S1 = [
    {"role": "assistant", "content": None, "reasoning_content": "Write first.", "tool_calls": [tc(1, "write_file", {"path": "out.txt", "content": "hi\n"})]},
    {"role": "assistant", "content": None, "reasoning_content": "Look.", "tool_calls": [tc(2, "run_shell", {"command": "cat out.txt; python3 -c \"print('x' * 9000)\""})]},
    {"role": "assistant", "content": "I wrote out.txt. Should I also add a test file?"},
    {"role": "assistant", "content": "Done."},
    {"role": "assistant", "content": "Done."},
    {"role": "assistant", "content": "Done."},
]
S2 = [
    {"role": "assistant", "content": None, "reasoning_content": "\n\n".join([PARA] * 6), "tool_calls": [tc(1, "write_file", {"path": "out.txt", "content": "hi\n"})]},
    {"role": "assistant", "content": None, "reasoning_content": "ok", "tool_calls": [tc(2, "run_shell", {"command": "cat out.txt"})]},
    {"role": "assistant", "content": "Done."},
    {"role": "assistant", "content": "Done."},
    {"role": "assistant", "content": "Done."},
]


def norm(obj, wd):
    s = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    s = s.replace(wd, "<W>").replace(wd.replace("/private", ""), "<W>")
    s = re.sub(r"\d{4}-\d{2}-\d{2}", "<D>", s)
    s = re.sub(r"\d+\.\d+s", "<S>", s)
    s = re.sub(r'"seed": \d+', '"seed": "<N>"', s)   # 되풀이 끊음 뒤 다시 묻기의 seed 는 무작위(판 169)
    return s


def one(script):
    tmp = Path(tempfile.mkdtemp()).resolve()
    wd = tmp / "work"
    wd.mkdir()
    try:
        p = Profile(name="t", path=tmp / "p.toml", system="You are a coding agent. Use the tools.",
                    tools=["read_file", "list_dir", "write_file", "edit_file", "search", "glob", "run_shell", "shell_output",
                           "shell_kill", "todo_write", "web_fetch"], workdir=wd, max_steps=12, max_tokens=4096)
        b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0,
                    params={"temperature": 0.2, "chat_template_kwargs": {"enable_thinking": True}})
        kw = dict(stream=True, mode="auto", unattended=True)
        if "lean" in inspect.signature(C.ChatSession.__init__).parameters:   # cli 가 chat --once 메인 꼴에 주는 값 그대로
            kw.update(lean=True, task=TASK)
        s = C.ChatSession(p, b, Recorder(tmp / "runs", "chat-t"), FakeUI(), **kw)
        sent = []

        def f(backend, messages, tools=None, *a, on_delta=None, on_first=None, **k):
            sent.append({"messages": json.loads(json.dumps(messages)), "tools": tools, "kw": k})
            m = script[min(len(sent) - 1, len(script) - 1)]
            th = m.get("reasoning_content") or ""
            if on_delta and th and k.get("thinking") is not False:
                got = ""
                for piece in re.split(r"(?<=\n\n)", th):
                    got += piece
                    try:
                        on_delta("", piece)
                    except Exception as e:  # noqa: BLE001 — chat_stream 처럼 받은 데까지를 붙여 올린다
                        e.partial = {"reasoning_content": got}
                        raise
            msg = dict(m)
            if k.get("thinking") is False:
                msg.pop("reasoning_content", None)
            return {"choices": [{"message": msg, "finish_reason": "tool_calls" if m.get("tool_calls") else "stop"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 10}}, 0.1
        try:
            with mock.patch.object(C, "chat_stream", side_effect=f), mock.patch.object(C, "chat", side_effect=f):
                s.run_once(TASK)
        finally:
            try:
                s.rec._ev.close()
            except Exception:  # noqa: BLE001
                pass
            C.T.close_env(s.env)
        return len(sent), hashlib.sha256(norm(sent, str(wd)).encode()).hexdigest()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class TD2b(unittest.TestCase):
    def go(self, env):
        cfg = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(cfg, ignore_errors=True))
        empty = {"STEWART_HUB_CONFIG": str(cfg / "none.toml"), "XDG_CONFIG_HOME": str(cfg)}
        with mock.patch.dict(os.environ, {**COMMON, **empty, **env}):
            for k in CLEAR:
                if k not in env:
                    os.environ.pop(k, None)
            return {"S1": one(S1), "S2": one(S2)}

    def test_all_off_is_170_2(self):
        self.assertEqual(self.go(OFF), GOLD)

    def test_env_line_with_default_offs(self):   # 측정 D2b env 줄(기본 끔인 것도 적은 꼴)도 같다
        self.assertEqual(self.go({**OFF, **DEFAULT_OFF}), GOLD)

    def test_defaults_differ(self):   # 대조: 기본값(E 꼴)은 갈린다 — 시험이 무엇을 보는지 확인
        got = self.go({})
        self.assertNotEqual(got["S1"], GOLD["S1"])
        self.assertNotEqual(got["S2"], GOLD["S2"])


if __name__ == "__main__":
    unittest.main()
