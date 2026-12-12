"""판 183: ① 생각 되돌려 넣기 기본 켬(current_turn) · 다듬기 · 되풀이 끊은 걸음 빼기 ② 생각 0 연속 기록 ③ 생각 켬 temperature 손잡이.

설계 내부 기록(+ addendum-1). 근거: P-* 기록에서 생각이 history 에 없는 stewart 는 걸음의 60–85% 를
생각 없이 냈다(pi 40%). 되돌려 넣은 생각에 되풀이가 있으면 다음 응답이 따라 한다(HF #132) — 되풀이 문단은 그대로 실리지 않는다.
"""

import os
import types
import unittest
from unittest import mock

from stewart import think as TH, toolrepair as TR
from tests import u179_harness as H
from tests.u179_harness import tc

PARA = "I need to check the header bytes of the file before I decide which parser to use for this record layout here."
NEAR = "I need to check the header bytes of the file before I decide which parser to use for this record layout now."


class TPassback(unittest.TestCase):
    def test_auto_default(self):
        self.assertEqual(TR.passback(env={}, thinking=True), "current_turn")
        self.assertEqual(TR.passback(env={}, thinking=False), "off")
        self.assertEqual(TR.passback(env={TR.ENV_AUTO: "0"}, thinking=True), "off")
        self.assertEqual(TR.passback(env={"STEWART_REASONING_PASSBACK": "off"}, thinking=True), "off")   # 환경이 이긴다
        self.assertEqual(TR.passback(env={}, default="all", thinking=True), "all")                       # 등급 칸이 이긴다

    def test_trim_repeats(self):
        txt = "\n\n".join([PARA, "Then look at b.py.", PARA, NEAR, "Plan: run the parser."])
        out, dup, cut = TR.trim_reasoning(txt)
        self.assertEqual(out.count("header bytes"), 1)
        self.assertEqual(dup, 2)
        self.assertIn("Plan: run the parser.", out)
        self.assertEqual(cut, len(txt) - len(out))
        self.assertEqual(TR.trim_reasoning(txt), (out, dup, cut))           # 같은 글이면 늘 같은 결과(앞 접두 캐시)

    def test_near_with_new_file_kept(self):
        a = PARA + " Look at parse_a.py first."
        b = PARA + " Look at parse_b.py first."
        out, dup, _ = TR.trim_reasoning(a + "\n\n" + b)
        self.assertEqual(dup, 0)
        self.assertIn("parse_b.py", out)

    def test_cap_keeps_tail(self):
        txt = "\n".join(f"line {i}: offset {i * 7} differs from the spec in field {i % 13}" for i in range(400))
        out, dup, cut = TR.trim_reasoning(txt)
        self.assertLessEqual(len(out), TR.PASSBACK_MAX_CHARS + 4)
        self.assertTrue(out.startswith("[…]\nline "))
        self.assertTrue(out.endswith("line 399: offset 2793 differs from the spec in field 9"))
        self.assertGreater(cut, 0)

    def test_short_unchanged(self):
        self.assertEqual(TR.trim_reasoning("look"), ("look", 0, 0))


SCRIPT = [{"role": "assistant", "content": None, "reasoning_content": "\n\n".join([PARA, PARA, NEAR, "So: list the files."]),
           "tool_calls": [tc(1, "run_shell", {"command": "ls"})]},
          {"role": "assistant", "content": None, "reasoning_content": "Now read it.", "tool_calls": [tc(2, "run_shell", {"command": "true"})]},
          {"role": "assistant", "content": "Done."}, {"role": "assistant", "content": "Done."}, {"role": "assistant", "content": "Done."}]


def assistants(req):
    return [m for m in req["messages"] if m.get("role") == "assistant"]


class TChat(unittest.TestCase):
    ENV = {"STEWART_AUTO_GATE": "0", "STEWART_CHECK_ON_STOP": "0"}

    def test_passback_on_and_trimmed(self):
        r = H.run(SCRIPT, "List the files.", env=self.ENV)
        a = assistants(r["sent"][1])[0]
        self.assertIn("reasoning_content", a)
        self.assertEqual(a["reasoning_content"].count("header bytes"), 1)   # 되풀이 문단이 그대로 실리지 않는다
        self.assertIn("So: list the files.", a["reasoning_content"])
        self.assertEqual(assistants(r["sent"][2])[1]["reasoning_content"], "Now read it.")
        ev = H.kinds(r, "passback_trim")
        self.assertEqual([(e["step"], e["why"], e["dup_paras"]) for e in ev], [(1, "trim", 2)])

    def test_off_is_old(self):
        r = H.run(SCRIPT, "List the files.", env={**self.ENV, TR.ENV_AUTO: "0"})
        self.assertFalse(any("reasoning_content" in a for q in r["sent"] for a in assistants(q)))
        self.assertEqual(H.kinds(r, "passback_trim"), [])

    def test_repeat_cut_step_not_passed(self):
        rep = "\n\n".join([PARA] * 4)
        script = [{"role": "assistant", "content": None, "reasoning_content": rep, "tool_calls": [tc(1, "run_shell", {"command": "ls"})]},
                  {"role": "assistant", "content": None, "reasoning_content": rep + "\n\nfresh", "tool_calls": [tc(1, "run_shell", {"command": "ls"})]},
                  {"role": "assistant", "content": None, "reasoning_content": "Next.", "tool_calls": [tc(2, "run_shell", {"command": "true"})]},
                  {"role": "assistant", "content": "Done."}, {"role": "assistant", "content": "Done."}, {"role": "assistant", "content": "Done."}]
        r = H.run(script, "List the files.", env={**self.ENV, "STEWART_THINK_REPEAT_CUT": "3", "STEWART_THINK_REPEAT_RETRY": "1"})
        self.assertTrue(H.kinds(r, "think_repeat_cut"))
        last = r["sent"][-1]
        self.assertFalse(any(PARA in (a.get("reasoning_content") or "") for a in assistants(last)))   # 끊은 걸음의 생각은 싣지 않는다
        self.assertIn("repeat_cut", [e["why"] for e in H.kinds(r, "passback_trim")])

    def test_zero_think_watch_records_only(self):
        script = [{"role": "assistant", "content": None, "tool_calls": [tc(i, "run_shell", {"command": f"echo {i}"})]} for i in range(1, 5)]
        script += [{"role": "assistant", "content": "Done."}] * 3
        r = H.run(script, "Echo.", env=self.ENV)
        self.assertEqual([e["streak"] for e in H.kinds(r, "think_zero_streak")], [3])
        self.assertEqual(r["summary"]["zero_think"], {"steps": 5, "max_streak": 5})   # 도구 걸음 넷 + 끝 답 걸음(P-E11 셈과 같은 뜻)
        off = H.run(script, "Echo.", env={**self.ENV, "STEWART_ZERO_THINK_WATCH": "0"})
        self.assertEqual(H.kinds(off, "think_zero_streak"), [])
        self.assertNotIn("zero_think", off["summary"])
        strip = lambda q: [m for m in q["messages"] if m.get("role") != "system"]   # noqa: E731 — 시스템 줄의 시각 · 폴더는 빼고 견준다
        self.assertEqual([(strip(a), a["kw"]) for a in r["sent"]], [(strip(b), b["kw"]) for b in off["sent"]])   # 요청은 그대로


def prof(samp):
    return types.SimpleNamespace(think_max_tokens=None, think_sampling=None, raw={"tier": {"think": {"think_sampling": samp}}})


CARD06 = {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0.0, "presence_penalty": 0.0, "repetition_penalty": 1.0}


class TTemp(unittest.TestCase):
    def test_none_is_old(self):
        self.assertEqual(TH.settings(prof(CARD06), env={})["params"], CARD06)

    def test_one_point_zero_only_temperature(self):
        s = TH.settings(prof(CARD06), env={TH.ENV_TEMP: "1.0"})
        self.assertEqual(s["params"], {**CARD06, "temperature": 1.0})
        self.assertEqual(s["source"]["temperature"], "env")
        b = types.SimpleNamespace(params={"temperature": 0.2}, max_context=163840)
        self.assertEqual(TH.call_kwargs(b, s, True, 1000)["overrides"]["temperature"], 1.0)
        self.assertNotIn("overrides", TH.call_kwargs(b, s, False, 1000))   # 생각 끔 요청(0.2)은 그대로

    def test_bad_values_ignored(self):
        for v in ("abc", "0", "3", "-1"):
            s = TH.settings(prof(CARD06), env={TH.ENV_TEMP: v})
            self.assertEqual(s["params"], CARD06, v)
            self.assertIn(TH.ENV_TEMP, s["ignored"], v)

    def test_repeat_retry_keeps_temperature(self):
        s = TH.settings(prof(CARD06), env={TH.ENV_TEMP: "1.0", "STEWART_THINK_REPEAT_CUT": "3"})
        b = types.SimpleNamespace(params={"temperature": 0.2}, max_context=163840)
        kw = TH.call_kwargs(b, s, True, 1000)
        ov = {**kw["overrides"], **TH.repeat_retry_overrides(s, b, kw, 1)}
        self.assertEqual((ov["temperature"], ov["presence_penalty"]), (1.0, 0.3))


if __name__ == "__main__":
    unittest.main()
