"""판 184: continue 앞채움 요청에도 생각 예산 감시(STEWART_CONT_THINK_CAP, 기본 = 남은 몫).

"앞채움 뒤로는 답만 나온다"는 전제가 생각을 다시 여는 서빙 모델에서 틀렸다 — P-E11 끊김 37번 뒤 새 생각 33만 자(내부 설계).
닫은 생각 뒤 모델이 생각을 다시 열어 상한을 넘으면 2단계(생각 끔 앞채움)로 가고, 앞채움에는 처음 끊긴 생각과 다시 연 생각을 잇는다.
"""

import unittest

from stewart import thinkbudget as TBG
from tests import u179_harness as H
from tests.test_u180_bytes import LONG2
from tests import test_u180_thinkoff as T180
from tests.u179_harness import tc

LONG = "\n\n".join(f"Thought {i}: the byte at offset {i * 37} looks like part of a header, so step {i} must compare it "
                   f"with the record layout before deciding anything about cell {i}." for i in range(60))
REOPEN = "\n\n".join(f"Again {i}: maybe the layout at offset {i * 11} is different, I should re-check every field once more "
                     f"before I call anything for cell {i}." for i in range(40))
ENV = {"STEWART_AUTO_GATE": "0", "STEWART_CHECK_ON_STOP": "0", "STEWART_THINK_BUDGET": "500", "STEWART_PASSBACK_AUTO": "0"}


def script(reopen_think):
    return [{"role": "assistant", "content": None, "reasoning_content": LONG, "tool_calls": [tc(1, "run_shell", {"command": "ls"})]},
            {"role": "assistant", "content": None, "reasoning_content": reopen_think, "tool_calls": [tc(2, "run_shell", {"command": "ls"})]},
            {"role": "assistant", "content": None, "tool_calls": [tc(3, "run_shell", {"command": "true"})]},
            {"role": "assistant", "content": "Done."}, {"role": "assistant", "content": "Done."}, {"role": "assistant", "content": "Done."}]


class TCap(unittest.TestCase):
    def test_knob(self):
        self.assertEqual(TBG.cont_cap(2000, env={}), 500)
        self.assertEqual(TBG.cont_cap(500, env={}), 256)
        self.assertEqual(TBG.cont_cap(2000, env={TBG.ENV_CONT_CAP: "800"}), 800)
        self.assertIsNone(TBG.cont_cap(2000, env={TBG.ENV_CONT_CAP: "0"}))
        self.assertEqual(TBG.cont_cap(2000, env={TBG.ENV_CONT_CAP: "12"}), 500)     # 64 아래 · 틀린 값은 기본
        self.assertEqual(TBG.cont_cap(2000, env={TBG.ENV_CONT_CAP: "abc"}), 500)

    def test_reopen_over_cap_goes_stage2(self):
        r = H.run(script(REOPEN), "List.", env=ENV, reopen=True)
        cap = H.kinds(r, "think_cont_cap")
        self.assertEqual([(e["step"], e["cap"]) for e in cap], [(1, 256)])
        self.assertEqual([e["path"] for e in H.kinds(r, "think_off_prefill")], ["budget_stage2"])   # 2단계: 생각 끔 앞채움(판 180 A1)
        pre = r["sent"][2]["messages"][-1]
        self.assertEqual(pre["role"], "assistant")                              # 판 180 A1 앞채움
        self.assertIn("Thought 0", pre["content"])                              # 처음 끊긴 생각
        self.assertIn("Again 0", pre["content"])                                # 다시 연 생각
        stages = [e["stage"] for e in H.kinds(r, "think_budget_cut")]
        self.assertEqual(stages, [1, 2])

    def test_off_is_v183(self):
        r = H.run(script(REOPEN), "List.", env={**ENV, TBG.ENV_CONT_CAP: "0"}, reopen=True)
        self.assertEqual(H.kinds(r, "think_cont_cap"), [])
        self.assertEqual([e["stage"] for e in H.kinds(r, "think_budget_cut")], [1])   # 다시 연 생각은 끝까지(상한 없음)
        self.assertEqual(H.kinds(r, "think_off_prefill"), [])

    def test_no_reopen_same_requests(self):
        on = H.run(script(""), "List.", env=ENV, reopen=True)
        off = H.run(script(""), "List.", env={**ENV, TBG.ENV_CONT_CAP: "0"}, reopen=True)
        strip = lambda q: [m for m in q["messages"] if m.get("role") != "system"]   # noqa: E731 — 시스템 줄의 시각 · 폴더는 빼고
        self.assertEqual([(strip(a), a["kw"]) for a in on["sent"]], [(strip(b), b["kw"]) for b in off["sent"]])
        self.assertEqual(H.kinds(on, "think_cont_cap"), [])
        self.assertEqual([e.get("cuts") for e in H.kinds(on, "think_budget") if e.get("cut")],
                         [e.get("cuts") for e in H.kinds(off, "think_budget") if e.get("cut")])   # 기록 cuts 도 판 183 과 같다

    def test_small_reopen_within_cap(self):
        r = H.run(script("Short check before calling."), "List.", env=ENV, reopen=True)
        self.assertEqual(H.kinds(r, "think_cont_cap"), [])
        self.assertEqual([e["stage"] for e in H.kinds(r, "think_budget_cut")], [1])


class TRunCap(unittest.TestCase):
    """run 길(engine.run, 무인): 같은 상한. 차림은 test_u180_thinkoff.TRun 것을 빌린다(그 시험들은 물려받지 않음)."""
    env, CLEAR, setUp, go = T180.TRun.env, T180.TRun.CLEAR, T180.TRun.setUp, T180.TRun.go
    ENV = {"STEWART_THINK_BUDGET": "200", "STEWART_THINK_CUT_MODE": "continue", "STEWART_PASSBACK_AUTO": "0"}
    OK = {"think": "", "ans": "답"}

    def test_run_reopen_over_cap(self):
        s, calls, pre, ev = self.go([{"think": LONG2, "ans": "x"}, {"think": LONG2, "ans": "x", "reopen": True}, self.OK, self.OK],
                                    env=self.ENV)
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual([e["cap"] for e in ev if e["kind"] == "think_cont_cap"], [256])
        self.assertEqual([e["stage"] for e in ev if e["kind"] == "think_budget_cut"], [1, 2])
        self.assertEqual([(e["path"], e["ok"]) for e in ev if e["kind"] == "think_off_prefill"], [("budget_stage2", True)])

    def test_run_off_is_v183(self):
        s, calls, pre, ev = self.go([{"think": LONG2, "ans": "x"}, {"think": LONG2, "ans": "x", "reopen": True}, self.OK, self.OK],
                                    env={**self.ENV, TBG.ENV_CONT_CAP: "0"})
        self.assertEqual([e for e in ev if e["kind"] == "think_cont_cap"], [])
        self.assertEqual([e["stage"] for e in ev if e["kind"] == "think_budget_cut"], [1])

    def test_run_no_reopen_same(self):
        a = self.go([{"think": LONG2, "ans": "x"}, {"think": "", "ans": "x"}, self.OK, self.OK], env=self.ENV)
        b = self.go([{"think": LONG2, "ans": "x"}, {"think": "", "ans": "x"}, self.OK, self.OK], env={**self.ENV, TBG.ENV_CONT_CAP: "0"})
        self.assertEqual((a[1], a[2]), (b[1], b[2]))
        self.assertEqual([e for e in a[3] if e["kind"] == "think_cont_cap"], [])


if __name__ == "__main__":
    unittest.main()
