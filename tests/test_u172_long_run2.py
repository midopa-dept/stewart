"""판 172: 장기 실행 2단계(longrun.py · entr.py).

- 영어 과제(가벼운 꼴)에서 엔진 알림을 보낼 때 영어로(대화 원문은 그대로).
- 확인 근거 명령 머리 80자를 사건에(받는 답).
- 접기 갈아 끼우기: 시작선 · 목표 크기 · 끔, 접기 모델(옆 모델)로 미리 요약해 둔 것을 접을 때 쓴다, 접기 사건에 걸린 초 · 버린 토큰.
- 큰 셸 출력 줄이기(머리 · 꼬리 · 오류 줄, 전체는 실행 폴더에).
- 진행 노트: 접을 때 대화 끝에, 요약 접기 때는 과제 원문과 함께 머리에, 실행 폴더 progress.md.
- 상한 앞 알림, 엔진이 돌리는 시험(통과면 받고 실패면 출력을 돌려줌).
"""

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from stewart import autonomy as AU
from stewart import chat as C
from stewart import compact as CP
from stewart import entr as EN
from stewart import guard as G
from stewart import longrun as LR
from stewart import reflect as RF
from stewart import selfcheck as SC
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI
from tests.test_u122_repeat_stop import Base as B122, r

SH = lambda cmd: ("run_shell", {"command": cmd})   # noqa: E731


class TEntr(unittest.TestCase):
    def test_known_notes(self):
        self.assertTrue(EN.text(G.NOTE.format(n=3)).startswith("[engine] You made the same call 3 times"))
        t = EN.text(G.CHAT_FINAL_PROMPT.format(why="같은 호출을 결과가 같은 채로 6번 되풀이해"))
        self.assertIn("the same call was repeated 6 times", t)
        self.assertNotRegex(t, "[가-힣]")
        self.assertNotRegex(EN.text(SC.REVIEW), "[가-힣]")
        t = EN.text(RF.CHAT_PROMPT.format(why=RF.WHY["repeated_call"], facts="- x"))
        self.assertIn("In English", t.replace("in English", "In English"))
        self.assertIn("금지:", t)                                   # 엔진이 읽는 줄 머리는 그대로
        out = "결과 본문 그대로\n" + G.NOTE.format(n=2)
        self.assertTrue(EN.text(out).startswith("결과 본문 그대로\n[engine]"))   # 도구 결과 본문은 건드리지 않는다
        self.assertEqual(EN.text("그냥 글"), "그냥 글")

    def test_messages_copy(self):
        msgs = [{"role": "user", "content": SC.REVIEW}, {"role": "assistant", "content": "[엔진] 이건 모델 말"}]
        out = EN.messages(msgs)
        self.assertEqual(msgs[0]["content"], SC.REVIEW)             # 원문은 그대로
        self.assertNotRegex(out[0]["content"], "[가-힣]")
        self.assertEqual(out[1], msgs[1])                           # 모델 말은 옮기지 않는다


class TFns(unittest.TestCase):
    def test_settings(self):
        s = LR.settings({"STEWART_COMPACT_AT": "48000"})
        self.assertEqual((s["at"], s["target"], s["off"]), (48000, 28800, False))
        self.assertTrue(LR.settings({"STEWART_COMPACT_AT": "off"})["off"])
        self.assertEqual(LR.settings({"STEWART_COMPACT_AT": "abc"})["ignored"], ["STEWART_COMPACT_AT"])
        self.assertEqual(LR.settings({}, lean=True)["out_max"], LR.OUT_MAX_LEAN)
        self.assertEqual(LR.settings({}, lean=False)["out_max"], 0)
        a = LR.compactor_args(LR.settings({"STEWART_COMPACT_AT": "48000", "STEWART_COMPACT_TARGET": "30000"}), 100000)
        self.assertAlmostEqual(a["ratio"], 0.48)
        self.assertAlmostEqual(a["keep_share"], 0.24)
        self.assertIsNone(LR.compactor_args(LR.settings({}), 100000))

    def test_reduce(self):
        body = "\n".join(f"line {i}" for i in range(3000))
        body = body.replace("line 1500", "ERROR: boom at 1500")
        text, meta = LR.reduced_text(body, 4000, "ko", "/x/out.txt")
        self.assertLess(len(text), 4600)
        self.assertIn("line 0\n", text)
        self.assertTrue(text.endswith("line 2999"))
        self.assertIn("ERROR: boom at 1500", text)
        self.assertIn("/x/out.txt", text)
        self.assertEqual(meta["error_lines"], 1)
        self.assertIsNone(LR.reduced_text("짧다", 4000, "ko", None))

    def test_evidence_cmd(self):
        calls = [{"name": "run_shell", "raw_arguments": json.dumps({"command": "ls"})},
                 {"name": "write_file", "ok": True, "raw_arguments": "{}"},
                 {"name": "run_shell", "raw_arguments": json.dumps({"command": "python3  -m pytest   -q " + "x" * 100})}]
        self.assertEqual(AU.evidence_cmd(calls), ("python3 -m pytest -q " + "x" * 100)[:80])
        self.assertIsNone(AU.evidence_cmd(calls[:2]))

    def test_side_alt_in_clip(self):
        done = threading.Event()

        def fake_chat(backend, messages, tools=None, **k):
            done.set()
            return {"choices": [{"message": {"content": "요약: 시험 3개 실패(test_a, test_b, test_c)"}}]}, 0.1
        side = LR.Side(Backend("small", "http://y/v1", "s", "q", 32000), fake_chat)
        big = "x" * 5000
        side.submit(big)
        for _ in range(100):
            if side.key(big) in side.done:
                break
            time.sleep(0.01)
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "t"},
                {"role": "tool", "tool_call_id": "1", "content": big}, {"role": "tool", "tool_call_id": "2", "content": "y" * 900}]
        info = CP.clip_block(msgs, 2, 4, 300, alt=side.alt)
        self.assertIn("접기 모델 요약", msgs[2]["content"])
        self.assertIn("test_c", msgs[2]["content"])
        self.assertTrue(msgs[3]["content"].startswith("y" * 300))       # 요약이 없는 것은 결정적 자르기
        self.assertEqual(info["side_summaries"], 1)
        self.assertEqual(side.close()["used"], 1)


class TSideQueue(unittest.TestCase):
    """판 172.1: 옆 모델 미리 요약 — 동시 1개(concurrency), 대기 최근 4개(넘치면 오래된 것부터 버림), 요청 시간 상한, 얼린 결과는 요약 안 함."""

    def mk(self, gate, seen, concurrency=1, timeout_s=600):
        live, peak = [0], [0]

        def fake_chat(backend, messages, tools=None, **k):
            seen.append((backend.timeout_s, messages[1]["content"][:1]))
            live[0] += 1
            peak[0] = max(peak[0], live[0])
            gate.wait(5)
            live[0] -= 1
            return {"choices": [{"message": {"content": "요약 " + messages[1]["content"][:1]}}]}, 0.1
        bk = Backend("small", "http://y/v1", "s", "q", 32000, timeout_s=timeout_s, concurrency=concurrency)
        return LR.Side(bk, fake_chat), peak

    def wait(self, cond):
        for _ in range(300):
            if cond():
                return True
            time.sleep(0.01)
        return False

    def test_queue_cap_drop_and_one_at_a_time(self):
        gate, seen = threading.Event(), []
        side, peak = self.mk(gate, seen)
        texts = [ch * 3000 for ch in "abcdefg"]
        side.submit(texts[0])
        self.assertTrue(self.wait(lambda: seen))                       # a 를 보내는 중(일꾼 하나가 붙잡힘)
        for t in texts[1:]:
            side.submit(t)                                             # b..g 여섯 — 대기 4 넘친 둘(b, c)을 버림
        self.assertEqual(side.stats["dropped"], 2)
        self.assertEqual([q[1][0] for q in side.queue], list("defg"))
        gate.set()
        self.assertTrue(self.wait(lambda: side.stats["done"] == 5))
        self.assertEqual(peak[0], 1)                                   # 동시 요청 1개
        self.assertEqual([x[1] for x in seen], list("adefg"))
        self.assertEqual(seen[0][0], LR.SIDE_TIMEOUT)                   # 요청 시간 상한 120초(백엔드 600초보다 짧게)
        st = side.close()
        self.assertEqual((st["workers"], st["dropped"], st["pending"]), (1, 2, 0))

    def test_frozen_not_summarized(self):
        gate, seen = threading.Event(), []
        side, _ = self.mk(gate, seen)
        a, b, c = "a" * 3000, "b" * 3000, "c" * 3000
        side.submit(a)
        self.assertTrue(self.wait(lambda: seen))
        side.submit(b)
        self.assertIsNone(side.alt(b))                                 # 접기가 요약 없이 지나감 → 얼림, 대기에서 뺌
        side.submit(b)                                                 # 얼린 것은 다시 받지 않는다
        side.submit(c)
        gate.set()
        self.assertTrue(self.wait(lambda: side.stats["done"] == 2))
        self.assertEqual([x[1] for x in seen], ["a", "c"])
        self.assertEqual(side.stats["skipped_frozen"], 1)
        side.close()

    def test_concurrency_from_backend(self):
        gate, seen = threading.Event(), []
        side, peak = self.mk(gate, seen, concurrency=2, timeout_s=30)
        side.submit("a" * 3000)
        side.submit("b" * 3000)
        self.assertTrue(self.wait(lambda: len(seen) == 2))
        self.assertEqual(peak[0], 2)
        self.assertEqual(seen[0][0], 30)                               # 백엔드 상한이 더 짧으면 그것
        gate.set()
        side.close()


class Base(B122):
    env = {"STEWART_REFLECT": "0", "STEWART_AUTO_GATE": "0"}

    def sess(self, task="고쳐", max_steps=20, max_context=100000, **kw):
        p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file", "run_shell", "write_file", "todo_write"],
                    workdir=self.wd, max_steps=max_steps, max_tokens=500)
        bk = Backend("fake", "http://x/v1", "m", "q", max_context, params={"chat_template_kwargs": {"enable_thinking": False}})
        s = C.ChatSession(p, bk, Recorder(self.tmp / "runs", "chat-t"), FakeUI(), stream=False, mode="auto", unattended=True,
                          task=task, **kw)
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        self.addCleanup(lambda: C.T.close_env(s.env))
        return s


class TLeanEnglish(Base):
    def test_notes_sent_in_english(self):
        s = self.sess(task="Fix the bug and make tests pass.", lean=True)
        self.assertEqual(s.plang, "en")
        seq = [r(None, calls=[SH("echo a")]), r(None, calls=[SH("echo a")]), r(None, calls=[SH("echo a")]), r("done")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("Fix the bug and make tests pass.")
        sent = json.dumps([m for m in self.sent[-1][2] if m["role"] in ("user", "tool")], ensure_ascii=False)
        self.assertIn("[engine]", sent)
        self.assertNotIn("[엔진]", sent)
        self.assertIn("[environment info added by the engine", sent)
        self.assertIn("[엔진]", json.dumps(s.messages, ensure_ascii=False))   # 대화 원문(기록)은 한국어 그대로


class TOutput(Base):
    def test_big_shell_output_reduced(self):
        with mock.patch.dict(os.environ, {"STEWART_TOOL_OUTPUT_MAX": "2000"}):
            s = self.sess()
        cmd = "python3 -c \"import sys; [print('row', i) for i in range(2000)]; print('ERROR: bad thing')\" ; seq 1 300"
        seq = [r(None, calls=[SH(cmd)]), r("끝")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("돌려")
        tool = [m["content"] for m in self.sent[1][2] if m.get("role") == "tool"][0]
        self.assertLess(len(tool), 2800)
        self.assertIn("ERROR: bad thing", tool)
        self.assertIn("전체 출력:", tool)
        saved = [e for e in self.events(s) if e.get("kind") == "output_reduced"][0]["saved"]
        self.assertIn("row 1999", Path(saved).read_text())

    def test_off(self):
        with mock.patch.dict(os.environ, {"STEWART_TOOL_OUTPUT_MAX": "0"}):
            s = self.sess()
        self.assertEqual(s.lr["out_max"], 0)


class TCompact(Base):
    def test_at_target_and_progress(self):
        with mock.patch.dict(os.environ, {"STEWART_COMPACT_AT": "8000", "STEWART_COMPACT_TARGET": "4000"}):
            s = self.sess(max_context=40000)
        self.assertAlmostEqual(s.comp.ratio, 8000 / s.comp.max_context)
        big = "z" * 6000
        seq = []
        for i in range(6):
            seq.append(r(None, calls=[SH(f"python3 -c \"print('{i}' * 6000)\"")]))
        seq.append(r("끝"))

        def fake(backend, messages, tools=None, *a, **k):
            self.sent.append((tools is not None, k, json.loads(json.dumps(messages))))
            resp, dt = seq[len(self.sent) - 1]
            resp = json.loads(json.dumps(resp))
            resp["usage"]["prompt_tokens"] = sum(len(json.dumps(m, ensure_ascii=False)) for m in messages) // 2
            return resp, dt
        with mock.patch.object(C, "chat", side_effect=fake):
            s.turn("고쳐")
        comp = [e for e in self.events(s) if e.get("kind") == "compact"]
        self.assertTrue(comp)
        self.assertIn("elapsed_s", comp[0])
        self.assertGreater(comp[0]["dropped_tokens_est"], 0)
        self.assertEqual(comp[0]["at"], 8000)
        notes = [e for e in self.events(s) if e.get("kind") == "progress_note"]
        self.assertTrue(notes)
        sent_after = json.dumps(self.sent[-1][2], ensure_ascii=False)
        self.assertIn("진행 노트", sent_after)
        self.assertIn("최근 명령(확인 근거)", sent_after)
        s.close()
        self.assertIn("진행 노트", (s.rec.dir / "progress.md").read_text())
        del big

    def test_same_note_not_repeated(self):
        s = self.sess()
        n0 = len(s.messages)
        s._progress_note("compact")
        s.messages.append({"role": "assistant", "content": "x"})
        s._progress_note("compact")                                   # 내용이 같으면 다시 넣지 않는다
        self.assertEqual(sum("진행 노트" in str(m.get("content")) for m in s.messages[n0:]), 1)
        s.progress.checks.append(("pytest -q", "0"))
        s._progress_note("compact")
        self.assertEqual(sum("진행 노트" in str(m.get("content")) for m in s.messages[n0:]), 2)

    def test_off(self):
        with mock.patch.dict(os.environ, {"STEWART_COMPACT_AT": "off"}):
            s = self.sess()
        self.assertEqual(s.comp.next_at, float("inf"))

    def test_summary_keeps_task_and_uses_side_backend(self):
        with mock.patch.dict(os.environ, {"STEWART_COMPACT_BACKEND": "small"}), \
                mock.patch.object(LR, "side_backend",
                                  lambda s, d: (Backend("small", "http://y/v1", "s", "q", 32000), None)):
            s = self.sess()
        self.assertEqual(s.summ_backend.name, "small")
        s.messages += [{"role": "user", "content": "과제: 파일 셋을 고쳐라"}]
        for i in range(12):
            s.messages += [{"role": "assistant", "content": f"걸음 {i}"}, {"role": "user", "content": f"계속 {i}"}]
        got = {}

        def summ(chat_fn, backend, text):
            got["backend"] = backend.name
            return "요약 글"
        with mock.patch.object(C, "ask_summary", side_effect=summ):
            info = s.summarize("auto")
        self.assertEqual(got["backend"], "small")
        self.assertTrue(info["task_kept"])
        self.assertIn("[과제 원문]\n과제: 파일 셋을 고쳐라", s.messages[1]["content"])
        self.assertIn("진행 노트", s.messages[1]["content"])
        self.assertGreaterEqual(info["dropped_tokens_est"], 0)


class TLimit(Base):
    def test_steps_note_once(self):
        s = self.sess(max_steps=10)
        seq = [r(None, calls=[SH(f"echo {i}")]) for i in range(9)] + [r("끝")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("해")
        ev = [e for e in self.events(s) if e.get("kind") == "limit_note"]
        self.assertEqual([e["limit"] for e in ev], ["steps"])
        self.assertIn("걸음 상한까지 3걸음", json.dumps(self.sent[6][2], ensure_ascii=False))

    def test_off(self):
        with mock.patch.dict(os.environ, {"STEWART_LIMIT_NOTE": "0"}):
            s = self.sess(max_steps=10)
        self.assertFalse(s.limit_on)


class TAutoTest(Base):
    env = {"STEWART_REFLECT": "0"}

    def mk(self, ok: bool):
        (self.wd / "Makefile").write_text("test:\n\t@echo checking\n\t@" + ("true" if ok else "echo FAIL: x >&2; false") + "\n")

    def test_pass_accepts(self):
        self.mk(True)
        s = self.sess()
        seq = [r(None, calls=[("write_file", {"path": "x.py", "content": "print(1)\n"})]), r("다 했다.")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            self.assertEqual(s.turn("고쳐"), "answered")
        self.assertEqual(len(self.sent), 2)
        ev = [e for e in self.events(s) if e.get("kind") == "auto_test"][0]
        self.assertEqual((ev["command"], ev["passed"]), ("make test", True))
        g = [e for e in self.events(s) if e.get("kind") == "auto_gate"]
        self.assertEqual((g[-1]["gate"], g[-1]["by"]), ("pass", "auto_test"))

    def test_fail_returns_output(self):
        self.mk(False)
        s = self.sess()
        seq = [r(None, calls=[("write_file", {"path": "x.py", "content": "print(1)\n"})]), r("다 했다."), r("고칠 수 없어 그대로 둔다.")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("고쳐")
        note = self.sent[2][2][-1]["content"]
        self.assertIn("make test", note)
        self.assertIn("FAIL: x", note)
        self.assertEqual(s.st["gate_returns"], 1)

    def test_off(self):
        self.mk(True)
        with mock.patch.dict(os.environ, {"STEWART_AUTO_TEST": "0"}):
            s = self.sess()
        seq = [r(None, calls=[("write_file", {"path": "x.py", "content": "print(1)\n"})]), r("다 했다."), r("끝")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("고쳐")
        self.assertIn("make test", self.sent[2][2][-1]["content"])   # 돌리지 않고 찾은 명령만 알린다
        self.assertFalse([e for e in self.events(s) if e.get("kind") == "auto_test"])


if __name__ == "__main__":
    unittest.main()
