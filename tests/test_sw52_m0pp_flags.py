"""SW-52(2026-12-12, 측정 전에 잠근 판정 계획): M0″ = M0′ + 엔진 user 끼어들기 넷 끔.

칸 env 는 tb21 b30 stewart_harbor/agents.py ARMS["M0p"](TB_ENV · TIER_ENV 위에 칸 env)와 같게 적는다.
대본마다 M0′ 에서는 그 끼어들기가 모델에 가는 요청에 실리고(양성 대조 — 깃발이 실제로 움직인다),
M0″ 에서는 0번이어야 한다. 남기는 안전줄(무인 물음 돌림 · 상한 알림 · 되풀이 끊개 · 같은 호출 막기)은 M0″ 에서도 그대로인지 함께 본다.
"""

import json
import os
import unittest
from unittest import mock

from stewart import chat as C
from tests import u179_harness as H
from tests.u179_harness import tc
from tests.test_u122_repeat_stop import r
from tests.test_u172_long_run2 import Base as B172

_AUTO = {"STEWART_PROMPT_LANG": "en", "STEWART_CHECK_ON_STOP": "1",
         "STEWART_BUILTIN_SKILLS": "0", "STEWART_SKILL_TOOLS": "0", "STEWART_MEMORY": "0"}
_OFF180_184 = {"STEWART_THINKOFF_PREFILL": "0", "STEWART_PUBKEY_READ": "0", "STEWART_PIPE_HANG": "0", "STEWART_ACCEPT_WHOLE": "0",
               "STEWART_SHELL_HANDOFF": "0", "STEWART_REWRITE_CHECK": "0", "STEWART_PASSBACK_AUTO": "0",
               "STEWART_CONT_THINK_CAP": "0"}
TB_ENV = {"STEWART_CHECK_ON_STOP": "0"}
TIER_ENV = {"STEWART_PROMPT_LANG": "ko", "STEWART_PLACE_HINTS": "0"}
M0 = {**_AUTO, "STEWART_CHECK_ON_STOP": "0", "STEWART_THINK_BUDGET": "2000", "STEWART_THINK_BUDGET_TIME": "1",
      "STEWART_ARG_CAP": "1500", "STEWART_OUTPUT_LINECUT": "0", "STEWART_THINK_BUDGET_SECS": "0",
      "STEWART_THINK_CUT_MODE": "residual", "STEWART_ACCEPT_CHECK": "0", "STEWART_ACT_NUDGE": "0",
      **{k: v for k, v in _OFF180_184.items() if k != "STEWART_PASSBACK_AUTO"},
      "STEWART_THINK_TEMPERATURE": "1.0"}
M0P_ARM = {**M0, "STEWART_THINK_BUDGET": "0"}
M0PP_OFF = {"STEWART_TODO_NUDGE": "0", "STEWART_PROGRESS_NOTE": "0", "STEWART_GATE_VERIFY": "0", "STEWART_REFLECT_PROMPT": "0"}
M0PP_ARM = {**M0P_ARM, **M0PP_OFF}
# 실제 칸: harbor 쪽 env(TB_ENV · TIER_ENV) 위에 칸 env. 시험 도우미 BASE 의 STEWART_REFLECT=0 은 실제 칸에 없으므로 1(chat 기본 켬)로 되돌린다.
ENV = {"M0p": {**TB_ENV, **TIER_ENV, **M0P_ARM, "STEWART_REFLECT": "1"},
       "M0pp": {**TB_ENV, **TIER_ENV, **M0PP_ARM, "STEWART_REFLECT": "1"}}

# 끄는 넷의 표지(영어 · 한국어 둘 다 — 모델에 가는 글은 영어, 대화 원문은 한국어)
FOUR = {
    "todo": ("The todo list has not changed for", "Bring the todo list up to date", "items in the todo list are not done",
             "할 일 목록이 도구", "할 일 목록을 지금 상태로 맞춰라", "할 일 목록에 끝나지 않은 항목이"),
    "progress": ("Progress note (step", "[엔진] 진행 노트"),
    "verify": ("Check before finishing:", "끝내기 전 확인:"),
    "reflect": ("This turn is about to get stuck", "Reflection done.", "막히기 직전", "되짚기 끝"),
}
KEEP_ASK = ("There is no person to answer this question", "답할 사람이 없다")


def user_texts(sent):
    """요청마다 실린 user 말(중복 없이, 순서대로)."""
    seen, out = set(), []
    for q in sent:
        for m in q["messages"]:
            if m.get("role") == "user" and isinstance(m.get("content"), str) and m["content"] not in seen:
                seen.add(m["content"])
                out.append(m["content"])
    return out


def count(texts, marks):
    return sum(1 for t in texts if any(k in t for k in marks))


class TArmEnv(unittest.TestCase):
    def test_env_diff_is_four_flags(self):
        a, b = ENV["M0p"], ENV["M0pp"]
        d = {k for k in set(a) | set(b) if a.get(k) != b.get(k)}
        self.assertEqual(d, set(M0PP_OFF))
        self.assertEqual(a["STEWART_THINK_BUDGET"], "0")
        self.assertEqual(a["STEWART_PROMPT_LANG"], "en")

    def test_knobs_recorded(self):
        from stewart import features as F
        for k in M0PP_OFF:
            self.assertIn(k, F.KNOBS)                       # run_start features.knobs 에 남아 QA 문 1 이 프로세스 쪽 값을 본다


class TScripted(unittest.TestCase):
    """무인 · 스트리밍 chat --once 꼴(u179 도우미)."""

    def go(self, arm, script, task="Fix the program in this folder.", files=None, extra=None):
        res = H.run(script, task, env={**ENV[arm], **(extra or {})}, files=files)
        return res, user_texts(res["sent"])

    def test_todo_notes(self):
        s = [{"content": "", "tool_calls": [tc(0, "todo_write", {"items": [{"content": "inspect", "status": "in_progress"},
                                                                         {"content": "fix", "status": "pending"}]})]}]
        s += [{"content": "", "tool_calls": [tc(i, "run_shell", {"command": f"echo step{i}"})]} for i in range(1, 7)]
        s += [{"content": "Done. I ran the checks."}]
        a, ta = self.go("M0p", s)
        b, tb = self.go("M0pp", s)
        self.assertGreaterEqual(count(ta, FOUR["todo"]), 1)
        self.assertEqual(count(tb, FOUR["todo"]), 0)
        self.assertEqual([e for e in b["events"] if e.get("kind") in ("todo_nudge", "todo_final_nudge")], [])

    def test_gate_verify_off_but_ask_kept(self):
        s = [{"content": "", "tool_calls": [tc(1, "write_file", {"path": "main.py", "content": "print('hi')\n"})]},
             {"content": "I wrote main.py."}, {"content": "I wrote main.py."}, {"content": "I wrote main.py."}]
        a, ta = self.go("M0p", s)
        b, tb = self.go("M0pp", s)
        self.assertGreaterEqual(count(ta, FOUR["verify"]), 1)
        self.assertEqual(count(tb, FOUR["verify"]), 0)
        q = [{"content": "I can do it two ways. Which one do you want?"}, {"content": "I chose the first way. Done."}]
        a, ta = self.go("M0p", q)
        b, tb = self.go("M0pp", q)
        self.assertEqual(count(ta, KEEP_ASK), 1)
        self.assertEqual(count(tb, KEEP_ASK), 1)             # 무인 물음 돌림은 그대로

    def test_reflect_silent(self):
        bad = {"content": "", "tool_calls": [tc(9, "read_file", {"path": "nope.txt"})]}
        s = [dict(bad) for _ in range(12)] + [{"content": "Stopped."}]
        a, ta = self.go("M0p", s)
        b, tb = self.go("M0pp", s)
        self.assertGreaterEqual(count(ta, FOUR["reflect"]), 1)
        self.assertEqual(count(tb, FOUR["reflect"]), 0)
        self.assertTrue([e for e in b["events"] if e.get("kind") == "reflect_silent"])
        self.assertEqual([e for e in b["events"] if e.get("kind") == "reflect_start"], [])


class TProgress(B172):
    env = {}

    def one(self, arm):
        with mock.patch.dict(os.environ, {**ENV[arm], "STEWART_COMPACT_AT": "8000", "STEWART_COMPACT_TARGET": "4000"}):
            for k in ("STEWART_AUTO_GATE",):
                os.environ.pop(k, None)
            s = self.sess(max_context=40000, task="Fix it.")
            self.sent = []
            seq = [r(None, calls=[("run_shell", {"command": f"python3 -c \"print('{i}' * 6000)\""})]) for i in range(6)] + [r("done")]

            def fake(backend, messages, tools=None, *a, **k):
                self.sent.append((tools is not None, k, json.loads(json.dumps(messages))))
                resp, dt = seq[min(len(self.sent) - 1, len(seq) - 1)]
                resp = json.loads(json.dumps(resp))
                resp["usage"]["prompt_tokens"] = sum(len(json.dumps(m, ensure_ascii=False)) for m in messages) // 2
                return resp, dt
            with mock.patch.object(C, "chat", side_effect=fake):
                s.turn("Fix it.")
            ev = self.events(s)
            texts = user_texts([{"messages": q[2]} for q in self.sent])
            s.close()
            return ev, texts, (s.rec.dir / "progress.md").exists()

    def test_progress_note_off_compaction_kept(self):
        ea, ta, pa = self.one("M0p")
        eb, tb, pb = self.one("M0pp")
        self.assertTrue([e for e in ea if e.get("kind") == "compact"])
        self.assertTrue([e for e in eb if e.get("kind") == "compact"])           # 접기 자체는 그대로
        self.assertGreaterEqual(count(ta, FOUR["progress"]), 1)
        self.assertEqual(count(tb, FOUR["progress"]), 0)
        self.assertTrue([e for e in eb if e.get("kind") == "progress_note" and e.get("skipped") == "flag"])
        self.assertTrue(pa and pb)                                               # progress.md 는 둘 다 쓴다


if __name__ == "__main__":
    unittest.main()
