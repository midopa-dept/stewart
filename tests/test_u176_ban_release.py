"""판 176: 되짚기에서 다시 하지 않기로 한 호출(금지 · 같은 호출 막음)은 그 뒤 작업 폴더 안 파일 쓰기가 있으면 풀린다.

E2 prove-plus-comm: 되짚기가 `coqc plus_comm.v` 를 금지한 뒤 파일을 고쳐도 같은 확인을 4번 막아, 모델이 빌드 스크립트로 돌아갔다.
- 막힘 → 파일 도구로 고침 → 같은 확인이 돈다(사건 unban why = file_write, 요약 bans_released).
- 고침 없이(읽기만)는 여전히 막힌다.
- 셸로 쓴 것(`>` 넘김)도 고침으로 본다. 되짚기 뒤 같은 호출 막음(_blocked)도 함께 풀린다.
- 작업 폴더 밖 경로는 쓰기로 세지 않는다.
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import chat as C, steer as ST
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI
from tests.test_u170_unattended import r

CHECK = "wc -c plus.txt"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.wd = self.tmp / "work"
        self.wd.mkdir()
        (self.wd / "plus.txt").write_text("a")
        e = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0"})
        e.start()
        self.addCleanup(e.stop)

    def sess(self):
        p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file", "write_file", "run_shell"],
                    workdir=self.wd, max_steps=10)
        b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0)
        s = C.ChatSession(p, b, Recorder(self.tmp / "runs", "c"), FakeUI(), stream=False, mode="auto")
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        self.addCleanup(lambda: C.T.close_env(s.env))
        s._add_ban(ST.Ban("run_shell", CHECK, shape_=ST.shape(CHECK), source="reflect"))   # 되짚기 결론 꼴의 금지
        return s

    def go(self, s, seq):
        with mock.patch.object(C, "chat", side_effect=seq), mock.patch.object(C, "chat_stream", side_effect=seq):
            s.turn("해")
        tools = [m for m in s.messages if m["role"] == "tool"]
        ev = [json.loads(x) for x in (s.rec.dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        return tools, ev


class TRelease(Base):
    def test_fix_then_same_check_runs(self):   # prove-plus-comm 꼴
        s = self.sess()
        tools, ev = self.go(s, [r(calls=[("run_shell", {"command": CHECK})]),
                                r(calls=[("read_file", {"path": "plus.txt"})]),   # 덮어쓰기 전 읽기(엔진 규칙)
                                r(calls=[("write_file", {"path": "plus.txt", "content": "고침"})]),
                                r(calls=[("run_shell", {"command": CHECK})]), r("끝")])
        self.assertIn("되짚기에서 다시 하지 않기로 한 호출", tools[0]["content"])
        self.assertFalse([e for e in ev if e["kind"] == "unban" and e["step"] < 3])   # 읽기로는 풀리지 않는다
        self.assertNotIn("되짚기에서", tools[3]["content"])
        self.assertIn("[exit 0]", tools[3]["content"])
        un = [e for e in ev if e["kind"] == "unban"]
        self.assertEqual([(e["why"], e["tool"], e["source"], e["hits"]) for e in un], [("file_write", "write_file", "reflect", 1)])
        self.assertEqual(un[0]["path"], str(self.wd / "plus.txt"))
        self.assertEqual(s.bans, [])
        self.assertEqual(s.summary()["bans_released"], 1)

    def test_no_fix_still_blocked(self):
        s = self.sess()
        tools, ev = self.go(s, [r(calls=[("run_shell", {"command": CHECK})]),
                                r(calls=[("read_file", {"path": "plus.txt"})]),
                                r(calls=[("run_shell", {"command": "cd . && " + CHECK})]), r("끝")])
        self.assertIn("되짚기에서 다시 하지 않기로 한 호출", tools[0]["content"])
        self.assertIn("되짚기에서 다시 하지 않기로 한 호출", tools[2]["content"])   # 글자가 달라도 같은 꼴이면 막힌다
        self.assertFalse([e for e in ev if e["kind"] == "unban"])
        self.assertEqual(len(s.bans), 1)
        self.assertEqual(s.bans[0].hits, 2)
        self.assertNotIn("bans_released", s.summary())

    def test_shell_write_releases(self):
        s = self.sess()
        tools, ev = self.go(s, [r(calls=[("run_shell", {"command": "echo b > plus.txt"})]),
                                r(calls=[("run_shell", {"command": CHECK})]), r("끝")])
        self.assertIn("[exit 0]", tools[1]["content"])
        self.assertEqual([e["tool"] for e in ev if e["kind"] == "unban"], ["run_shell"])

    def test_blocked_same_call_cleared(self):   # 같은 차례 안 같은 호출 막음(_blocked, 차례마다 새로)도 함께 풀린다
        s = self.sess()
        raw = json.dumps({"command": "cat plus.txt"}, ensure_ascii=False)
        s._blocked["run_shell\0" + raw] = True
        s._release_bans("read_file", {"path": "plus.txt"}, True, 1)           # 읽기로는 그대로
        self.assertEqual((len(s._blocked), len(s.bans)), (1, 1))
        s._release_bans("write_file", {"path": "plus.txt"}, True, 2)
        self.assertEqual((s._blocked, s.bans), ({}, []))
        self.assertEqual(s.st["bans_released"], 2)   # 금지 하나 + 같은 호출 막음 하나

    def test_outside_not_counted(self):
        s = self.sess()
        self.assertEqual(s._wd_writes("write_file", {"path": str(self.tmp / "밖.txt")}, True), [])
        self.assertEqual(s._wd_writes("write_file", {"path": "plus.txt"}, False), [])          # 실패한 쓰기는 아니다
        self.assertEqual(s._wd_writes("run_shell", {"command": f"echo x > {self.tmp}/밖.txt"}, True), [])
        self.assertEqual(s._wd_writes("run_shell", {"command": "echo x > in.txt"}, True), [str(self.wd / "in.txt")])
        self.assertEqual(s._wd_writes("read_file", {"path": "plus.txt"}, True), [])


if __name__ == "__main__":
    unittest.main()
