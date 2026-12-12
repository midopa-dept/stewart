"""판 174: 걸음당 생각 예산(thinkbudget.py) — 예산에서 끊고 그때까지의 생각을 넣어 다음 행동으로, 같은 걸음에 예산 한 번,
끊은 뒤 빈 답은 생각 끈 채 한 번 더, 시간 몫에 따라 줄임(시간 예산이 있는 차례만), 손잡이 기본 끔."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import chat as C
from stewart import thinkbudget as TBG
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI


class TFns(unittest.TestCase):
    def test_settings(self):
        self.assertEqual(TBG.settings({}), {"budget": 0, "time": False, "ignored": []})
        s = TBG.settings({TBG.ENV_BUDGET: "2000", TBG.ENV_TIME: "1"})
        self.assertEqual((s["budget"], s["time"]), (2000, True))
        self.assertEqual(TBG.settings({TBG.ENV_BUDGET: "abc"})["ignored"], [TBG.ENV_BUDGET])
        self.assertEqual(TBG.settings({TBG.ENV_BUDGET: "50"})["budget"], 0)
        self.assertEqual(TBG.settings({TBG.ENV_BUDGET: "0"})["budget"], 0)

    def test_phase(self):
        self.assertEqual(TBG.phase_budget(2000, True, 0.9), (4000, "first"))
        self.assertEqual(TBG.phase_budget(2000, False, None), (2000, "normal"))
        self.assertEqual(TBG.phase_budget(2000, False, 0.49), (2000, "normal"))
        self.assertEqual(TBG.phase_budget(2000, False, 0.5), (1500, "t50"))
        self.assertEqual(TBG.phase_budget(2000, False, 0.75), (1000, "t75"))
        self.assertEqual(TBG.residual(2000), 500)
        self.assertEqual(TBG.residual(400), 256)

    def test_watch(self):
        w = TBG.BudgetWatch(10)
        for _ in range(9):
            w.feed("a")
        with self.assertRaises(TBG.ThinkBudget) as cm:
            w.feed("a")
        self.assertEqual(cm.exception.info["used"], 10)
        w = TBG.BudgetWatch(100)
        with self.assertRaises(TBG.ThinkBudget):
            w.feed("x" * 300)   # 조각 하나에 글자가 많으면 글자/2.65 로
        w = TBG.BudgetWatch(5)
        w.feed("")              # 본문 조각은 세지 않는다
        self.assertEqual(w.used(), 0)


def fake(plan):
    """chat · chat_stream 대역. plan[i] = (생각 조각 수, 답) — 답은 글 · ("tool", 이름, 인자) · "" (빈 답).
    생각 켬이면 조각("xx")을 흘리고, on_delta 가 끊으면 받은 데까지를 e.partial 에 붙여 올린다. calls: thinking 목록."""
    calls = []

    def f(backend, messages, tools=None, *a, on_delta=None, on_first=None, **kw):
        i = len(calls)
        calls.append(kw.get("thinking"))
        n, ans = plan[min(i, len(plan) - 1)]
        got = ""
        if kw.get("thinking") is not False:
            for _ in range(n):
                got += "xx"
                if on_delta:
                    try:
                        on_delta("", "xx")
                    except Exception as e:  # noqa: BLE001 — chat_stream 처럼
                        e.partial = {"reasoning_content": got}
                        raise
        msg = {"role": "assistant", "content": None}
        if got:
            msg["reasoning_content"] = got
        if isinstance(ans, tuple):
            msg["tool_calls"] = [{"id": f"c{i}", "type": "function", "function": {"name": ans[1], "arguments": json.dumps(ans[2])}}]
            fr = "tool_calls"
        else:
            msg["content"] = ans
            fr = "stop"
        return {"choices": [{"message": msg, "finish_reason": fr}], "usage": {"prompt_tokens": 10, "completion_tokens": 7}}, 0.1
    return f, calls


class Base(unittest.TestCase):
    env = {"STEWART_REFLECT": "0"}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        (self.tmp / "a.txt").write_text("a")
        p = mock.patch.dict(os.environ, self.env)
        p.start()
        self.addCleanup(p.stop)

    def sess(self):
        p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file"], workdir=self.tmp, max_steps=6)
        b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0, params={"chat_template_kwargs": {"enable_thinking": True}})
        s = C.ChatSession(p, b, Recorder(self.tmp / "runs", "c"), FakeUI(), stream=True, mode="auto")
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        self.addCleanup(lambda: C.T.close_env(s.env))
        return s

    def go(self, s, plan, text="해"):
        f, calls = fake(plan)
        with mock.patch.object(C, "chat_stream", side_effect=f), mock.patch.object(C, "chat", side_effect=f):
            reason = s.turn(text)
        return reason, calls, [json.loads(x) for x in (s.rec.dir / "events.jsonl").read_text().splitlines() if x.strip()]


class TOff(Base):
    def test_off(self):
        s = self.sess()
        self.assertEqual(s.tbg["budget"], 0)
        reason, calls, ev = self.go(s, [(5000, "답")])
        self.assertEqual((reason, calls), ("answered", [None]))
        self.assertFalse([e for e in ev if e["kind"].startswith("think_budget")])
        self.assertNotIn("think_cuts", s.summary())


class TCut(Base):
    env = {"STEWART_REFLECT": "0", TBG.ENV_BUDGET: "200"}

    def test_cut_then_answer(self):
        s = self.sess()
        reason, calls, ev = self.go(s, [(1000, "안 씀"), (20, "답")])
        self.assertEqual(reason, "answered")
        self.assertEqual(calls, [None, None])   # 끊고 생각 켠 채 한 번 이음
        note = [m["content"] for m in s.messages if m["role"] == "user" and "예산(400" in str(m["content"])]
        self.assertEqual(len(note), 1)          # 첫 걸음은 × 2
        self.assertIn("<앞 생각>", note[0])
        cut = [e for e in ev if e["kind"] == "think_budget_cut"]
        self.assertEqual([(c["stage"], c["next"], c["phase"]) for c in cut], [(1, "residual", "first")])
        tb = [e for e in ev if e["kind"] == "think_budget"]
        self.assertEqual([(t["budget"], t["phase"], t["cut"], t["used"], t["answer_tokens"]) for t in tb],
                         [(400, "first", True, 400, 7)])
        self.assertEqual(s.summary()["think_cuts"], 1)

    def test_residual_over_then_think_off(self):
        s = self.sess()
        reason, calls, ev = self.go(s, [(1000, "x"), (1000, "x"), (0, "답")])
        self.assertEqual(calls, [None, None, False])   # 같은 걸음에서 두 번째로 넘으면 생각 끔
        cut = [e for e in ev if e["kind"] == "think_budget_cut"]
        self.assertEqual([(c["stage"], c["limit"]) for c in cut], [(1, 400), (2, 256)])
        self.assertEqual(s.summary()["think_cuts"], 2)

    def test_empty_after_cut_goes_think_off(self):
        s = self.sess()
        reason, calls, ev = self.go(s, [(1000, "x"), (10, ""), (0, "답")])
        self.assertEqual(reason, "answered")
        self.assertEqual(calls, [None, None, False])
        er = [e for e in ev if e["kind"] == "empty_retry"]
        self.assertEqual((er[0]["after"], er[0]["next"]), ("think_budget", "think_off"))

    def test_under_budget_no_cut(self):
        s = self.sess()
        reason, calls, ev = self.go(s, [(50, ("tool", "read_file", {"path": "a.txt"})), (50, "답")])
        tb = [e for e in ev if e["kind"] == "think_budget"]
        self.assertEqual([(t["phase"], t["cut"], t["budget"]) for t in tb], [("first", False, 400), ("normal", False, 200)])
        self.assertEqual(tb[0]["used"], TBG.est(100))
        self.assertEqual(s.summary()["think_cuts"], 0)


class TTime(Base):
    env = {"STEWART_REFLECT": "0", TBG.ENV_BUDGET: "2000", TBG.ENV_TIME: "1"}

    def test_no_time_budget_no_shrink(self):
        s = self.sess()
        self.assertIsNone(s.time_budget)
        _, _, ev = self.go(s, [(5, ("tool", "read_file", {"path": "a.txt"})), (5, "답")])
        self.assertEqual([t["phase"] for t in ev if t["kind"] == "think_budget"], ["first", "normal"])

    def test_shrinks_with_time(self):
        s = self.sess()
        tb = mock.Mock(seconds=100.0, soft_s=100.0)
        tb.used.return_value = 80.0
        tb.over.return_value = False
        s.time_budget = tb
        s._tb_fit = lambda kw, step: kw   # 생성 상한 줄이기(판 128)는 이 시험의 몫이 아니다
        _, _, ev = self.go(s, [(5, ("tool", "read_file", {"path": "a.txt"})), (5, "답")])
        self.assertEqual([(t["phase"], t["budget"]) for t in ev if t["kind"] == "think_budget"], [("first", 4000), ("t75", 1000)])


class TEnglish(Base):
    env = {"STEWART_REFLECT": "0", TBG.ENV_BUDGET: "200", "STEWART_PROMPT_LANG": "en"}

    def test_note_en(self):
        s = self.sess()
        self.go(s, [(1000, "x"), (5, "done")])
        self.assertTrue(any(str(m.get("content") or "").startswith("[engine] This step's thinking reached its budget (400")
                            for m in s.messages if m["role"] == "user"))


if __name__ == "__main__":
    unittest.main()
