"""판 179 P2: 생각 예산의 시간 상한(STEWART_THINK_BUDGET_SECS, 무인 기본 0 = 끔)과 끊김 꼴(STEWART_THINK_CUT_MODE, 기본 residual).

- SECS × 서버가 잰 생성 속도가 토큰 예산보다 작으면 그것이 걸음 예산(첫 걸음 × 2 · t50 · t75 는 그 뒤에 곱함). 속도를 모르면 토큰 예산.
- continue: 끊긴 생각을 assistant 앞채움으로 붙여 생각을 끄지 않고 답만 받는다. 서버가 거부하면 그 세션은 residual.
chat 길과 run 길(engine.run) 둘 다 본다.
"""

import json
import os
import unittest
from unittest import mock

from stewart import engine, thinkbudget as TBG
from stewart.backend import BackendError
from tests.test_u175_run_path import Base as RunBase
from tests.test_u170_unattended import events
from stewart.record import Recorder
from tests.u179_harness import kinds, run, tc

LONG = "\n\n".join(f"Paragraph {i} about offset {i * 41}: compare the record header with the layout before deciding." for i in range(40))
SHORT = "ok"
GOLD_PREFILL = "9ff9dd408fe7eb496084ff4715e6541ddd10785b411a2bd030f3d9f04d812485"   # 꼴 B: {"role": "assistant", "content": "<think>\\n…\\n</think>\\n\\n"}


class TUnit(unittest.TestCase):
    def test_step_budget(self):
        self.assertEqual(TBG.step_budget(2000, False, None, 60, 14.0), {"budget": 840, "phase": "normal", "secs_cap": 840, "speed": 14.0})
        self.assertEqual(TBG.step_budget(2000, True, None, 60, 14.0)["budget"], 1680)
        self.assertEqual(TBG.step_budget(2000, False, 0.6, 60, 14.0)["budget"], 630)
        self.assertEqual(TBG.step_budget(2000, False, 0.8, 60, 14.0)["budget"], 420)
        self.assertEqual(TBG.step_budget(2000, False, None, 60, 73.0)["budget"], 2000)
        self.assertEqual(TBG.step_budget(2000, True, None, 60, 73.0)["budget"], 4000)
        self.assertEqual(TBG.step_budget(2000, False, None, 0, 14.0), {"budget": 2000, "phase": "normal"})
        self.assertEqual(TBG.step_budget(2000, False, None, 60, None), {"budget": 2000, "phase": "normal"})
        self.assertEqual(TBG.step_budget(2000, False, None, 1, 14.0)["budget"], TBG.MIN_BUDGET)
        self.assertEqual(TBG.residual(840), 256)

    def test_e9_threshold(self):   # E9 최저 속도 37.3 tok/s 에서 SECS 60 은 어느 단계도 바꾸지 않는다
        for first, frac in ((False, None), (True, None), (False, 0.6), (False, 0.8)):
            self.assertEqual(TBG.step_budget(2000, first, frac, 60, 37.3)["budget"], TBG.step_budget(2000, first, frac)["budget"])

    def test_settings(self):
        self.assertEqual(TBG.secs_cut({}, unattended=True), (TBG.UNATTENDED_SECS, TBG.UNATTENDED_CUT_MODE))
        self.assertEqual(TBG.secs_cut({}, unattended=True), (0, "continue"))   # 결정 12-05(SECS 끔 · 연기 뒤 continue)
        self.assertEqual(TBG.secs_cut({}, unattended=False), (0, "residual"))
        self.assertEqual(TBG.secs_cut({TBG.ENV_SECS: "60", TBG.ENV_CUT_MODE: "continue"}, unattended=True), (60, "continue"))
        self.assertEqual(TBG.secs_cut({TBG.ENV_SECS: "x", TBG.ENV_CUT_MODE: "zzz"}, unattended=True), (0, "continue"))   # 틀린 값 = 기본

    def test_speed(self):
        sp = TBG.Speed()
        sp.update({"timings": {"predicted_n": 10, "predicted_per_second": 99}})
        self.assertIsNone(sp.value)
        sp.update({"timings": {"predicted_n": 100, "predicted_per_second": 14.2}})
        self.assertEqual(sp.value, 14.2)
        sp.update({})
        self.assertEqual(sp.value, 14.2)

    def test_prefill_form_b(self):   # 실제 서버 연기 시험: 꼴 B — 닫은 생각을 content 에, reasoning_content 칸은 쓰지 않음
        self.assertEqual(TBG.prefill("abc"), {"role": "assistant", "content": "<think>\nabc\n</think>\n\n"})
        self.assertEqual(TBG.prefill_think(TBG.prefill("a\nb")), "a\nb")

    def test_merge_strips_echo(self):
        pre = TBG.prefill("abc")
        for got in (pre["content"] + "Answer",                                # 앞채움 글이 그대로 붙어 옴
                    "</think><think>\nabc\n</think>\n\nAnswer",                # 틀이 빈 생각을 먼저 닫아 겹쳐 그린 꼴
                    "<think></think><think>\nabc\n</think>\n\nAnswer",
                    "Answer"):                                                # 서버가 이미 떼어 준 꼴
            r = {"choices": [{"message": {"content": got, "reasoning_content": "z"}}]}
            TBG.merge_prefill(r, pre)
            self.assertEqual(r["choices"][0]["message"]["content"], "Answer", got)
            self.assertEqual(r["choices"][0]["message"]["reasoning_content"], "abcz")
        r = {"choices": [{"message": {"content": None, "tool_calls": [{"id": "x"}]}}]}
        TBG.merge_prefill(r, pre)
        self.assertIsNone(r["choices"][0]["message"]["content"])


def step(i, think, tool=True):
    m = {"role": "assistant", "content": None if tool else "Done.", "reasoning_content": think}
    if tool:
        m["tool_calls"] = [tc(i, "run_shell", {"command": f"echo s{i}"})]
    return m


ENV = {"STEWART_THINK_BUDGET": "200", "STEWART_AUTO_GATE": "0", "STEWART_THINK_REPEAT_CUT": "0"}


class TChat(unittest.TestCase):
    def test_continue_prefill(self):
        r = run([step(1, LONG), step(2, SHORT), step(3, SHORT, tool=False)], "Do it.", env={**ENV, "STEWART_THINK_CUT_MODE": "continue"})
        self.assertEqual(r["prefills"], [1])
        pre = r["sent"][1]["messages"][-1]
        self.assertEqual(set(pre), {"role", "content"})
        self.assertEqual(pre["role"], "assistant")
        self.assertTrue(pre["content"].startswith("<think>\n") and pre["content"].endswith("\n</think>\n\n"))
        self.assertTrue(LONG.startswith(TBG.prefill_think(pre)))
        self.assertEqual(r["sent"][1]["messages"][:-1], r["sent"][0]["messages"])   # 앞머리 그대로(캐시) — 알림 글을 넣지 않는다
        self.assertEqual(r["sent"][1]["kw"], r["sent"][0]["kw"])   # 같은 인자(생각 켬 · 같은 틀 인자)
        self.assertTrue(all(x["kw"].get("thinking") is not False for x in r["sent"]))
        cut = kinds(r, "think_budget_cut")
        self.assertEqual([(c["stage"], c["next"]) for c in cut], [(1, "continue")])
        self.assertEqual([e["ok"] for e in kinds(r, "think_budget_prefill")], [True])
        self.assertEqual(len([e for e in kinds(r, "think_budget") if e.get("cut")]), 1)
        asst = [m for m in r["messages"] if m.get("role") == "assistant"]
        self.assertFalse([m for m in asst if "<think>" in str(m.get("content"))])   # 앞채움은 대화에 남지 않는다
        self.assertTrue(asst[0].get("tool_calls"))
        st1 = [e for e in r["events"] if e.get("kind") == "step" and e.get("step") == 1][0]["response"]
        self.assertTrue((st1.get("reasoning_content") or "").startswith(TBG.prefill_think(pre)))   # 한 걸음의 생각 전체가 기록에

    def test_continue_echo_stripped(self):   # 서버가 앞채움 글을 content 앞에 붙여 돌려줘도 답에는 남지 않는다
        r = run([step(1, LONG, tool=False), step(2, SHORT, tool=False)], "Say done.",
                env={**ENV, "STEWART_THINK_CUT_MODE": "continue"}, echo_prefill=lambda c: "</think>" + c)
        asst = [m for m in r["messages"] if m.get("role") == "assistant"]
        self.assertEqual(asst[-1]["content"], "Done.")

    def test_gold_request_bytes(self):   # 꼴 B 앞채움 요청(두 번째 요청)의 메시지 바이트 금 해시 — 메인 요청 12-05
        import hashlib
        r = run([step(1, LONG), step(2, SHORT), step(3, SHORT, tool=False)], "Do it.", env={**ENV, "STEWART_THINK_CUT_MODE": "continue"})
        last = r["sent"][1]["messages"][-1]
        self.assertEqual(hashlib.sha256(json.dumps(last, ensure_ascii=False, sort_keys=True).encode()).hexdigest(), GOLD_PREFILL)

    def test_continue_unattended_default(self):
        r = run([step(1, LONG), step(2, SHORT), step(3, SHORT, tool=False)], "Do it.", env=ENV)
        self.assertEqual(r["prefills"], [1])
        r = run([step(1, LONG), step(2, SHORT), step(3, SHORT, tool=False)], "Do it.", env=ENV, unattended=False)
        self.assertEqual(r["prefills"], [])

    def test_empty_after_prefill_falls_back_once(self):
        empty = {"role": "assistant", "content": ""}
        r = run([step(1, LONG), empty, step(2, SHORT), step(3, SHORT, tool=False)], "Do it.", env={**ENV, "STEWART_THINK_CUT_MODE": "continue"})
        ev = kinds(r, "think_budget_prefill")
        self.assertEqual([(e["ok"], e.get("why"), e.get("fallback")) for e in ev], [(False, "empty", "residual")])
        self.assertEqual(len(r["prefills"]), 1)
        third = r["sent"][2]
        self.assertNotEqual(third["kw"].get("thinking"), False)   # 생각 끔(3단)으로 가지 않는다
        self.assertIn("reached its budget", str(third["messages"][-1]["content"]))
        self.assertEqual(r["summary"].get("prefill_fallbacks"), None if "prefill_fallbacks" not in r["summary"] else 1)

    def test_prefill_refused_falls_back(self):   # 4xx — 그 끊김은 residual, 이 세션은 앞채움을 다시 보내지 않는다
        r = run([step(1, LONG), step(2, LONG), step(3, LONG), step(4, SHORT), step(5, SHORT, tool=False)], "Do it.",
                env={**ENV, "STEWART_THINK_CUT_MODE": "continue"}, prefill_ok=400)
        self.assertEqual(len(r["prefills"]), 1)
        ev = kinds(r, "think_budget_prefill")
        self.assertEqual([(e["ok"], e["why"], e["status"], e["session_residual"]) for e in ev], [(False, "error", 400, True)])
        nexts = [c["next"] for c in kinds(r, "think_budget_cut")]
        self.assertEqual(nexts[0], "continue")
        self.assertNotIn("continue", nexts[1:])
        self.assertTrue(any("reached its budget" in str(m.get("content")) for m in r["messages"] if m.get("role") == "user"))

    def test_prefill_5xx_falls_back_this_cut_only(self):   # 5xx — 그 끊김만 residual, 다음 끊김은 다시 continue
        r = run([step(1, LONG), step(2, LONG), step(3, LONG), step(4, LONG), step(5, SHORT, tool=False)], "Do it.",
                env={**ENV, "STEWART_THINK_CUT_MODE": "continue"}, prefill_ok=500)
        ev = kinds(r, "think_budget_prefill")
        self.assertTrue(ev and all(e["ok"] is False and e["session_residual"] is False for e in ev))
        self.assertGreaterEqual(len(r["prefills"]), 2)

    def test_residual_knob_no_prefill(self):
        r = run([step(1, LONG), step(2, SHORT), step(3, SHORT, tool=False)], "Do it.", env={**ENV, "STEWART_THINK_CUT_MODE": "residual"})
        self.assertEqual(r["prefills"], [])
        self.assertEqual(kinds(r, "think_budget_cut")[0]["next"], "residual")
        self.assertEqual(kinds(r, "think_budget_prefill"), [])

    def test_secs_cap_with_speed(self):
        r = run([step(1, SHORT), step(2, SHORT), step(3, SHORT, tool=False)], "Do it.",
                env={**ENV, "STEWART_THINK_BUDGET": "2000", "STEWART_THINK_BUDGET_SECS": "60"}, speed=14.0)
        tb = kinds(r, "think_budget")
        self.assertEqual((tb[0]["budget"], tb[0].get("secs_cap")), (4000, None))   # 첫 응답 전 — 속도 모름
        self.assertEqual((tb[1]["budget"], tb[1]["secs_cap"], tb[1]["speed"]), (840, 840, 14.0))

    def test_secs_fast_model_unchanged(self):
        r = run([step(1, SHORT), step(2, SHORT), step(3, SHORT, tool=False)], "Do it.",
                env={**ENV, "STEWART_THINK_BUDGET": "2000", "STEWART_THINK_BUDGET_SECS": "60"}, speed=73.0)
        self.assertEqual(kinds(r, "think_budget")[1]["budget"], 2000)

    def test_secs_default_off(self):
        r = run([step(1, SHORT), step(2, SHORT), step(3, SHORT, tool=False)], "Do it.", env={**ENV, "STEWART_THINK_BUDGET": "2000"},
                speed=14.0)
        self.assertTrue(all("secs_cap" not in e for e in kinds(r, "think_budget")))


def fake_run(plan, speed=None, prefill_ok=True):
    """run 길 대역: plan[i] = (생각 조각 수, 답). 마지막 메시지가 assistant 면 앞채움으로 세고 생각 없이 답한다."""
    calls, prefills = [], []

    def f(backend, messages, tools=None, *a, on_delta=None, on_first=None, **kw):
        i = len(calls)
        calls.append(kw.get("thinking"))
        is_pre = bool(messages) and messages[-1].get("role") == "assistant"
        if is_pre:
            prefills.append(i)
            if not prefill_ok:
                raise BackendError("prefill refused", status=400)
        n, ans = plan[min(i, len(plan) - 1)]
        got = ""
        if kw.get("thinking") is not False and not is_pre:
            for _ in range(n):
                got += "xx"
                if on_delta:
                    try:
                        on_delta("", "xx")
                    except Exception as e:  # noqa: BLE001
                        e.partial = {"reasoning_content": got}
                        raise
        msg = {"role": "assistant", "content": None}
        if isinstance(ans, tuple):
            msg["tool_calls"] = [{"id": f"c{i}", "type": "function", "function": {"name": ans[1], "arguments": json.dumps(ans[2])}}]
        else:
            msg["content"] = ans
        if got:
            msg["reasoning_content"] = got
        tm = {"predicted_n": 100, "predicted_per_second": speed} if speed else {}
        return {"choices": [{"message": msg, "finish_reason": "tool_calls" if isinstance(ans, tuple) else "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 7},
                "timings": tm}, 0.1
    return f, calls, prefills


class TRun(RunBase):
    env = {"STEWART_THINK_BUDGET": "200", "STEWART_AUTO_GATE": "0"}

    def go(self, plan, **kw):
        f, calls, pre = fake_run(plan, **{k: kw.pop(k) for k in ("speed", "prefill_ok") if k in kw})
        rec = Recorder(self.tmp / "runs", "t")
        with mock.patch.object(engine, "chat", side_effect=f), mock.patch.object(engine, "chat_stream", side_effect=f):
            s = engine.run(self.prof(), self.bk(True), "일해", rec, unattended=True, **kw)
        return s, calls, pre, events(rec)

    def test_run_continue(self):
        with mock.patch.dict(os.environ, {"STEWART_THINK_CUT_MODE": "continue"}):
            s, calls, pre, ev = self.go([(1000, "x"), (0, "답")])
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual(pre, [1])
        self.assertEqual(calls, [None, None])   # 생각을 끄지 않는다
        self.assertEqual([c["next"] for c in ev if c["kind"] == "think_budget_cut"], ["continue"])
        self.assertEqual([e["ok"] for e in ev if e["kind"] == "think_budget_prefill"], [True])
        tb = [e for e in ev if e["kind"] == "think_budget"]
        self.assertEqual([(t["applied"], t["cut"]) for t in tb], [(True, True)])

    def test_run_refused(self):
        with mock.patch.dict(os.environ, {"STEWART_THINK_CUT_MODE": "continue"}):
            s, calls, pre, ev = self.go([(1000, "x"), (0, "y"), (0, "답")], prefill_ok=False)
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual(len(pre), 1)
        self.assertEqual([(e["ok"], e["why"], e["fallback"]) for e in ev if e["kind"] == "think_budget_prefill"], [(False, "error", "residual")])

    def test_run_empty_falls_back(self):
        s, calls, pre, ev = self.go([(1000, "x"), (0, ""), (20, "답")])   # 무인 기본 continue
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual(pre, [1])
        self.assertEqual([e.get("why") for e in ev if e["kind"] == "think_budget_prefill"], ["empty"])
        self.assertEqual(calls, [None, None, None])   # 생각 끔 없음

    def test_run_continue_default(self):
        s, calls, pre, ev = self.go([(1000, "x"), (0, "답")])
        self.assertEqual(pre, [1])

    def test_run_residual_knob(self):
        with mock.patch.dict(os.environ, {"STEWART_THINK_CUT_MODE": "residual"}):
            s, calls, pre, ev = self.go([(1000, "x"), (20, "답")])
        self.assertEqual(pre, [])
        self.assertEqual([c["next"] for c in ev if c["kind"] == "think_budget_cut"], ["residual"])

    def test_run_secs(self):
        with mock.patch.dict(os.environ, {"STEWART_THINK_BUDGET": "2000", "STEWART_THINK_BUDGET_SECS": "60"}):
            s, calls, pre, ev = self.go([(5, ("tool", "read_file", {"path": "a.txt"})), (5, "답")], speed=14.0)
        tb = [e for e in ev if e["kind"] == "think_budget"]
        self.assertEqual([(t["budget"], t.get("secs_cap")) for t in tb], [(4000, None), (840, 840)])


if __name__ == "__main__":
    unittest.main()
