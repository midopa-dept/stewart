"""판 177 A: 생각 잇기(무인 이음 모드)에서도 가까운 되풀이(near)를 센다.

판 171 은 이음에서 near 를 끄고 같은 글(exact)만 끊어, 생각이 길게 간 뒤에야 끊었다(E2 끊을 때 생각 글자 중앙 15,409, P-D0 near 5,911).
- 숫자만 다른 문단 셋(접으면 같은 꼴 — exact 로는 못 잡음)을 흘리면 near 로 끊고 이어 간다(next = continue, 생각 켠 채).
- STEWART_THINK_REPEAT_NEAR=0 이면 판 171 꼴(exact 만) — 끊지 않는다.
- chat 길과 run 길(engine.run) 둘 다.
"""

import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import chat as C, engine
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI

PARAS = "\n\n".join(f"I should look at the input once more and compare it with the expected value {n} before I decide anything." for n in (1, 2, 3, 4, 5))


def fake():
    """첫 요청은 near 되풀이 생각을 흘린다(끊기면 받은 데까지를 e.partial 에). 다음부터는 짧은 생각 + 답."""
    calls = []

    def f(backend, messages, tools=None, *a, on_delta=None, on_first=None, **kw):
        calls.append({"thinking": kw.get("thinking"), "overrides": kw.get("overrides")})
        th = PARAS if len(calls) == 1 else "ok"
        got = ""
        if on_delta and kw.get("thinking") is not False:
            for piece in re.split(r"(?<=\n\n)", th):
                got += piece
                try:
                    on_delta("", piece)
                except Exception as e:  # noqa: BLE001 — chat_stream 처럼
                    e.partial = {"reasoning_content": got}
                    raise
        return {"choices": [{"message": {"role": "assistant", "content": "답", "reasoning_content": th}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 7}}, 0.1
    return f, calls


class Base(unittest.TestCase):
    env: dict = {}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        e = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0", "STEWART_AUTO_GATE": "0",
                                         "STEWART_RUN_AUTONOMY": "1", "STEWART_THINK_REPEAT_CUT": "3", **self.env})
        e.start()
        self.addCleanup(e.stop)
        self.bk = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0,
                          params={"chat_template_kwargs": {"enable_thinking": True}})
        self.prof = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file"], workdir=self.tmp, max_steps=6)

    def chat_path(self):
        f, calls = fake()
        s = C.ChatSession(self.prof, self.bk, Recorder(self.tmp / "runs", "c"), FakeUI(), stream=True, mode="auto", unattended=True)
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        self.addCleanup(lambda: C.T.close_env(s.env))
        self.assertTrue(s.keep)
        with mock.patch.object(C, "chat_stream", side_effect=f), mock.patch.object(C, "chat", side_effect=f):
            s.turn("해")
        ev = [json.loads(x) for x in (s.rec.dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        return calls, ev

    def run_path(self):
        f, calls = fake()
        rec = Recorder(self.tmp / "runs", "r")
        with mock.patch.object(engine, "chat_stream", side_effect=f), mock.patch.object(engine, "chat", side_effect=f):
            engine.run(self.prof, self.bk, "해", rec, unattended=True)
        ev = [json.loads(x) for x in (rec.dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        return calls, ev


class TNearOn(Base):
    def check(self, calls, ev):
        cut = [e for e in ev if e["kind"] == "think_repeat_cut"]
        self.assertEqual([(c["rule"], c["next"]) for c in cut], [("near", "continue")])
        self.assertGreater(cut[0]["kept_chars"], 0)
        self.assertNotEqual(calls[1]["thinking"], False)   # 생각 켠 채 잇는다

    def test_chat(self):
        self.check(*self.chat_path())

    def test_run(self):
        self.check(*self.run_path())


class TNearOff(Base):
    env = {"STEWART_THINK_REPEAT_NEAR": "0"}   # 판 171 꼴

    def test_chat(self):
        calls, ev = self.chat_path()
        self.assertFalse([e for e in ev if e["kind"] == "think_repeat_cut"])
        self.assertEqual(len(calls), 1)

    def test_run(self):
        calls, ev = self.run_path()
        self.assertFalse([e for e in ev if e["kind"] == "think_repeat_cut"])


if __name__ == "__main__":
    unittest.main()
