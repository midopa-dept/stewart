"""판 179 P3: 끝내기 앞 조건 대조(accept.py, STEWART_ACCEPT_CHECK) — 과제 글에서 뽑은 조건을 엔진이 출력 파일로 대조해 한 번 되돌린다."""

import tempfile
import os
import unittest
from unittest import mock
from pathlib import Path

from stewart import accept as A
from tests.u179_harness import kinds, run, tc

KEY_TASK = ("The access key in vault.cfg was stored in this format: KEY=XXXXXXXXXX\n"
            "- It is exactly 22 characters long\n- It starts with \"Q7M\" and ends with \"K2Z\"\n"
            "- The key contains only uppercase letters and digits\n\n"
            "You may try several candidates. Write each matching key you find, one per line, to the file: /work/found_keys.txt")


class TConditions(unittest.TestCase):
    def test_task_shape(self):
        self.assertEqual(A.conditions(KEY_TASK), {"path": "/work/found_keys.txt", "length": 22, "starts": "Q7M", "ends": "K2Z",
                                             "charset": "upper_digits"})

    def test_korean(self):
        c = A.conditions('답을 `out/answer.txt` 에 써라. 정확히 5자, "Q" 로 시작하고 숫자만 쓴다.')
        self.assertEqual(c["path"], "out/answer.txt")
        self.assertEqual(c["length"], 5)
        self.assertEqual(c["starts"], "Q")
        self.assertEqual(c["charset"], "digits")

    def test_no_path_no_conditions(self):
        self.assertEqual(A.conditions("Make the tests pass. The name is exactly 8 characters long."), {})
        self.assertEqual(A.conditions("Write the result to the file: out.txt"), {})   # 경로만 — 대조할 조건 없음

    def test_json_and_lines(self):
        c = A.conditions("Save the report to /app/report.json with exactly 3 lines")
        self.assertTrue(c["json"])
        self.assertEqual(c["lines"], 3)


class TCheck(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.c = {**A.conditions(KEY_TASK), "path": str(self.d / "r.txt")}

    def test_fragment_fails(self):
        (self.d / "r.txt").write_text("KEY=Q7MP5R2T9ZA\n")
        k = A.check(self.c, self.d)
        self.assertTrue(A.failed(k))
        self.assertEqual(k["result"]["length"], "fail")
        note = A.note(self.c, k, "en")
        self.assertIn("exactly 22 characters", note)
        self.assertIn("15/11", note)
        self.assertIn("ends with K2Z", note)

    def test_one_matching_line_passes(self):
        (self.d / "r.txt").write_text("Q7MP5R2T9ZA\nQ7MABCDEFGHIJKLMNOPK2Z\n")
        k = A.check(self.c, self.d)
        self.assertFalse(A.failed(k), k)

    def test_key_value_line_passes(self):   # 판 179 판정 — 판 182 ① 부터는 STEWART_ACCEPT_WHOLE=0 일 때만(test_u182_accept)
        (self.d / "r.txt").write_text("KEY=Q7MABCDEFGHIJKLMNOPK2Z\n")
        with mock.patch.dict(os.environ, {A.ENV_WHOLE: "0"}):
            self.assertFalse(A.failed(A.check(self.c, self.d)))

    def test_missing_file_fails(self):
        k = A.check(self.c, self.d)
        self.assertEqual(k["result"], {"path": "fail"})

    def test_bad_json(self):
        (self.d / "x.json").write_text("{bad")
        k = A.check({"path": "x.json", "json": True}, self.d)
        self.assertEqual(k["result"]["json"], "fail")


TASK = 'Find the code. Write it to the file: codes.txt\n- It is exactly 7 characters long\n- It starts with "AB"'
WRONG = [{"role": "assistant", "content": None, "tool_calls": [tc(1, "write_file", {"path": "codes.txt", "content": "CODE=AB12\n"})]},
         {"role": "assistant", "content": None, "tool_calls": [tc(2, "run_shell", {"command": "cat codes.txt"})]},
         {"role": "assistant", "content": "Done."},
         {"role": "assistant", "content": "Done again."},
         {"role": "assistant", "content": "Done."}]


class TChat(unittest.TestCase):
    def test_returns_once_then_passes(self):
        r = run(WRONG, TASK, env={"STEWART_AUTO_GATE": "0"})
        ev = kinds(r, "accept_check")
        self.assertEqual([e["action"] for e in ev], ["return", "pass"])
        self.assertTrue(ev[1].get("after_return"))
        notes = [m["content"] for m in r["messages"] if m.get("role") == "user" and "does not meet the conditions" in str(m.get("content"))]
        self.assertEqual(len(notes), 1)
        self.assertEqual(r["summary"].get("accept_returns"), 1)

    def test_fixed_after_return(self):
        s = WRONG[:3] + [{"role": "assistant", "content": None, "tool_calls": [tc(3, "write_file", {"path": "codes.txt", "content": "AB12345\n"})]},
                         {"role": "assistant", "content": "Done."}]
        ev = kinds(run(s, TASK, env={"STEWART_AUTO_GATE": "0"}), "accept_check")
        self.assertEqual(ev[-1]["result"], {"path": "ok", "length": "ok", "starts": "ok"})

    def test_off_attended_and_no_conditions(self):
        self.assertEqual(kinds(run(WRONG, TASK, env={"STEWART_AUTO_GATE": "0", "STEWART_ACCEPT_CHECK": "0"}), "accept_check"), [])
        self.assertEqual(kinds(run(WRONG, TASK, unattended=False), "accept_check"), [])
        self.assertEqual(kinds(run(WRONG, "Make a file named codes.txt.", env={"STEWART_AUTO_GATE": "0"}), "accept_check"), [])

    def test_with_auto_gate_one_return_per_answer(self):   # 판 172 확인 문과 같은 답에 되돌림 둘을 걸지 않는다
        r = run(WRONG, TASK)
        steps = [e for e in r["events"] if e.get("kind") == "step" and (e.get("response") or {}).get("note")]
        self.assertTrue(all(isinstance(e["response"]["note"], str) for e in steps))
        self.assertLessEqual(len(kinds(r, "accept_check")), 2)


if __name__ == "__main__":
    unittest.main()
