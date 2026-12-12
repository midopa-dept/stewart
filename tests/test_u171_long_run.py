"""판 171: 사람 없는 차례의 장기 실행 기본값(autonomy.py).

- 생각 잇기: 되풀이 끊개는 같은 글(exact)만 끊고, 끊은 데까지의 생각을 넣어 생각 켠 채 잇는다(생각 끄고 다시 없음).
  빈 잘림 · 빈 멈춤도 받은 생각을 넣고 한 번 잇고, 그래도 비면 생각 끔(마지막 길). 버린 몫 측정 칸(retry_*)은 그대로 센다.
- 잘린 write_file 살리기: 받은 데까지의 완성된 줄을 쓰고 이어 붙이라고 알린다(chat · run 두 길).
- 무인 --once 기본: 가벼운 자율 지시문 · 핵심 도구, 작업 말은 과제 말, 끝내기 앞 확인(묻고 끝냄 · 실행 근거 없이 끝냄을 되돌림).
- 손잡이를 0 으로 주면 판 170.2 그대로.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import autonomy as AU
from stewart import chat as C
from stewart import cutoff as CO
from stewart import engine
from stewart import think as TH
from stewart.config import REPO_ROOT, Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI
from tests.test_u122_repeat_stop import Base as B122, r

THINK = "첫째 단서를 따져 본다. 파일 a.txt 에 무엇이 있는지 본다.\n\n둘째 단서를 따져 본다. 시험이 무엇을 보는지 본다."


def empty_len(think=THINK):
    resp, dt = r("", finish="length", reasoning=500)
    resp["choices"][0]["message"]["reasoning_content"] = think
    return resp, dt


def cut_write(raw):
    msg = {"role": "assistant", "content": None,
           "tool_calls": [{"id": "cw1", "type": "function", "function": {"name": "write_file", "arguments": raw}}]}
    return {"choices": [{"message": msg, "finish_reason": "length"}], "usage": {"prompt_tokens": 10, "completion_tokens": 500}}, 0.1


class TFns(unittest.TestCase):
    def test_task_lang(self):
        self.assertEqual(AU.task_lang("Fix the bug in server.py so tests pass.", env={}), "en")
        self.assertEqual(AU.task_lang("server.py 의 버그를 고쳐라", env={}), "ko")
        self.assertEqual(AU.task_lang("", env={}), "ko")
        self.assertEqual(AU.task_lang("Fix it", env={"STEWART_TASK_LANG": "ko"}), "ko")

    def test_kept_thought(self):
        loop = "Wait, maybe the answer is in the config file. Let me reconsider the options again."
        think = "Plan: read a.py then run tests.\n\n" + "\n\n".join([loop] * 5)
        kept, dropped = AU.kept_thought(think)
        self.assertEqual(kept.count(loop), 1)                       # 되풀이 문단은 한 번만
        self.assertIn("Plan: read a.py", kept)
        self.assertEqual(dropped, len(think) - len(kept))
        big = "\n\n".join(f"생각 {i} " + "가" * 200 for i in range(100))
        k2, _ = AU.kept_thought(big)
        self.assertLess(len(k2), AU.KEEP_HEAD + AU.KEEP_TAIL + 100)
        self.assertTrue(k2.startswith("생각 0"))
        self.assertTrue(k2.endswith(big[-50:]))                       # 끝(끊긴 자리)은 남는다

    def test_asks_person(self):
        self.assertTrue(AU.asks_person("pip install 이 필요합니다. 진행할까요?"))
        self.assertTrue(AU.asks_person("I can do A or B. Would you like me to continue with A"))
        self.assertTrue(AU.asks_person("Done.\n\nShould the output also be sorted?"))
        self.assertFalse(AU.asks_person("다 했다. 시험 5개 통과."))
        self.assertFalse(AU.asks_person("Fixed. Ran pytest: 12 passed."))

    def test_evidence(self):
        w = {"name": "write_file", "ok": True}
        sh = {"name": "run_shell", "ok": True}
        self.assertEqual(AU.evidence([]), "why_none")
        self.assertEqual(AU.evidence([sh, w]), "why_changed")
        self.assertIsNone(AU.evidence([w, sh]))
        self.assertIsNone(AU.evidence([sh, {"name": "read_file", "ok": True}]))
        self.assertEqual(AU.evidence([w, {"name": "run_shell", "denied": "x"}]), "why_changed")

    def test_find_tests(self):
        d = Path(tempfile.mkdtemp())
        self.assertEqual(AU.find_tests(d), [])
        (d / "tests").mkdir()
        (d / "package.json").write_text(json.dumps({"scripts": {"test": "jest"}}))
        (d / "Makefile").write_text("test:\n\techo hi\n")
        self.assertEqual(AU.find_tests(d), ["make test", "python3 -m pytest -q", "npm test"])


class TSalvageFn(unittest.TestCase):
    def test_shapes(self):
        sv = CO.salvage("write_file", '{"path": "a.py", "content": "def f():\\n    return \\"x\\"\\n    pri')
        self.assertEqual(sv["args"], {"path": "a.py", "content": 'def f():\n    return "x"\n', "append": False})
        self.assertEqual((sv["meta"]["lines"], sv["meta"]["dropped"]), (2, 7))
        sv = CO.salvage("write_file", '{"path": "b.txt", "append": true, "content": "\\u00e9t\\u00e9\\nab\\u00')
        self.assertEqual(sv["args"], {"path": "b.txt", "content": "été\n", "append": True})
        sv = CO.salvage("write_file", '{"path": "c", "content": "x\\ny\\\\')   # 끝에 홀로 남은 역빗금
        self.assertEqual(sv["args"]["content"], "x\n")
        self.assertIsNone(CO.salvage("write_file", '{"content": "x\\ny\\n", "pa'))   # 경로가 없다
        self.assertIsNone(CO.salvage("write_file", '{"path": "a", "content": "한 줄도 안 끝남'))
        self.assertIsNone(CO.salvage("edit_file", '{"path": "a", "old": "x\\n'))
        self.assertIsNone(CO.salvage("write_file", '{"path": "a.py", "con'))


class Base(B122):
    env = {"STEWART_REFLECT": "0", "STEWART_AUTO_GATE": "0"}

    def sess(self, mode="auto", unattended=True, tools=("read_file", "run_shell", "write_file"), **bk):
        p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=list(tools), workdir=self.wd, max_steps=20, max_tokens=500)
        s = C.ChatSession(p, self.backend(**bk), Recorder(self.tmp / "runs", "chat-t"), FakeUI(), stream=False, mode=mode,
                          unattended=unattended)
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        self.addCleanup(lambda: C.T.close_env(s.env))
        return s


class TChatKeep(Base):
    def test_empty_length_continues_with_thought(self):
        s = self.sess(thinking=True)
        seq = [empty_len(), r("답: X")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            self.assertEqual(s.turn("찾아"), "answered")
        self.assertEqual(len(self.sent), 2)
        self.assertIsNot(self.sent[1][1].get("thinking"), False)                 # 생각 켠 채
        last = self.sent[1][2][-1]
        self.assertEqual(last["role"], "user")
        self.assertIn("<앞 생각>", last["content"])
        self.assertIn("둘째 단서", last["content"])                               # 받은 생각을 버리지 않는다
        ev = [e for e in self.events(s) if e.get("kind") == "length_retry"]
        self.assertEqual(ev[0]["next"], "continue")
        self.assertEqual(s.acc.retry["n"], 1)                      # 버린 몫 칸은 그대로 센다
        self.assertEqual(s.st["think_continues"], 1)

    def test_second_empty_last_resort_think_off(self):
        s = self.sess(thinking=True)
        seq = [empty_len(), empty_len("다른 생각.\n\n또 다른 생각."), r("답")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            self.assertEqual(s.turn("찾아"), "answered")
        self.assertIs(self.sent[2][1].get("thinking"), False)                    # 마지막 길만 생각 끔
        self.assertIn("<앞 생각>", json.dumps(self.sent[2][2], ensure_ascii=False))   # 앞 생각은 대화에 남아 있다

    def test_off_knob_is_old_path(self):
        with mock.patch.dict(os.environ, {"STEWART_KEEP_THOUGHT": "0"}):
            s = self.sess(thinking=True)
            seq = [empty_len(), r("답")]
            with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
                s.turn("찾아")
        self.assertIs(self.sent[1][1].get("thinking"), False)
        self.assertNotIn("<앞 생각>", json.dumps(self.sent[1][2], ensure_ascii=False))

    def test_interactive_chat_unchanged(self):
        s = self.sess(thinking=True, unattended=False)
        seq = [empty_len(), r("답")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("찾아")
        self.assertIs(self.sent[1][1].get("thinking"), False)


class TChatSalvage(Base):
    def test_cut_write_is_salvaged(self):
        s = self.sess()
        seq = [cut_write('{"path": "big.py", "content": "a = 1\\nb = 2\\nc = '),
               r(None, calls=[("write_file", {"path": "big.py", "content": "c = 3\n", "append": True})]), r("끝")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            self.assertEqual(s.turn("길게 써"), "answered")
        self.assertEqual((self.wd / "big.py").read_text(), "a = 1\nb = 2\nc = 3\n")
        tool = [m["content"] for m in self.sent[1][2] if m.get("role") == "tool"][0]
        self.assertIn("완성된 2줄", tool)
        self.assertIn("append=true", tool)
        self.assertEqual((s.st["cut_toolcalls"], s.st["cut_salvaged"]), (1, 1))
        ev = [e for e in self.events(s) if e.get("kind") == "toolcall_cut"]
        self.assertEqual(ev[0]["salvaged"]["lines"], 2)

    def test_salvage_off_knob(self):
        with mock.patch.dict(os.environ, {"STEWART_CUT_SALVAGE": "0"}):
            s = self.sess()
            seq = [cut_write('{"path": "big.py", "content": "a = 1\\nb = '), r("끝")]
            with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
                s.turn("길게 써")
        self.assertFalse((self.wd / "big.py").exists())

    def test_run_path_salvaged(self):
        seq = [cut_write('{"path": "big.py", "content": "x = 1\\ny = '), r("끝")]
        with mock.patch.object(engine, "chat", side_effect=self.fake(seq)):
            p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file", "write_file", "run_shell"],
                        workdir=self.wd, max_steps=8, max_tokens=500)
            out = engine.run(p, Backend("fake", "http://x/v1", "m", "q", 100000), "써", Recorder(self.tmp / "runs", "t"))
        self.assertEqual((self.wd / "big.py").read_text(), "x = 1\n")
        self.assertEqual(out["cut_salvaged"], 1)


class TRunKeep(Base):
    def test_run_empty_length_continues(self):
        seq = [empty_len(), r("끝")]
        with mock.patch.object(engine, "chat", side_effect=self.fake(seq)):
            p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file"], workdir=self.wd, max_steps=8)
            out = engine.run(p, self.backend(thinking=True), "찾아", Recorder(self.tmp / "runs", "t"))
        self.assertIsNot(self.sent[1][1].get("thinking"), False)
        self.assertIn("<앞 생각>", self.sent[1][2][-1]["content"])
        self.assertEqual(out["think_continues"], 1)
        self.assertEqual(out["stop_reason"], "completed")


class TGate(Base):
    env = {"STEWART_REFLECT": "0", "STEWART_AUTO_TEST": "0"}   # 엔진이 돌리는 시험(판 172)은 test_u172_long_run2

    def test_question_end_bounced(self):
        s = self.sess()
        seq = [r("cryptography 가 필요합니다. 설치할까요?"), r(None, calls=[("run_shell", {"command": "echo ok"})]), r("다 했다.")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            self.assertEqual(s.turn("해"), "answered")
        self.assertIn("사람이 없다", self.sent[1][2][-1]["content"])
        self.assertEqual(s._last_answer(), "다 했다.")
        gates = [e for e in self.events(s) if e.get("kind") == "auto_gate"]
        self.assertEqual([e["gate"] for e in gates], ["ask", "pass"])           # 판 172: 받는 답도 남긴다
        self.assertEqual(gates[1]["evidence_cmd"], "echo ok")                  # 확인 근거 명령 머리 80자

    def test_unverified_change_bounced_once(self):
        (self.wd / "tests").mkdir()
        s = self.sess()
        seq = [r(None, calls=[("write_file", {"path": "x.py", "content": "print(1)\n"})]), r("다 고쳤다."),
               r(None, calls=[("run_shell", {"command": "python3 x.py"})]), r("고치고 돌려 봤다: 1")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            self.assertEqual(s.turn("고쳐"), "answered")
        note = self.sent[2][2][-1]["content"]
        self.assertIn("끝내기 전 확인", note)
        self.assertIn("python3 -m pytest -q", note)                              # 찾은 시험 명령
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(s.st["gate_returns"], 1)

    def test_gate_cap_and_off(self):
        s = self.sess()
        seq = [r("설치할까요?"), r("정말 할까요?"), r("그래도 할까요?")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("해")
        self.assertEqual(len(self.sent), 3)                                      # 묻기 한 번 + 근거 한 번, 그 뒤는 받는다
        with mock.patch.dict(os.environ, {"STEWART_AUTO_GATE": "0"}):
            self.sent = []
            s2 = self.sess()
            with mock.patch.object(C, "chat", side_effect=self.fake([r("설치할까요?")])):
                s2.turn("해")
        self.assertEqual(len(self.sent), 1)

    def test_interactive_no_gate(self):
        s = self.sess(unattended=False)
        with mock.patch.object(C, "chat", side_effect=self.fake([r("설치할까요?")])):
            s.turn("해")
        self.assertEqual(len(self.sent), 1)


class TReview(Base):
    """eval 목록 5: 끝내기 전 요구 대조(review_on_stop)가 대화 길(chat --once)에도 걸린다 — 파일을 바꾼 차례에 한 번."""
    env = {"STEWART_REFLECT": "0", "STEWART_AUTO_GATE": "0", "STEWART_REVIEW_ON_STOP": "1"}

    def test_review_once_after_change(self):
        from stewart import selfcheck as SC
        s = self.sess()
        seq = [r(None, calls=[("write_file", {"path": "x.py", "content": "print(1)\n"})]), r("다 했다."), r("요구 1: 확인함. 다 했다.")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            self.assertEqual(s.turn("고쳐"), "answered")
        self.assertEqual(self.sent[2][2][-1]["content"], SC.REVIEW)
        self.assertEqual(len(self.sent), 3)

    def test_no_review_without_change(self):
        s = self.sess()
        with mock.patch.object(C, "chat", side_effect=self.fake([r("답")])):
            s.turn("물음")
        self.assertEqual(len(self.sent), 1)


class TLean(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        e = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0"})
        e.start()
        self.addCleanup(e.stop)
        e2 = mock.patch.dict(os.environ, {}, clear=False)
        e2.start()
        self.addCleanup(e2.stop)
        os.environ.pop("STEWART_PROMPT_LANG", None)

    def sess(self, task, lean=True, **kw):
        from stewart.config import load_profile
        p = load_profile("chat")
        p.workdir = self.tmp
        s = C.ChatSession(p, Backend("fake", "http://x/v1", "m", "q", 100000), Recorder(self.tmp / "runs", "c"), FakeUI(),
                          unattended=True, lean=lean, task=task, **kw)
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        self.addCleanup(lambda: C.T.close_env(s.env))
        return s

    def test_english_task(self):
        s = self.sess("Fix the bug in server.py so all tests pass.")
        self.assertEqual(s.plang, "en")
        self.assertEqual(s.system, AU.LEAN_SYSTEM["en"])                          # 한국어 답 강제 줄 없음
        self.assertEqual(sorted(d["function"]["name"] for d in s.tool_defs), sorted(AU.LEAN_TOOLS))
        wf = next(d for d in s.tool_defs if d["function"]["name"] == "write_file")
        self.assertIn("append=true", wf["function"]["description"])               # 도구 설명도 영어판
        size = len(s.system) + len(json.dumps(s.tool_defs, ensure_ascii=False))
        self.assertLess(size, 8500)                                              # 첫 요청 머리 ≈ 2k 토큰(영어 4자 ≈ 1토큰)
        self.assertIn("big files in parts", s.system)

    def test_korean_task(self):
        s = self.sess("server.py 의 버그를 고쳐 시험이 통과하게 하라.")
        self.assertEqual(s.plang, "ko")
        self.assertTrue(s.system.startswith(AU.LEAN_SYSTEM["ko"]))
        self.assertIn("큰 파일은 나눠 쓴다", s.system)
        self.assertIn("한국어로 쓴다", s.system)

    def test_lean_off(self):
        with mock.patch.dict(os.environ, {"STEWART_UNATTENDED_LEAN": "0"}):
            s = self.sess("Fix the bug.")
        self.assertNotEqual(s.system, AU.LEAN_SYSTEM["en"])
        self.assertEqual(s.plang, "ko")
        self.assertIn("web_search", [d["function"]["name"] for d in s.tool_defs] + ["web_search"])
        self.assertGreater(len(s.tool_defs), len(AU.LEAN_TOOLS))

    def test_not_lean_without_flag(self):   # 작업자 꼴 · 허브 메인 꼴 · 대화는 lean 을 받지 않는다
        s = self.sess("Fix the bug.", lean=False)
        self.assertNotEqual(s.system, AU.LEAN_SYSTEM["en"])

    def test_prompt_lang_env_wins(self):
        with mock.patch.dict(os.environ, {"STEWART_PROMPT_LANG": "ko"}):
            s = self.sess("Fix the bug.")
        self.assertEqual(s.plang, "ko")


class TStream(unittest.TestCase):
    """스트리밍 길(chat --once 실제 명령): 되풀이를 끊으면 그때까지의 생각을 넣어 생각 켠 채 잇는다(걸음당 두 번, 그 뒤 끊지 않음)."""

    def test_cut_then_continue(self):
        from tests.test_u159_presto_low import LOOP, Server
        from tests.test_realuse_shape import make_user_shape
        root = Path(tempfile.mkdtemp(prefix="u171-"))
        srv = Server()
        self.addCleanup(srv.close)
        env = make_user_shape(root, srv.url)
        env.update({"STEWART_THINK_REPEAT_CUT": "3", "STEWART_AUTO_GATE": "0"})
        wd = root / "w"
        wd.mkdir()
        p = subprocess.run([sys.executable, "-m", "stewart", "chat", "--once", "--backend", "cloud", "-p", "chat", "--stream",
                            "--workdir", str(wd), "README 첫 줄을 알려 줘"], env=env, cwd=str(root), capture_output=True, text=True,
                           timeout=180)
        self.assertEqual(p.returncode, 0, p.stderr[-800:])
        reqs = srv.requests
        self.assertEqual(len(reqs), 3)
        for q in reqs[1:]:
            self.assertNotEqual((q.get("chat_template_kwargs") or {}).get("enable_thinking"), False)   # 생각 끄지 않는다
        notes = [m for m in reqs[2]["messages"] if m["role"] == "user" and "<앞 생각>" in m["content"]]
        self.assertEqual(len(notes), 2)
        self.assertEqual(notes[0]["content"].count(LOOP.strip()), 1)                 # 되풀이 문단은 한 번만
        evs = [json.loads(x) for q in (root / "home").rglob("events.jsonl") for x in q.read_text(encoding="utf-8").splitlines() if x.strip()]
        cut = [e for e in evs if e.get("kind") == "think_repeat_cut"]
        self.assertEqual([e["next"] for e in cut], ["continue", "continue"])
        self.assertTrue(all("dropped_tokens_est" in e for e in cut))
        self.assertIn("답이다", p.stdout)


if __name__ == "__main__":
    unittest.main()
