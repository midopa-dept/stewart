"""판 175: 측정 길(chat --once, 가벼운 무인 꼴)이 서버에 보내는 바이트를 판 174 그대로 박아 둔다.

run 길 · 허브 작업자(engine.run)에 판 171–174 기능을 맞추는 동안 chat --once 의 요청(메시지 · 도구 정의 · 인자)이
바뀌지 않았음을 지킨다. 기계마다 다른 것(작업 폴더 경로 · 날짜 · 환경 글)은 빼거나 바꿔서 센다.
기댓값을 바꿔야 하는 판(측정 길을 일부러 바꾸는 판)은 이 시험의 해시를 새로 적고 보고에 그 까닭을 쓴다.
"""

import hashlib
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

GOLDEN = "1a077a5445ae5ce034e58a92deb6487d3738d1a22132b8e3bd3e1b0595a38245"
TASK = "Create /app-like file out.txt containing the word hi, then verify it."
ENV = {"STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0", "STEWART_UNATTENDED": "1",
       "STEWART_PIPE_HANG": "0",   # 판 181: run_shell background 설명 덧줄을 끈다(옛 요청 그대로)
       "STEWART_PASSBACK_AUTO": "0",   # 판 183: 생각 되돌려 넣기
       "STEWART_CONT_THINK_CAP": "0"}   # 판 184: 이어 쓰기 생각 상한
DROP = ("STEWART_REQ_PLAN", "STEWART_REQ_EVIDENCE", "STEWART_EVIDENCE_STRICT", "STEWART_CHECK_DIR", "STEWART_TASK_HINTS",
        "STEWART_THINK_BUDGET", "STEWART_THINK_BUDGET_TIME", "STEWART_PROMPT_LANG", "STEWART_COMPACT_AT", "STEWART_AUTO_GATE",
        "STEWART_KEEP_THOUGHT", "STEWART_UNATTENDED_LEAN", "STEWART_TASK_LANG", "STEWART_TOOL_OUTPUT_MAX", "STEWART_PROGRESS",
        "STEWART_LIMIT_NOTE", "STEWART_AUTO_TEST")


def plan():
    def tc(i, name, args):
        return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
    return [
        {"role": "assistant", "content": None, "reasoning_content": "Plan.\n\nWrite then run.",
         "tool_calls": [tc(1, "write_file", {"path": "out.txt", "content": "hi\n"})]},
        {"role": "assistant", "content": None, "reasoning_content": "Check it.", "tool_calls": [tc(2, "run_shell", {"command": "cat out.txt"})]},
        {"role": "assistant", "content": "Done: out.txt has hi."},
        {"role": "assistant", "content": None, "tool_calls": [tc(3, "run_shell", {"command": "grep -q hi out.txt && echo ok"})]},
        {"role": "assistant", "content": "Done: verified with grep."},
        {"role": "assistant", "content": "Done."},
    ]


def norm(obj, wd: str) -> str:
    s = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    s = s.replace(wd, "<W>").replace(wd.replace("/private", ""), "<W>")
    s = re.sub(r"\d{4}-\d{2}-\d{2}", "<D>", s)
    s = re.sub(r"\d+\.\d+s", "<S>", s)
    return s


class TOnceBytes(unittest.TestCase):
    def test_requests_unchanged(self):
        tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        wd = tmp / "work"
        wd.mkdir()
        env = {k: v for k, v in os.environ.items() if k not in DROP}
        env.update(ENV)
        with mock.patch.dict(os.environ, env, clear=True):
            p = Profile(name="t", path=tmp / "p.toml", system="s",
                        tools=["read_file", "list_dir", "write_file", "edit_file", "search", "glob", "run_shell", "shell_output",
                               "shell_kill", "todo_write"], workdir=wd, max_steps=12, max_tokens=4096)
            b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0,
                        params={"temperature": 0.2, "chat_template_kwargs": {"enable_thinking": True}})
            s = C.ChatSession(p, b, Recorder(tmp / "runs", "chat-t"), FakeUI(), stream=True, mode="auto", unattended=True,
                              lean=True, task=TASK)
            self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
            self.addCleanup(lambda: C.T.close_env(s.env))
            sent, msgs = [], plan()

            def f(backend, messages, tools=None, *a, on_delta=None, on_first=None, **kw):
                sent.append({"messages": messages, "tools": tools, "kw": {k: v for k, v in kw.items()}})
                m = msgs[min(len(sent) - 1, len(msgs) - 1)]
                if on_delta and m.get("reasoning_content"):
                    on_delta("", m["reasoning_content"])
                return {"choices": [{"message": m, "finish_reason": "tool_calls" if m.get("tool_calls") else "stop"}],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 10}}, 0.1
            with mock.patch.object(C, "chat_stream", side_effect=f), mock.patch.object(C, "chat", side_effect=f):
                s.run_once(TASK)
        got = hashlib.sha256(norm(sent, str(wd)).encode()).hexdigest()
        self.assertGreaterEqual(len(sent), 3)
        self.assertEqual(got, GOLDEN, f"chat --once 요청 바이트가 바뀌었다(보낸 요청 {len(sent)}개)")


if __name__ == "__main__":
    unittest.main()
