"""판 173: 35B-A3B 전용 고리(reqloop.py) — 요구 목록 문 · 요구별 근거 문 · 실행 꼴 판정 · 확인 자리 · 과제 단서.

손잡이 다섯은 기본 끔이다 — 끄면 도구 정의 · 지시문 · todo_write 꼴이 판 172.1 그대로여야 한다.
"""

import json
import os
import unittest
from unittest import mock

from stewart import chat as C
from stewart import reqloop as RQ
from stewart import tools as T
from tests.test_u122_repeat_stop import r
from tests.test_u172_long_run2 import Base

SH = lambda cmd: ("run_shell", {"command": cmd})   # noqa: E731
TODO = lambda *items: ("todo_write", {"items": list(items)})   # noqa: E731
KNOBS = ("STEWART_REQ_PLAN", "STEWART_REQ_EVIDENCE", "STEWART_EVIDENCE_STRICT", "STEWART_CHECK_DIR", "STEWART_TASK_HINTS")


class TJudge(unittest.TestCase):
    def test_view(self):
        for c in ("ls", "ls -la /app", "cat out.csv", "head -3 x | wc -l", "cd /app && cat a.txt", "FOO=1 cat x",
                  "find . -name '*.py' ; pwd", "echo hi", "stat x && file x && tree", "which python3 || type python3", "",
                  "export A=1 && cat x", "set -e; ls", "true", "# 확인\necho hi", "cd /a\n# note\nwc -l f"):
            self.assertEqual(RQ.judge(c), "view", c)

    def test_exec(self):
        for c in ("python3 x.py", "./solve 3 4", "bash x.sh", "make", "make test", "sqlite3 db.sqlite 'select 1'",
                  "cat a && python3 b.py", "ls | grep -q foo", "diff a b", "curl -s localhost:8000", "cd /app && ./run",
                  "pytest -q", "test -f out.csv", "./ls", "# Verify\necho x\noligotm -tp 1 ACGT", "set -e; python3 a.py",
                  "export A=1; ./run"):
            self.assertEqual(RQ.judge(c), "exec", c)


class TSettings(unittest.TestCase):
    def test_default_off(self):
        s = RQ.settings({})
        self.assertFalse(s["any"] or s["kinds"])
        self.assertIsNone(s["check_dir"])

    def test_check_dir(self):
        self.assertEqual(RQ.check_dir({"STEWART_CHECK_DIR": "1", "TMPDIR": ""}), "/tmp/stewart-check")
        self.assertEqual(RQ.check_dir({"STEWART_CHECK_DIR": "1"}), "/tmp/stewart-check")
        self.assertEqual(RQ.check_dir({"STEWART_CHECK_DIR": "1", "TMPDIR": "/x/t/"}), "/x/t/stewart-check")
        self.assertEqual(RQ.check_dir({"STEWART_CHECK_DIR": "/y/chk"}), "/y/chk")
        self.assertIsNone(RQ.check_dir({"STEWART_CHECK_DIR": "0"}))


class THints(unittest.TestCase):
    def test_cues(self):
        task = ("Write /app/solve.py. Running it should output exactly `7` for input 3 4.\n"
                "```\n$ python3 /app/solve.py 3 4\n7\n```\nThe file must be executable.\n$ ./run.sh")
        h = RQ.hints(task)
        joined = "\n".join(h)
        self.assertIn("$ python3 /app/solve.py 3 4", joined)
        self.assertIn("$ ./run.sh", joined)
        self.assertTrue(any("should output exactly" in x for x in h))
        self.assertTrue(any("must be executable" in x for x in h))
        self.assertLessEqual(sum(len(x) for x in h), RQ.HINT_MAX)
        self.assertEqual(RQ.hints("그냥 고쳐"), [])


class TStatus(unittest.TestCase):
    def call(self, name, args, ok=True):
        return {"name": name, "ok": ok, "raw_arguments": json.dumps(args)}

    def test_reqs_loose(self):
        self.assertEqual(len(RQ.reqs([{"content": "a", "status": "done"}, {"content": "b", "status": "pending"}])), 2)
        self.assertEqual([t["content"] for t in RQ.reqs([{"content": "a", "status": "done", "kind": "req"},
                                                         {"content": "b", "status": "done", "kind": "step"}])], ["a"])

    def test_evidence_after_last_write_and_exec(self):
        calls = [self.call("run_shell", {"command": "python3 x.py"}), self.call("write_file", {"path": "x.py"}),
                 self.call("run_shell", {"command": "cat x.py"})]
        todos = [{"content": "x 가 7", "status": "done", "kind": "req", "evidence": "python3 x.py"},
                 {"content": "파일 있음", "status": "done", "kind": "req", "evidence": "cat x.py"}]
        st = RQ.status(todos, calls, strict=True)   # python3 x.py 는 쓰기 앞, cat 은 보기 꼴
        self.assertEqual((st["total"], st["with_evidence"], st["without"]), (2, 0, 2))
        self.assertEqual(RQ.status(todos, calls, strict=False)["with_evidence"], 1)   # 엄격 끔: 아무 run_shell
        calls.append(self.call("run_shell", {"command": "cd /w &&  python3   x.py"}))
        st = RQ.status(todos, calls, strict=True)
        self.assertEqual((st["with_evidence"], st["missing"]), (1, ["파일 있음"]))


class TTodoWrite(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        self.env = T.ToolEnv(workdir=Path(tempfile.mkdtemp()))

    def test_kind_rejected_when_off(self):
        ok, msg = T.todo_write(self.env, [{"content": "a", "status": "pending", "kind": "req"}])
        self.assertFalse(ok)
        self.assertIn("모르는 키", msg)

    def test_kind_when_on(self):
        self.env.todo_kinds = True
        ok, msg = T.todo_write(self.env, [{"content": "a", "status": "done", "kind": "req", "evidence": "python3 a.py"},
                                          {"content": "b", "status": "pending", "kind": "step"}])
        self.assertTrue(ok, msg)
        self.assertIn("[req] a — evidence: python3 a.py", msg)
        self.assertEqual(self.env.todos[1], {"content": "b", "status": "pending", "kind": "step"})
        ok, msg = T.todo_write(self.env, [{"content": "a", "status": "done", "kind": "goal"}])
        self.assertFalse(ok)


class TOff(Base):
    """손잡이를 주지 않으면 판 172.1 과 같다: 도구 정의 · 지시문 · 쓰기 길이 그대로."""
    env = {"STEWART_REFLECT": "0", "STEWART_AUTO_GATE": "0", **{k: "0" for k in KNOBS}}

    def test_same_as_before(self):
        with mock.patch.dict(os.environ, {k: "" for k in KNOBS}):
            for k in KNOBS:
                os.environ.pop(k, None)
            s = self.sess(lean=True, task="Fix it.")
        td = [d for d in s.tool_defs if d["function"]["name"] == "todo_write"][0]
        props = td["function"]["parameters"]["properties"]["items"]["items"]["properties"]
        self.assertEqual(sorted(props), ["content", "status"])
        self.assertNotIn(RQ.SYSTEM_LINE["en"], s.system)
        self.assertFalse(getattr(s.env, "todo_kinds", False))
        seq = [r(None, calls=[("write_file", {"path": "x.py", "content": "print(1)\n"})]), r("done")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("Fix it.")
        self.assertTrue((self.wd / "x.py").exists())
        kinds = {e.get("kind") for e in self.events(s)}
        self.assertFalse(kinds & {"req_plan", "req_evidence", "evidence_judge", "check_dir"})
        s.close()
        self.assertNotIn("reqs", s.summary())
        self.assertNotIn("reqloop", s.summary()["autonomy"])


class TPlan(Base):
    env = {"STEWART_REFLECT": "0", "STEWART_AUTO_GATE": "0", "STEWART_REQ_PLAN": "1"}

    def test_hold_then_pass(self):
        s = self.sess()
        self.assertIn("kind", json.dumps([d for d in s.tool_defs if d["function"]["name"] == "todo_write"][0], ensure_ascii=False))
        self.assertIn(RQ.SYSTEM_LINE["ko"], s.system)
        w = ("write_file", {"path": "x.py", "content": "print(1)\n"})
        seq = [r(None, calls=[w]),
               r(None, calls=[TODO({"content": "x.py 가 1 을 낸다", "status": "pending", "kind": "req"})]),
               r(None, calls=[w]), r("다 했다."), r("다 했다.")]   # 끝 하나는 할 일 갱신 넛지(판 85) 몫
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("x.py 를 만들어")
        held = [m["content"] for m in self.sent[1][2] if m.get("role") == "tool"][-1]
        self.assertIn("요구 목록", held)
        self.assertIn("돌리지 않았다", held)
        self.assertTrue((self.wd / "x.py").exists())
        ev = [e for e in self.events(s) if e.get("kind") == "req_plan"]
        self.assertEqual([(e["gate"], e["items"]) for e in ev], [("hold", 0), ("pass", 1)])
        self.assertEqual(s.st["req_returns"], 1)

    def test_answer_only_no_gate(self):
        s = self.sess()
        seq = [r(None, calls=[("read_file", {"path": "a.txt"})]), r(None, calls=[SH("cat a.txt")]), r("안에 '안 파일' 이 있다.")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            self.assertEqual(s.turn("a.txt 에 뭐가 있나?"), "answered")
        self.assertEqual(len(self.sent), 3)
        self.assertFalse([e for e in self.events(s) if e.get("kind") == "req_plan"])

    def test_cap_one(self):
        s = self.sess()
        w = ("write_file", {"path": "x.py", "content": "print(1)\n"})
        seq = [r(None, calls=[w]), r(None, calls=[w]), r("다 했다.")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("x.py 를 만들어")
        self.assertTrue((self.wd / "x.py").exists())
        self.assertEqual([e["gate"] for e in self.events(s) if e.get("kind") == "req_plan"], ["hold", "cap"])

    def test_hints_and_check_dir_in_note(self):
        with mock.patch.dict(os.environ, {"STEWART_TASK_HINTS": "1", "STEWART_CHECK_DIR": "1", "TMPDIR": ""}):
            s = self.sess(task="solve.py 를 만든다. `python3 solve.py 3 4` 는 7 을 출력해야 한다.")
        seq = [r(None, calls=[SH("touch y")]), r("다 했다.")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("solve.py 를 만든다. `python3 solve.py 3 4` 는 7 을 출력해야 한다.")
        held = [m["content"] for m in self.sent[1][2] if m.get("role") == "tool"][-1]
        self.assertIn("/tmp/stewart-check/", held)
        self.assertIn("`python3 solve.py 3 4`", held)
        self.assertFalse((self.wd / "y").exists())
        s.close()
        cd = [e for e in self.events(s) if e.get("kind") == "check_dir"][0]
        self.assertEqual(cd["path"], "/tmp/stewart-check")


class TEvidence(Base):
    env = {"STEWART_REFLECT": "0", "STEWART_AUTO_GATE": "1", "STEWART_AUTO_TEST": "0",
           "STEWART_REQ_EVIDENCE": "1", "STEWART_EVIDENCE_STRICT": "1"}

    def test_view_is_not_evidence_then_exec(self):
        s = self.sess()
        req = {"content": "x.py 가 1 을 낸다", "kind": "req"}
        seq = [r(None, calls=[TODO({**req, "status": "pending"})]),
               r(None, calls=[("write_file", {"path": "x.py", "content": "print(1)\n"})]),
               r(None, calls=[SH("cat x.py")]),
               r(None, calls=[TODO({**req, "status": "done", "evidence": "cat x.py"})]),
               r("다 했다."),
               r(None, calls=[SH("python3 x.py")]),
               r(None, calls=[TODO({**req, "status": "done", "evidence": "python3 x.py"})]),
               r("다 했다. python3 x.py 가 1 을 냈다.")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            self.assertEqual(s.turn("x.py 를 만들어"), "answered")
        self.assertEqual(len(self.sent), 8)
        note = self.sent[5][2][-1]["content"]
        self.assertIn("x.py 가 1 을 낸다", note)
        self.assertIn("보기 명령은 근거가 아니다", note)
        judges = [(e["judge"], e["cmd80"]) for e in self.events(s) if e.get("kind") == "evidence_judge"]
        self.assertEqual(judges, [("view", "cat x.py"), ("exec", "python3 x.py")])
        rev = [e for e in self.events(s) if e.get("kind") == "req_evidence"]
        self.assertEqual([(e["gate"], e["missing"]) for e in rev], [("return", 1), ("pass", 0)])
        self.assertEqual(rev[0]["n"], 1)
        s.close()
        self.assertEqual(s.summary()["reqs"], {"total": 1, "with_evidence": 1, "without": 0})
        self.assertTrue(s.summary()["autonomy"]["reqloop"]["strict"])

    def test_cap_two(self):
        s = self.sess()
        seq = [r(None, calls=[TODO({"content": "a", "status": "pending", "kind": "req"})]),
               r("다 했다."), r("다 했다."), r("다 했다.")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            self.assertEqual(s.turn("해"), "answered")
        self.assertEqual([e["gate"] for e in self.events(s) if e.get("kind") == "req_evidence"], ["return", "return", "cap"])
        self.assertEqual(s.st["req_returns"], 2)

    def test_open_near_step_limit(self):
        s = self.sess(max_steps=4)
        seq = [r(None, calls=[TODO({"content": "a", "status": "pending", "kind": "req"})]), r("다 했다.")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            self.assertEqual(s.turn("해"), "answered")
        self.assertEqual([e["gate"] for e in self.events(s) if e.get("kind") == "req_evidence"], ["steps"])

    def test_no_list_falls_back_to_verify(self):
        s = self.sess()
        seq = [r(None, calls=[("write_file", {"path": "x.py", "content": "print(1)\n"})]), r("다 했다."), r("끝")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("고쳐")
        self.assertFalse([e for e in self.events(s) if e.get("kind") == "req_evidence"])
        self.assertIn("verify", [e["gate"] for e in self.events(s) if e.get("kind") == "auto_gate"])

    def test_english_note(self):
        s = self.sess(task="Make x.py print 1.", lean=True)
        self.assertEqual(s.plang, "en")
        seq = [r(None, calls=[TODO({"content": "x.py prints 1", "status": "pending", "kind": "req"})]), r("done"), r("done"), r("done"), r("done")]
        with mock.patch.object(C, "chat", side_effect=self.fake(seq)):
            s.turn("Make x.py print 1.")
        note = self.sent[2][2][-1]["content"]
        self.assertTrue(note.startswith("[engine] Before finishing"), note)
        self.assertIn("x.py prints 1", note)


if __name__ == "__main__":
    unittest.main()
