"""판 177 C: 큰 인자 상한(STEWART_ARG_CAP, 기본 0 = 끔).

- 끔: 긴 명령도 그대로 돈다(사건 없음).
- 켬(1500): 1,600자 명령은 돌리지 않고 알림을 돌려준다(arg_cap action=return). 같은 명령을 다시 보내면 돈다(pass).
  다른 긴 명령은 차례당 2번까지만 돌려주고 셋째부터는 돌린다(turn_max).
- write_file 로 이미 쓴 경로를 줄 70% 넘게 같게 통째 다시 쓰면 쓰기는 하고 edit_file 알림을 붙인다. 처음 쓰기 · 다른 내용에는 없다.
- chat 길과 engine.run 길 둘 다.
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import argcap as AC, chat as C, engine
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI
from tests.test_u170_unattended import r


def long_cmd(tag: str) -> str:
    return f"echo {tag} # " + "x" * 1600


BODY = "\n".join(f"line {i}" for i in range(20)) + "\n"
BODY2 = BODY.replace("line 7", "line seven")          # 19/20 줄 같음
OTHER = "\n".join(f"other {i}" for i in range(20)) + "\n"


class TFns(unittest.TestCase):
    def test_env(self):
        self.assertEqual(AC.cap_from_env({}), 0)
        self.assertEqual(AC.cap_from_env({AC.ENV: "1500"}), 1500)
        self.assertEqual(AC.cap_from_env({AC.ENV: "off"}), 0)
        self.assertFalse(AC.ArgCap(0, ".").on)

    def test_same_lines(self):
        self.assertAlmostEqual(AC.same_lines(BODY, BODY2), 19 / 20)
        self.assertEqual(AC.same_lines(BODY, OTHER), 0.0)
        self.assertEqual(AC.same_lines("", BODY), 0.0)

    def test_off_does_nothing(self):
        a = AC.ArgCap(0, ".")
        self.assertEqual(a.shell(long_cmd("a")), (None, None))
        self.assertIsNone(a.summary())


class Base(unittest.TestCase):
    env: dict = {AC.ENV: "1500"}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.wd = self.tmp / "work"
        self.wd.mkdir()
        e = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0", "STEWART_AUTO_GATE": "0",
                                         "STEWART_RUN_AUTONOMY": "0", **self.env})
        e.start()
        self.addCleanup(e.stop)
        self.prof = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file", "write_file", "edit_file", "run_shell"],
                            workdir=self.wd, max_steps=10)
        self.bk = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0)

    def chat(self, seq):
        s = C.ChatSession(self.prof, self.bk, Recorder(self.tmp / "runs", "c"), FakeUI(), stream=False, mode="auto", unattended=True)
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        self.addCleanup(lambda: C.T.close_env(s.env))
        with mock.patch.object(C, "chat", side_effect=seq), mock.patch.object(C, "chat_stream", side_effect=seq):
            s.turn("해")
        tools = [m["content"] for m in s.messages if m["role"] == "tool"]
        ev = [json.loads(x) for x in (s.rec.dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        return tools, [e for e in ev if e["kind"] == "arg_cap"], s.summary()

    def go(self, seq):
        rec = Recorder(self.tmp / "runs", "r")
        with mock.patch.object(engine, "chat", side_effect=seq), mock.patch.object(engine, "chat_stream", side_effect=seq):
            res = engine.run(self.prof, self.bk, "해", rec, unattended=True)
        ev = [json.loads(x) for x in (rec.dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        msgs = json.loads((rec.dir / "messages.json").read_text(encoding="utf-8")) if (rec.dir / "messages.json").exists() else []
        return [m["content"] for m in msgs if m.get("role") == "tool"], [e for e in ev if e["kind"] == "arg_cap"], res


class TChat(Base):
    def test_return_then_pass(self):
        tools, ev, summ = self.chat([r(calls=[("run_shell", {"command": long_cmd("a")})]),
                                     r(calls=[("run_shell", {"command": long_cmd("a")})]), r("끝")])
        self.assertIn("돌리지 않았다", tools[0])
        self.assertIn("write_file", tools[0])
        self.assertIn("[exit 0]", tools[1])
        self.assertEqual([(e["action"], e["chars"]) for e in ev], [("return", len(long_cmd("a"))), ("pass", len(long_cmd("a")))])
        self.assertEqual(summ["arg_cap"], {"return": 1, "pass": 1, "hint": 0, "cap": 1500})

    def test_turn_max(self):
        tools, ev, _ = self.chat([r(calls=[("run_shell", {"command": long_cmd(t)})]) for t in "abc"] + [r("끝")])
        self.assertEqual([e["action"] for e in ev], ["return", "return", "pass"])
        self.assertEqual(ev[2]["why"], "turn_max")
        self.assertIn("[exit 0]", tools[2])

    def test_short_untouched(self):
        tools, ev, _ = self.chat([r(calls=[("run_shell", {"command": "echo hi"})]), r("끝")])
        self.assertEqual(ev, [])
        self.assertIn("[exit 0]", tools[0])

    def test_rewrite_hint(self):
        tools, ev, summ = self.chat([r(calls=[("write_file", {"path": "a.txt", "content": BODY})]),
                                     r(calls=[("write_file", {"path": "a.txt", "content": BODY2})]),
                                     r(calls=[("write_file", {"path": "a.txt", "content": BODY})]),     # 같은 차례 같은 경로는 한 번만
                                     r(calls=[("write_file", {"path": "b.txt", "content": BODY})]),
                                     r(calls=[("write_file", {"path": "b.txt", "content": OTHER})]),   # 다른 내용
                                     r("끝")])
        self.assertNotIn("edit_file", tools[0])
        self.assertIn("edit_file 로 바뀐 곳만", tools[1])
        self.assertNotIn("edit_file 로 바뀐 곳만", tools[2])
        self.assertNotIn("edit_file 로 바뀐 곳만", tools[4])
        self.assertEqual([(e["action"], e["same_pct"]) for e in ev], [("hint", 95)])
        self.assertEqual((self.wd / "a.txt").read_text(), BODY)   # 쓰기는 했다
        self.assertEqual(summ["arg_cap"]["hint"], 1)


class TChatOff(Base):
    env = {}

    def test_off(self):
        tools, ev, summ = self.chat([r(calls=[("run_shell", {"command": long_cmd("a")})]),
                                     r(calls=[("write_file", {"path": "a.txt", "content": BODY})]),
                                     r(calls=[("write_file", {"path": "a.txt", "content": BODY2})]), r("끝")])
        self.assertIn("[exit 0]", tools[0])
        self.assertNotIn("edit_file", tools[2])
        self.assertEqual(ev, [])
        self.assertNotIn("arg_cap", summ)


class TRun(Base):
    def test_return_then_pass_and_hint(self):
        tools, ev, res = self.go([r(calls=[("run_shell", {"command": long_cmd("a")})]),
                                  r(calls=[("run_shell", {"command": long_cmd("a")})]),
                                  r(calls=[("write_file", {"path": "a.txt", "content": BODY})]),
                                  r(calls=[("write_file", {"path": "a.txt", "content": BODY2})]), r("끝")])
        self.assertEqual([e["action"] for e in ev], ["return", "pass", "hint"])
        self.assertEqual((self.wd / "a.txt").read_text(), BODY2)
        self.assertIn("돌리지 않았다", tools[0])
        self.assertIn("[exit 0]", tools[1])
        self.assertIn("edit_file 로 바뀐 곳만", tools[3])
        self.assertEqual(res["arg_cap"], {"return": 1, "pass": 1, "hint": 1, "cap": 1500})


class TRunOff(Base):
    env = {}

    def test_off(self):
        _, ev, _ = self.go([r(calls=[("run_shell", {"command": long_cmd("a")})]), r("끝")])
        self.assertEqual(ev, [])


if __name__ == "__main__":
    unittest.main()
