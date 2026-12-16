"""SW-53 2단계에서 찾은 결함 둘(끝내기 앞 확인, STEWART_AUTO_GATE 무인 기본 켬).

1. run 길이 run_shell 이 없는 읽기 전용 프로필(read_file · list_dir · search · glob)에도 why_none("실행으로 확인한 근거가
   없다")을 걸었다. 도구 목록에 run_shell 이 없으면 why_none 은 걸지 않는다. 묻고 끝냄 되돌림(ask) · run_shell 있는 프로필의
   확인은 그대로다(양성 대조).
2. evidence() 가 "없는 도구: run_shell" 로 돌지 않은 호출까지 확인 근거로 셌다(denied · parse_error 만 걸렀다). 없는 도구
   호출은 근거가 아니다.
3. 할 수 없는 확인은 요구하지 않는다: 쓰기 도구는 있고 run_shell 은 없는 프로필도 run 길이 why_changed 를
   걸지 않는다 — 대화 길처럼 확인 전체를 건너뛴다. 묻고 끝냄 되돌림은 그대로.
"""

import unittest

from stewart import autonomy as AU
from tests.test_u170_unattended import r
from tests.test_u175_run_path import Base

RO = ("read_file", "list_dir", "search", "glob")
MARKS = ("끝내기 전 확인", "Check before finishing", "run_shell")


def gate_notes(sent):
    return [m["content"] for msgs in sent for m in msgs
            if m["role"] == "user" and isinstance(m.get("content"), str) and any(k in m["content"] for k in MARKS[:2])]


class TEvidence(unittest.TestCase):
    def test_none_without_run_shell_in_tools(self):
        self.assertIsNone(AU.evidence([], list(RO)))
        self.assertIsNone(AU.evidence([{"name": "read_file", "ok": True}], list(RO)))

    def test_none_kept_when_run_shell_in_tools(self):
        self.assertEqual(AU.evidence([], [*RO, "run_shell"]), "why_none")

    def test_tools_not_given_unchanged(self):   # 대화 길(chat.py)은 tools 를 넘기지 않는다 — 옛 꼴 그대로
        self.assertEqual(AU.evidence([]), "why_none")

    def test_why_changed_unchanged(self):
        calls = [{"name": "write_file", "ok": True}]
        self.assertEqual(AU.evidence(calls, ["write_file"]), "why_changed")
        self.assertEqual(AU.evidence(calls, ["write_file", "run_shell"]), "why_changed")


class TUnknownTool(unittest.TestCase):
    UNK = {"name": "run_shell", "ok": False, "unknown_tool": True, "result": "없는 도구: run_shell. 쓸 수 있는 도구: [...]"}

    def test_unknown_run_shell_not_evidence(self):
        self.assertEqual(AU.evidence([self.UNK]), "why_none")
        self.assertEqual(AU.evidence([{"name": "write_file", "ok": True}, self.UNK]), "why_changed")
        self.assertIsNone(AU.evidence_cmd([self.UNK]))

    def test_result_prefix_alone(self):   # 표시 없이 결과 글만 있는 옛 기록도 근거가 아니다
        c = {"name": "run_shell", "ok": False, "result": "없는 도구: run_shell. 쓸 수 있는 도구: []"}
        self.assertEqual(AU.evidence([c]), "why_none")

    def test_real_run_shell_still_evidence(self):   # 실패한 실행(종료 코드 1)도 실행은 실행 — 근거로 친다(옛 꼴)
        c = {"name": "run_shell", "ok": False, "raw_arguments": '{"command": "pytest -q"}', "result": "[exit 1] ..."}
        self.assertIsNone(AU.evidence([{"name": "write_file", "ok": True}, c]))
        self.assertEqual(AU.evidence_cmd([c]), "pytest -q")


class TRunPath(Base):
    def test_ro_profile_no_verify(self):   # 음성: 읽기 전용 프로필은 확인 말 0번, 첫 답을 그대로 받는다
        s, sent, ev, _ = self.run_seq([r("끝"), r("끝")], prof=self.prof(tools=RO), unattended=True)
        self.assertEqual((s["stop_reason"], len(sent)), ("completed", 1))
        self.assertEqual([e["gate"] for e in ev if e["kind"] == "auto_gate"], ["pass"])
        self.assertEqual(gate_notes(sent), [])
        self.assertFalse([e for e in ev if e["kind"] == "auto_gate_tests"])
        self.assertIs(s["autonomy"]["gate"], True)

    def test_ro_profile_en_no_verify(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"STEWART_PROMPT_LANG": "en"}):
            s, sent, ev, _ = self.run_seq([r("done"), r("done")], prof=self.prof(tools=RO), unattended=True)
        self.assertEqual(len(sent), 1)
        self.assertEqual(gate_notes(sent), [])

    def test_ro_profile_ask_still_returned(self):   # 묻고 끝냄 되돌림은 그대로
        s, sent, ev, _ = self.run_seq([r("이렇게 할까요?"), r("끝"), r("끝")], prof=self.prof(tools=RO), unattended=True)
        self.assertEqual([e["gate"] for e in ev if e["kind"] == "auto_gate"], ["ask", "pass"])
        self.assertEqual(len(sent), 2)
        self.assertEqual(gate_notes(sent), [])

    def test_run_shell_profile_still_verified(self):   # 양성 대조: run_shell 이 있으면 그대로 걸린다
        s, sent, ev, _ = self.run_seq([r("끝"), r("끝")], prof=self.prof(tools=(*RO, "run_shell")), unattended=True)
        self.assertEqual([e["gate"] for e in ev if e["kind"] == "auto_gate"], ["verify", "pass"])
        self.assertEqual(len(sent), 2)
        self.assertEqual(len(gate_notes(sent)), 1)
        self.assertIn("run_shell", gate_notes(sent)[0])

    def test_write_no_run_shell_no_verify(self):   # 쓰기 있음 · run_shell 없음: 파일을 바꿔도 run 길 확인 0번
        seq = [r(None, [("write_file", {"path": "b.txt", "content": "b"})]), r("끝"), r("끝")]
        s, sent, ev, _ = self.run_seq(seq, prof=self.prof(tools=("read_file", "write_file")), unattended=True)
        self.assertEqual((self.wd / "b.txt").read_text(), "b")
        self.assertEqual(len(sent), 2)
        self.assertEqual([e["gate"] for e in ev if e["kind"] == "auto_gate"], ["pass"])
        self.assertFalse([e for e in ev if e["kind"] in ("auto_gate_tests", "auto_test")])
        self.assertEqual(gate_notes(sent), [])

    def test_write_no_run_shell_unknown_call_no_verify(self):   # 같은 프로필에서 없는 run_shell 을 불러도 확인 0번, 근거 명령 없음
        seq = [r(None, [("write_file", {"path": "b.txt", "content": "b"})]), r(None, [("run_shell", {"command": "cat b.txt"})]),
               r("끝"), r("끝")]
        s, sent, ev, _ = self.run_seq(seq, prof=self.prof(tools=("read_file", "write_file")), unattended=True)
        gates = [e for e in ev if e["kind"] == "auto_gate"]
        self.assertEqual([e["gate"] for e in gates], ["pass"])
        self.assertIsNone(gates[0].get("evidence_cmd"))
        self.assertEqual(gate_notes(sent), [])

    def test_write_no_run_shell_ask_still_returned(self):   # 묻고 끝냄 되돌림은 그대로
        seq = [r(None, [("write_file", {"path": "b.txt", "content": "b"})]), r("이렇게 할까요?"), r("끝"), r("끝")]
        s, sent, ev, _ = self.run_seq(seq, prof=self.prof(tools=("read_file", "write_file")), unattended=True)
        self.assertEqual([e["gate"] for e in ev if e["kind"] == "auto_gate"], ["ask", "pass"])
        self.assertEqual(gate_notes(sent), [])

    def test_write_with_run_shell_still_why_changed(self):   # 양성 대조: run_shell 이 있으면 바꾼 뒤 실행 없음은 그대로 걸린다
        seq = [r(None, [("write_file", {"path": "b.txt", "content": "b"})]), r("끝"), r("끝")]
        s, sent, ev, _ = self.run_seq(seq, prof=self.prof(tools=("read_file", "write_file", "run_shell")), unattended=True)
        self.assertEqual([e["gate"] for e in ev if e["kind"] == "auto_gate"], ["verify", "pass"])
        self.assertEqual(len(gate_notes(sent)), 1)
        self.assertIn("마지막으로 파일을 바꾼 뒤", gate_notes(sent)[0])

    def test_ro_profile_unknown_run_shell_no_verify(self):   # 읽기 전용 + 없는 run_shell 호출: 근거 아님, 그래도 why_none 은 안 건다
        seq = [r(None, [("run_shell", {"command": "ls"})]), r("끝"), r("끝")]
        s, sent, ev, _ = self.run_seq(seq, prof=self.prof(tools=RO), unattended=True)
        gates = [e for e in ev if e["kind"] == "auto_gate"]
        self.assertEqual([e["gate"] for e in gates], ["pass"])
        self.assertIsNone(gates[0].get("evidence_cmd"))
        self.assertEqual(gate_notes(sent), [])


if __name__ == "__main__":
    unittest.main()
