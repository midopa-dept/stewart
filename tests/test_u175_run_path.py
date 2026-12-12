"""판 175: run 길(engine.run) · 허브 작업자(engine.run 을 작업자로)에도 판 171–174 기능 — chat --once 와 같은 손잡이 · 같은 기본.

- 끝내기 앞 확인: 무인 run 은 기본 켬(STEWART_AUTO_GATE), 사람 있는 run(unattended=False)은 끔. 작업자는 부모의 무인을 따른다.
- 요구 목록 문(STEWART_REQ_PLAN), 생각 예산(STEWART_THINK_BUDGET — 스트리밍으로 걸고, 못 건 요청은 applied = false),
  큰 셸 출력 줄이기(run 길 기본 끔), 상한 앞 알림(걸음 상한).
- chat 의 스트리밍 아닌 차례(--no-stream · 작업자)도 예산을 못 건다는 사건을 한 번 남긴다.
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import bounds as BND, chat as C, engine
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI
from tests.test_u170_unattended import events, r
from tests.test_u174_think_budget import fake

THINK = {"chat_template_kwargs": {"enable_thinking": True}}
CLEAR = ("STEWART_AUTO_GATE", "STEWART_AUTO_TEST", "STEWART_REQ_PLAN", "STEWART_REQ_EVIDENCE", "STEWART_REQ_STRICT",
         "STEWART_REQ_CHECK", "STEWART_REQ_HINTS", "STEWART_THINK_BUDGET", "STEWART_THINK_BUDGET_TIME", "STEWART_TOOL_OUTPUT_MAX",
         "STEWART_PROGRESS", "STEWART_LIMIT_NOTE", "STEWART_COMPACT_AT", "STEWART_COMPACT_TARGET", "STEWART_UNATTENDED")


class Base(unittest.TestCase):
    env: dict = {}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.wd = self.tmp / "work"
        self.wd.mkdir()
        (self.wd / "a.txt").write_text("a")
        p = mock.patch.object(BND, "temp_dirs", lambda: [])
        p.start()
        self.addCleanup(p.stop)
        base = {k: v for k, v in os.environ.items() if k not in CLEAR}
        e = mock.patch.dict(os.environ, {**base, "STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0", "STEWART_RUN_AUTONOMY": "1", **self.env},
                            clear=True)
        e.start()
        self.addCleanup(e.stop)

    def bk(self, think=False):
        return Backend("fake", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0, params=dict(THINK) if think else {})

    def prof(self, tools=("read_file", "write_file", "run_shell", "todo_write"), max_steps=8):
        return Profile(name="t", path=self.tmp / "p.toml", system="s", tools=list(tools), workdir=self.wd, max_steps=max_steps)

    def run_seq(self, seq, prof=None, think=False, **kw):
        sent = []

        def f(backend, messages, *a, **k):
            sent.append(json.loads(json.dumps(messages)))
            return seq[min(len(sent), len(seq)) - 1]
        rec = Recorder(self.tmp / "runs", "t")
        with mock.patch.object(engine, "chat", side_effect=f), mock.patch.object(engine, "chat_stream", side_effect=f):
            s = engine.run(prof or self.prof(), self.bk(think), "일해", rec, **kw)
        return s, sent, events(rec), rec

    def run_plan(self, plan, prof=None, **kw):
        f, calls = fake(plan)
        rec = Recorder(self.tmp / "runs", "t")
        with mock.patch.object(engine, "chat", side_effect=f), mock.patch.object(engine, "chat_stream", side_effect=f):
            s = engine.run(prof or self.prof(), self.bk(True), "일해", rec, **kw)
        return s, calls, events(rec)


class TGate(Base):
    def test_unattended_run_gate_on_by_default(self):
        s, sent, ev, _ = self.run_seq([r("이렇게 할까요?"), r("끝"), r("끝")], unattended=True)
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual([e["gate"] for e in ev if e["kind"] == "auto_gate"], ["ask", "verify", "pass"])
        self.assertEqual(s["gate_returns"], 2)
        self.assertIs(s["autonomy"]["gate"], True)
        self.assertEqual(s["autonomy"]["out_max"], 0)          # run 길은 가벼운 꼴이 아니라 기본 끔
        self.assertNotIn("think_cuts", s)
        self.assertNotIn("reqs", s)
        self.assertTrue(any("[엔진]" in str(m.get("content")) for m in sent[1] if m["role"] == "user"))

    def test_attended_run_unchanged(self):
        s, sent, ev, _ = self.run_seq([r("이렇게 할까요?")], unattended=False)
        self.assertEqual((s["stop_reason"], len(sent)), ("completed", 1))
        self.assertFalse([e for e in ev if e["kind"] == "auto_gate"])
        self.assertNotIn("autonomy", s)

    def test_gate_knob_off(self):
        with mock.patch.dict(os.environ, {"STEWART_AUTO_GATE": "0"}):
            s, sent, ev, _ = self.run_seq([r("이렇게 할까요?")], unattended=True)
        self.assertEqual(len(sent), 1)
        self.assertIs(s["autonomy"]["gate"], False)

    def test_run_autonomy_off(self):   # 한 번에 끄면 판 170 꼴(확인 없음, autonomy.run = false)
        with mock.patch.dict(os.environ, {"STEWART_RUN_AUTONOMY": "0"}):
            s, sent, ev, _ = self.run_seq([r("이렇게 할까요?")], unattended=True)
        self.assertEqual(len(sent), 1)
        self.assertEqual((s["autonomy"]["run"], s["autonomy"]["gate"]), (False, False))

    def test_worker_follows_parent(self):
        for un, n in ((True, 3), (False, 1)):
            sess = C.ChatSession(self.prof(), self.bk(), Recorder(self.tmp / "runs", "c"), FakeUI(), stream=False, mode="auto",
                                 unattended=un)
            self.addCleanup(lambda s=sess: s.rec._ev.closed or s.rec._ev.close())
            s, sent, ev, _ = self.run_seq([r("이렇게 할까요?"), r("끝"), r("끝")], parent={"env": sess.env, "ask_outside": lambda *a: None})
            self.assertEqual(len(sent), n, un)


class TPlan(Base):
    env = {"STEWART_REQ_PLAN": "1", "STEWART_AUTO_GATE": "0"}

    def test_first_write_held_until_todos(self):
        w = ("write_file", {"path": "b.txt", "content": "b"})
        seq = [r(calls=[w]),
               r(calls=[("todo_write", {"items": [{"content": "b.txt 만들기", "status": "in_progress"}]})]),
               r(calls=[w]), r("끝")]
        s, sent, ev, _ = self.run_seq(seq, unattended=True)
        self.assertEqual([e["gate"] for e in ev if e["kind"] == "req_plan"], ["hold", "pass"])
        self.assertTrue((self.wd / "b.txt").exists())
        self.assertEqual(s["req_returns"], 1)
        self.assertIn("reqloop", s["autonomy"])

    def test_attended_no_plan_gate(self):
        s, _, ev, _ = self.run_seq([r(calls=[("write_file", {"path": "b.txt", "content": "b"})]), r("끝")], unattended=False)
        self.assertFalse([e for e in ev if e["kind"] == "req_plan"])
        self.assertTrue((self.wd / "b.txt").exists())


class TBudget(Base):
    env = {"STEWART_THINK_BUDGET": "200", "STEWART_AUTO_GATE": "0", "STEWART_THINK_CUT_MODE": "residual",
           "STEWART_THINKOFF_PREFILL": "0"}   # 판 179: 판 174 끊김 꼴을 본다 · 판 180: 2단 생각 끔도 그대로(앞채움은 test_u180_thinkoff)

    def test_cut_then_answer(self):
        s, calls, ev = self.run_plan([(1000, "안 씀"), (20, "답")], unattended=True)
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual(calls, [None, None])
        cut = [e for e in ev if e["kind"] == "think_budget_cut"]
        self.assertEqual([(c["stage"], c["next"], c["phase"], c["limit"]) for c in cut], [(1, "residual", "first", 400)])
        tb = [e for e in ev if e["kind"] == "think_budget"]
        self.assertEqual([(t["applied"], t["cut"], t["budget"]) for t in tb], [(True, True, 400)])
        self.assertEqual(s["think_cuts"], 1)
        self.assertEqual(s["autonomy"]["think_budget"], {"budget": 200, "time": False})

    def test_residual_over_then_think_off(self):
        s, calls, ev = self.run_plan([(1000, "x"), (1000, "x"), (0, "답")], unattended=True)
        self.assertEqual(calls, [None, None, False])
        self.assertEqual([(c["stage"], c["limit"]) for c in ev if c["kind"] == "think_budget_cut"], [(1, 400), (2, 256)])
        tb = [e for e in ev if e["kind"] == "think_budget"]
        self.assertEqual([(t["applied"], t.get("why")) for t in tb], [(False, "thinking_off")])
        self.assertEqual(s["think_cuts"], 2)

    def test_empty_after_cut(self):
        s, calls, ev = self.run_plan([(1000, "x"), (10, ""), (0, "답")], unattended=True)
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual(calls, [None, None, False])
        er = [e for e in ev if e["kind"] == "empty_retry"]
        self.assertEqual((er[0]["after"], er[0]["next"]), ("think_budget", "think_off"))

    def test_second_step_normal_and_attended_too(self):
        s, calls, ev = self.run_plan([(50, ("tool", "read_file", {"path": "a.txt"})), (50, "답")], unattended=False)
        tb = [e for e in ev if e["kind"] == "think_budget"]
        self.assertEqual([(t["phase"], t["cut"], t["budget"]) for t in tb], [("first", False, 400), ("normal", False, 200)])
        self.assertEqual(s["think_cuts"], 0)

    def test_thinking_off_backend_not_applied(self):
        s, _, ev, _ = self.run_seq([r("답")], unattended=True)
        tb = [e for e in ev if e["kind"] == "think_budget"]
        self.assertEqual([(t["applied"], t["why"]) for t in tb], [(False, "thinking_off")])
        self.assertFalse([e for e in ev if e["kind"] == "think_budget_cut"])

    def test_off_no_events(self):
        with mock.patch.dict(os.environ, {"STEWART_THINK_BUDGET": "0"}):
            s, calls, ev = self.run_plan([(1000, "답")], unattended=True)
        self.assertEqual(calls, [None])
        self.assertFalse([e for e in ev if e["kind"].startswith("think_budget")])
        self.assertNotIn("think_cuts", s)


class TReduce(Base):
    env = {"STEWART_AUTO_GATE": "0"}

    def big(self):
        return [r(calls=[("run_shell", {"command": "python3 -c \"print('x' * 5000)\""})]), r("끝")]

    def test_off_by_default(self):
        s, sent, ev, _ = self.run_seq(self.big(), unattended=True)
        self.assertFalse([e for e in ev if e["kind"] == "output_reduced"])
        self.assertGreater(len(sent[1][-1]["content"]), 5000)

    def test_on_with_knob(self):
        with mock.patch.dict(os.environ, {"STEWART_TOOL_OUTPUT_MAX": "1000"}):
            s, sent, ev, rec = self.run_seq(self.big(), unattended=True)
        red = [e for e in ev if e["kind"] == "output_reduced"]
        self.assertEqual(len(red), 1)
        self.assertTrue(Path(red[0]["saved"]).exists())
        self.assertLess(len(sent[1][-1]["content"]), 3000)
        self.assertEqual(s["outputs_reduced"], 1)
        self.assertEqual(s["autonomy"]["out_max"], 1000)


class TLimit(Base):
    env = {"STEWART_AUTO_GATE": "0"}

    def reads(self):   # 걸음마다 다른 파일(같은 호출 되풀이 감시에 걸리지 않게)
        for i in range(9):
            (self.wd / f"f{i}.txt").write_text(str(i))
        return [r(calls=[("read_file", {"path": f"f{i}.txt"})]) for i in range(9)]

    def test_three_left(self):
        rd = self.reads()
        s, sent, ev, _ = self.run_seq(rd + [r("끝")], prof=self.prof(max_steps=10), unattended=True)
        ln = [e for e in ev if e["kind"] == "limit_note"]
        self.assertEqual([(e["limit"], e["left"]) for e in ln], [("steps", 3)])

    def test_attended_none(self):
        rd = self.reads()
        s, sent, ev, _ = self.run_seq(rd + [r("끝")], prof=self.prof(max_steps=10), unattended=False)
        self.assertFalse([e for e in ev if e["kind"] == "limit_note"])


class TChatNoStream(Base):
    env = {"STEWART_THINK_BUDGET": "200", "STEWART_AUTO_GATE": "0"}

    def test_event_once(self):
        s = C.ChatSession(self.prof(), self.bk(True), Recorder(self.tmp / "runs", "c"), FakeUI(), stream=False, mode="auto")
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        self.addCleanup(lambda: C.T.close_env(s.env))
        f, calls = fake([(1000, ("tool", "read_file", {"path": "a.txt"})), (1000, "답")])
        with mock.patch.object(C, "chat_stream", side_effect=f), mock.patch.object(C, "chat", side_effect=f):
            s.turn("해")
        ev = [json.loads(x) for x in (s.rec.dir / "events.jsonl").read_text().splitlines() if x.strip()]
        tb = [e for e in ev if e["kind"] == "think_budget"]
        self.assertEqual([(t["applied"], t["why"]) for t in tb], [(False, "no_stream")])
        self.assertFalse([e for e in ev if e["kind"] == "think_budget_cut"])


if __name__ == "__main__":
    unittest.main()
