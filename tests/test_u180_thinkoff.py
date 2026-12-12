"""판 180 A: 엔진이 생각을 끄던 마지막 길 다섯을 판 179 꼴 B 앞채움(받은 생각을 닫아 assistant 앞에 싣는 것)으로 바꾼다.

설계 내부 기록(승인 12-08). 길: A1 budget_stage2(남은 몫도 넘음) · A2 repeat(되풀이 마지막 단,
이음 끔일 때) · A3 budget_empty(끊은 뒤 빈 답) · A4 empty_stop(이음 다 쓴 뒤 빈 멈춤) · A5 empty_length(이음 다 쓴 뒤 빈 잘림).
- 손잡이 STEWART_THINKOFF_PREFILL: 무인 기본 last(위 다섯만) · first(판 171 이음 자리에서도 앞채움 먼저) · 0(판 179 그대로).
  사람 있는 차례는 끔. run 길은 STEWART_RUN_AUTONOMY 아래.
- 안전 길: 앞채움 요청이 오류 · 빈 답이면 그 걸음은 옛 길(생각 끔 + 그 길의 알림, 이음 자리면 판 171 이음). 4xx 면 이 세션은 끔.
  한 걸음에 앞채움 실패는 한 번 — 판 179 예산 앞채움이 실패한 걸음에도 A 를 걸지 않는다.
- 받은 생각이 비었으면 옛 길.
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import autonomy as AU, bounds as BND, engine, thinkbudget as TBG
from stewart.backend import BackendError
from stewart.config import Backend, Profile
from stewart.engine import EMPTY_NOTE, LENGTH_NOTE, REPEAT_THINK_NOTE
from stewart.record import Recorder
from tests import u179_harness as H
from tests.test_u170_unattended import events
from tests.test_u180_bytes import LONG2

ENV = {"STEWART_AUTO_GATE": "0", "STEWART_CHECK_ON_STOP": "0"}
E1 = {"role": "assistant", "content": "", "reasoning_content": "First idea about the file.\n\nThen answer."}
E2 = {"role": "assistant", "content": "", "reasoning_content": "Second idea: just say it."}
EN = {"role": "assistant", "content": ""}   # 생각도 없는 빈 답
DONE = {"role": "assistant", "content": "Done."}
TASK = "Say what the file is."


def thinking(r):
    return [q["kw"].get("thinking") for q in r["sent"]]


def ev(r, kind):
    return H.kinds(r, kind)


class TMode(unittest.TestCase):
    def test_mode(self):
        self.assertEqual(TBG.thinkoff_mode({}, unattended=True), "last")
        self.assertEqual(TBG.thinkoff_mode({TBG.ENV_THINKOFF: "first"}, unattended=True), "first")
        for v in ("0", "off", "false", "no"):
            self.assertEqual(TBG.thinkoff_mode({TBG.ENV_THINKOFF: v}, unattended=True), "off")
        self.assertEqual(TBG.thinkoff_mode({TBG.ENV_THINKOFF: "first"}, unattended=False), "off")   # 사람 있는 차례는 끔


class TChat(unittest.TestCase):
    """chat --once(무인 · 스트리밍) 길."""

    def test_a4_empty_stop_prefill(self):
        r = H.run([E1, E2, DONE, DONE, DONE], TASK, env=ENV)
        self.assertEqual(r["prefills"], [2])
        self.assertNotIn(False, thinking(r))                                          # 생각을 끄지 않는다
        self.assertEqual([e.get("next") for e in ev(r, "empty_retry")], ["continue", "prefill"])
        pre = r["sent"][2]["messages"][-1]
        self.assertEqual(pre, TBG.prefill(E2["reasoning_content"]))
        self.assertNotIn(EMPTY_NOTE, json.dumps(r["sent"][2]["messages"], ensure_ascii=False))   # 알림 대신 앞채움
        self.assertEqual([(e["path"], e["ok"]) for e in ev(r, "think_off_prefill")], [("empty_stop", True)])
        self.assertFalse([m for m in r["messages"] if m.get("role") == "assistant" and str(m.get("content") or "").startswith("<think>")])
        self.assertEqual(r["summary"].get("think_off_prefills"), 1)

    def test_fallback_empty_goes_think_off(self):
        r = H.run([E1, E2, EN, DONE, DONE, DONE], TASK, env=ENV)
        self.assertEqual(r["prefills"], [2])
        self.assertEqual(thinking(r)[3], False)                                       # 옛 길: 생각 끔
        self.assertEqual(r["sent"][3]["messages"][-1], {"role": "user", "content": AU.tr("en", EMPTY_NOTE)})
        self.assertEqual([(e["ok"], e["why"], e["fallback"]) for e in ev(r, "think_off_prefill")], [(False, "empty", "think_off")])

    def test_fallback_5xx(self):
        r = H.run([E1, E2, DONE, DONE, DONE], TASK, env=ENV, prefill_ok=500)
        self.assertEqual(len(r["prefills"]), 1)
        self.assertEqual(thinking(r)[-1 if len(r["sent"]) == 4 else 3], False)
        e = ev(r, "think_off_prefill")
        self.assertEqual([(x["ok"], x["why"], x["status"], x["session_off"]) for x in e], [(False, "error", 500, False)])

    def test_fallback_4xx_session_off(self):
        r = H.run([E1, E2, DONE, DONE, DONE], TASK, env=ENV, prefill_ok=400)
        e = ev(r, "think_off_prefill")
        self.assertEqual([(x["ok"], x["status"], x["session_off"]) for x in e], [(False, 400, True)])
        self.assertIn(False, thinking(r))

    def test_first_mode(self):
        r = H.run([E1, DONE, DONE, DONE], TASK, env={**ENV, TBG.ENV_THINKOFF: "first"})
        self.assertEqual(r["prefills"], [1])
        self.assertEqual([e.get("next") for e in ev(r, "empty_retry")], ["prefill"])
        self.assertEqual([(e["path"], e["ok"]) for e in ev(r, "think_off_prefill")], [("cont_empty", True)])
        self.assertNotIn(False, thinking(r))

    def test_first_mode_fallback_is_171_continue(self):
        r = H.run([E1, EN, E2, DONE, DONE, DONE], TASK, env={**ENV, TBG.ENV_THINKOFF: "first"})
        self.assertEqual(r["prefills"], [1])
        self.assertEqual([(e["ok"], e["fallback"]) for e in ev(r, "think_off_prefill")], [(False, "continue")])
        self.assertIsNot(thinking(r)[2], False)                                       # 판 171 이음 — 생각 켬
        self.assertIn("Then answer.", r["sent"][2]["messages"][-1]["content"])        # 받은 생각을 알림으로
        self.assertEqual(thinking(r)[3], False)   # 이음을 다 썼고 앞채움은 이 걸음에 이미 실패 — 옛 생각 끔

    def test_off_knob_old_path(self):
        r = H.run([E1, E2, DONE, DONE, DONE], TASK, env={**ENV, TBG.ENV_THINKOFF: "0"})
        self.assertEqual(r["prefills"], [])
        self.assertEqual(thinking(r)[2], False)
        self.assertFalse(ev(r, "think_off_prefill"))

    def test_attended_old_path(self):
        r = H.run([E1, DONE, DONE], TASK, env=ENV, unattended=False)
        self.assertEqual(r["prefills"], [])
        self.assertEqual(thinking(r)[1], False)

    def test_no_thought_old_path(self):
        r = H.run([EN, DONE, DONE, DONE], TASK, env=ENV)
        self.assertEqual(r["prefills"], [])
        self.assertEqual(thinking(r)[1], False)

    def test_a2_repeat_prefill(self):
        para = "I will check the file again to be sure it is right."
        rep = {"role": "assistant", "content": "", "reasoning_content": "Start.\n\n" + "\n\n".join([para] * 6)}
        r = H.run([rep, DONE, DONE, DONE], TASK, env={**ENV, "STEWART_KEEP_THOUGHT": "0", "STEWART_THINK_REPEAT_CUT": "3",
                                                     "STEWART_THINK_REPEAT_RETRY": "0"})
        self.assertEqual([e["next"] for e in ev(r, "think_repeat_cut")], ["prefill"])
        self.assertEqual(r["prefills"], [1])
        self.assertNotIn(False, thinking(r))
        body = TBG.prefill_think(r["sent"][1]["messages"][-1])
        self.assertEqual(body.count(para), 1)                                         # 되풀이 문단은 한 번
        self.assertNotIn(AU.tr("en", REPEAT_THINK_NOTE), json.dumps(r["sent"][1]["messages"], ensure_ascii=False))   # 알림 대신 앞채움
        self.assertEqual([(e["path"], e["ok"]) for e in ev(r, "think_off_prefill")], [("repeat", True)])

    def test_a1_budget_stage2_prefill(self):
        from tests.test_u180_bytes import S6, TASK5
        env = {**ENV, "STEWART_THINK_BUDGET": "2000", "STEWART_THINK_BUDGET_TIME": "1", "STEWART_THINK_CUT_MODE": "residual"}
        r = H.run(S6, TASK5, env=env)
        self.assertIn(("residual", "prefill"), [tuple(x["next"] for x in ev(r, "think_budget_cut")[i:i + 2])
                                               for i in range(len(ev(r, "think_budget_cut")) - 1)])
        self.assertEqual([(e["path"], e["ok"]) for e in ev(r, "think_off_prefill")], [("budget_stage2", True)])
        self.assertNotIn(False, thinking(r))

    def test_no_a_after_failed_179_prefill(self):   # 판 179 예산 앞채움이 빈 답으로 실패한 걸음 — A 를 다시 걸지 않는다
        from tests.test_u180_bytes import S5, TASK5
        env = {**ENV, "STEWART_THINK_BUDGET": "2000", "STEWART_THINK_BUDGET_TIME": "1"}
        r = H.run(S5, TASK5, env=env)
        self.assertEqual([e["ok"] for e in ev(r, "think_budget_prefill")][:1], [False])
        self.assertFalse(ev(r, "think_off_prefill"))
        self.assertIn(False, thinking(r))


def fake(plan):
    """run 길 대역: plan[i] = {"think": 생각, "ans": 글 | ("tool", 이름, 인자), "fr": 끝 이유, "err": 상태(앞채움 요청이면 올림)}.
    마지막 메시지가 assistant 면 앞채움으로 세고 생각 없이 답한다(판 184: "reopen": True 면 앞채움에도 생각을 다시 연다). 생각은 문단마다 on_delta 로 흘린다."""
    calls, prefills = [], []

    def f(backend, messages, tools=None, *a, on_delta=None, on_first=None, **kw):
        i = len(calls)
        calls.append(kw.get("thinking"))
        p = plan[min(i, len(plan) - 1)]
        is_pre = bool(messages) and messages[-1].get("role") == "assistant"
        if is_pre:
            prefills.append(i)
            if p.get("err"):
                raise BackendError("prefill refused", status=p["err"])
        th = "" if ((is_pre and not p.get("reopen")) or kw.get("thinking") is False) else p.get("think", "")   # reopen: 판 184
        got = ""
        if th and on_delta:
            for piece in th.split("\n\n"):
                got += piece + "\n\n"
                try:
                    on_delta("", piece + "\n\n")
                except Exception as e:  # noqa: BLE001 — chat_stream 처럼 받은 데까지를 붙여 올린다
                    e.partial = {"reasoning_content": got}
                    raise
        msg = {"role": "assistant", "content": None}
        ans = p.get("ans", "")
        if isinstance(ans, tuple):
            msg["tool_calls"] = [{"id": f"c{i}", "type": "function", "function": {"name": ans[1], "arguments": json.dumps(ans[2])}}]
        else:
            msg["content"] = ans
        if th:
            msg["reasoning_content"] = th
        fr = p.get("fr") or ("tool_calls" if isinstance(ans, tuple) else "stop")
        return {"choices": [{"message": msg, "finish_reason": fr}], "usage": {"prompt_tokens": 10, "completion_tokens": 7}}, 0.1
    return f, calls, prefills


class TRun(unittest.TestCase):
    """run 길(engine.run, 무인 · STEWART_RUN_AUTONOMY=1)."""
    env = {"STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0", "STEWART_RUN_AUTONOMY": "1", "STEWART_AUTO_GATE": "0",
           "STEWART_AUTO_TEST": "0", "STEWART_PROGRESS": "0", "STEWART_LIMIT_NOTE": "0"}
    CLEAR = ("STEWART_THINK_BUDGET", "STEWART_THINK_BUDGET_TIME", "STEWART_THINK_CUT_MODE", "STEWART_THINKOFF_PREFILL",
             "STEWART_THINK_REPEAT_CUT", "STEWART_THINK_REPEAT_RETRY", "STEWART_KEEP_THOUGHT", "STEWART_UNATTENDED",
             "STEWART_REQ_PLAN", "STEWART_THINK_BUDGET_SECS", "STEWART_COMPACT_AT")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.wd = self.tmp / "work"
        self.wd.mkdir()
        p = mock.patch.object(BND, "temp_dirs", lambda: [])
        p.start()
        self.addCleanup(p.stop)
        base = {k: v for k, v in os.environ.items() if k not in self.CLEAR}
        e = mock.patch.dict(os.environ, {**base, **self.env}, clear=True)
        e.start()
        self.addCleanup(e.stop)

    def go(self, plan, env=None, unattended=True):
        f, calls, pre = fake(plan)
        rec = Recorder(self.tmp / "runs", "t")
        prof = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file", "run_shell"], workdir=self.wd, max_steps=6)
        b = Backend("fake", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0,
                    params={"chat_template_kwargs": {"enable_thinking": True}})
        with mock.patch.dict(os.environ, env or {}), mock.patch.object(engine, "chat", side_effect=f), \
                mock.patch.object(engine, "chat_stream", side_effect=f):
            s = engine.run(prof, b, "일해", rec, unattended=unattended)
        return s, calls, pre, events(rec)

    T1 = {"think": "Look at a.txt first.\n\nThen answer.", "ans": ""}
    T2 = {"think": "Decided: answer now.", "ans": ""}
    OK = {"think": "", "ans": "답"}

    def test_a4_empty_stop(self):
        s, calls, pre, ev = self.go([self.T1, self.T2, self.OK])
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual(pre, [2])
        self.assertNotIn(False, calls)
        self.assertEqual([e.get("next") for e in ev if e["kind"] == "empty_retry"], ["continue", "prefill"])
        self.assertEqual([(e["path"], e["ok"]) for e in ev if e["kind"] == "think_off_prefill"], [("empty_stop", True)])
        self.assertEqual(s.get("think_off_prefills"), 1)

    def test_a5_empty_length(self):
        L1, L2 = {**self.T1, "fr": "length"}, {**self.T2, "fr": "length"}
        s, calls, pre, ev = self.go([L1, L2, self.OK])
        self.assertEqual(pre, [2])
        self.assertNotIn(False, calls)
        self.assertEqual([e.get("next") for e in ev if e["kind"] == "length_retry"], ["continue", "prefill"])
        self.assertEqual([(e["path"], e["ok"]) for e in ev if e["kind"] == "think_off_prefill"], [("empty_length", True)])

    def test_a3_budget_empty(self):
        env = {"STEWART_THINK_BUDGET": "200", "STEWART_THINK_CUT_MODE": "residual"}
        s, calls, pre, ev = self.go([{"think": LONG2, "ans": "x"}, {"think": "short.", "ans": ""}, self.OK], env=env)
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual(pre, [2])
        self.assertNotIn(False, calls)
        er = [e for e in ev if e["kind"] == "empty_retry"]
        self.assertEqual((er[0]["after"], er[0]["next"]), ("think_budget", "prefill"))
        self.assertEqual([(e["path"], e["ok"]) for e in ev if e["kind"] == "think_off_prefill"], [("budget_empty", True)])

    def test_a1_budget_stage2(self):
        env = {"STEWART_THINK_BUDGET": "200", "STEWART_THINK_CUT_MODE": "residual"}
        s, calls, pre, ev = self.go([{"think": LONG2, "ans": "x"}, {"think": LONG2, "ans": "x"}, self.OK], env=env)
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual([c["next"] for c in ev if c["kind"] == "think_budget_cut"], ["residual", "prefill"])
        self.assertEqual(pre, [2])
        self.assertNotIn(False, calls)
        self.assertEqual([(e["path"], e["ok"]) for e in ev if e["kind"] == "think_off_prefill"], [("budget_stage2", True)])

    def test_a2_repeat(self):
        para = "I will check the file again to be sure it is right."
        env = {"STEWART_KEEP_THOUGHT": "0", "STEWART_THINK_REPEAT_CUT": "3", "STEWART_THINK_REPEAT_RETRY": "0"}
        s, calls, pre, ev = self.go([{"think": "Start.\n\n" + "\n\n".join([para] * 6), "ans": "x"}, self.OK], env=env)
        self.assertEqual([e["next"] for e in ev if e["kind"] == "think_repeat_cut"], ["prefill"])
        self.assertEqual(pre, [1])
        self.assertNotIn(False, calls)
        self.assertEqual([(e["path"], e["ok"]) for e in ev if e["kind"] == "think_off_prefill"], [("repeat", True)])

    def test_a1_no_note_then_fallback_note(self):   # 앞채움 요청엔 판 174 알림이 없고(생각이 두 번 들어가지 않게), 실패하면 그 알림으로
        env = {"STEWART_THINK_BUDGET": "200", "STEWART_THINK_CUT_MODE": "residual"}
        sent = []
        f0, calls, pre = fake([{"think": LONG2, "ans": "x"}, {"think": LONG2, "ans": "x"}, {**self.OK, "err": 503}, self.OK])

        def f(backend, messages, *a, **k):
            sent.append(json.loads(json.dumps(messages)))
            return f0(backend, messages, *a, **k)
        rec = Recorder(self.tmp / "runs", "t")
        prof = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file"], workdir=self.wd, max_steps=4)
        b = Backend("fake", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0, params={"chat_template_kwargs": {"enable_thinking": True}})
        with mock.patch.dict(os.environ, env), mock.patch.object(engine, "chat", side_effect=f), mock.patch.object(engine, "chat_stream", side_effect=f):
            engine.run(prof, b, "일해", rec, unattended=True)
        notes = lambda ms: [m for m in ms if m["role"] == "user" and "[엔진]" in str(m["content"]) and "예산" in str(m["content"])]
        self.assertEqual(len(notes(sent[2])), 1)                  # 1단 알림 하나뿐(2단은 앞채움)
        self.assertEqual(sent[2][-1]["role"], "assistant")
        self.assertEqual(len(notes(sent[3])), 2)                  # 앞채움 실패 → 2단 알림 + 생각 끔
        self.assertEqual(calls[3], False)
        ev = events(rec)
        self.assertEqual([(e["path"], e["ok"], e["fallback"]) for e in ev if e["kind"] == "think_off_prefill"], [("budget_stage2", False, "think_off")])

    def test_a2_fallback_note(self):
        para = "I will check the file again to be sure it is right."
        env = {"STEWART_KEEP_THOUGHT": "0", "STEWART_THINK_REPEAT_CUT": "3", "STEWART_THINK_REPEAT_RETRY": "0"}
        s, calls, pre, ev = self.go([{"think": "Start.\n\n" + "\n\n".join([para] * 6), "ans": "x"}, {**self.OK, "err": 500}, self.OK], env=env)
        self.assertEqual(pre, [1])
        self.assertEqual(calls[2], False)
        self.assertEqual([(e["path"], e["fallback"]) for e in ev if e["kind"] == "think_off_prefill"], [("repeat", "think_off")])

    def test_fallback_5xx(self):
        s, calls, pre, ev = self.go([self.T1, self.T2, {**self.OK, "err": 500}, self.OK])
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual(pre, [2])
        self.assertEqual(calls[3], False)
        self.assertEqual([(e["ok"], e["why"], e["fallback"], e["status"], e["session_off"]) for e in ev if e["kind"] == "think_off_prefill"],
                         [(False, "error", "think_off", 500, False)])

    def test_fallback_4xx_session_off(self):
        s, calls, pre, ev = self.go([self.T1, self.T2, {**self.OK, "err": 400}, self.OK])
        self.assertEqual([(e["status"], e["session_off"]) for e in ev if e["kind"] == "think_off_prefill"], [(400, True)])
        self.assertEqual(calls[3], False)

    def test_fallback_empty(self):
        s, calls, pre, ev = self.go([self.T1, self.T2, {"think": "", "ans": ""}, self.OK])
        self.assertEqual(calls[3], False)
        self.assertEqual([(e["why"], e["fallback"]) for e in ev if e["kind"] == "think_off_prefill"], [("empty", "think_off")])

    def test_first_mode(self):
        s, calls, pre, ev = self.go([self.T1, self.OK], env={TBG.ENV_THINKOFF: "first"})
        self.assertEqual(pre, [1])
        self.assertEqual([e.get("next") for e in ev if e["kind"] == "empty_retry"], ["prefill"])
        self.assertEqual([(e["path"], e["ok"]) for e in ev if e["kind"] == "think_off_prefill"], [("cont_empty", True)])

    def test_first_mode_fallback_continue(self):
        s, calls, pre, ev = self.go([self.T1, {"think": "", "ans": ""}, self.OK], env={TBG.ENV_THINKOFF: "first"})
        self.assertEqual([(e["ok"], e["fallback"]) for e in ev if e["kind"] == "think_off_prefill"], [(False, "continue")])
        self.assertIsNot(calls[2], False)

    def test_off_knob(self):
        s, calls, pre, ev = self.go([self.T1, self.T2, self.OK], env={TBG.ENV_THINKOFF: "0"})
        self.assertEqual(pre, [])
        self.assertEqual(calls[2], False)

    def test_run_autonomy_off(self):
        s, calls, pre, ev = self.go([self.T1, self.T2, self.OK], env={"STEWART_RUN_AUTONOMY": "0"})
        self.assertEqual(pre, [])
        self.assertIn(False, calls)

    def test_attended(self):
        s, calls, pre, ev = self.go([self.T1, self.OK], unattended=False)
        self.assertEqual(pre, [])
        self.assertEqual(calls[1], False)


if __name__ == "__main__":
    unittest.main()
