"""판 179 P4: 읽기만 ACT_AFTER(6) 걸음 이어지면 차례당 한 번 "찾은 것으로 지금 고치고 확인하라"(actnudge.py, STEWART_ACT_NUDGE).
문턱 6 은 dev16(Q4 16실행)에서 고른 값이다 — 확증은 따로 묶음에서."""

import unittest

from stewart import actnudge as AN
from tests.u179_harness import kinds, run, tc


def sh(i, cmd):
    return {"name": "run_shell", "raw_arguments": f'{{"command": "{cmd}"}}', "id": f"c{i}"}


class TKind(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(AN.kind([sh(1, "grep -rn KEY .")]), "read")
        self.assertEqual(AN.kind([{"name": "read_file"}, sh(2, "cat a | head")]), "read")
        self.assertEqual(AN.kind([sh(3, "grep KEY a > out.txt")]), "write")
        self.assertEqual(AN.kind([sh(4, "sed -i s/a/b/ f")]), "write")
        self.assertEqual(AN.kind([sh(5, "ls 2>&1")]), "read")
        self.assertEqual(AN.kind([sh(6, "git commit -am x")]), "write")
        self.assertEqual(AN.kind([{"name": "edit_file"}]), "write")
        self.assertEqual(AN.kind([{"name": "todo_write"}]), "neutral")
        self.assertEqual(AN.kind([]), "neutral")


class TStreak(unittest.TestCase):
    def test_fires_once_at_six(self):
        r = AN.ReadStreak(True, "en")
        got = [r.step([sh(i, "grep x .")], None) for i in range(1, 9)]
        self.assertEqual([g is not None for g in got], [False] * 5 + [True, False, False])
        self.assertIn("6 steps", got[5])
        self.assertEqual(r.summary(), 1)

    def test_write_resets(self):
        r = AN.ReadStreak(True)
        for i in range(5):
            r.step([sh(i, "grep x .")], None)
        r.step([{"name": "edit_file"}], None)
        self.assertIsNone(r.step([sh(9, "grep x .")], None))
        self.assertEqual(r.n, 1)

    def test_todo_neutral(self):
        r = AN.ReadStreak(True)
        for i in range(5):
            r.step([sh(i, "grep x .")], None)
        self.assertIsNone(r.step([{"name": "todo_write"}], None))
        self.assertIsNotNone(r.step([sh(7, "grep x .")], None))

    def test_defers_after_todo_nudge(self):
        r = AN.ReadStreak(True)
        for i in range(5):
            r.step([sh(i, "grep x .")], None)
        self.assertIsNone(r.step([sh(6, "grep x .")], 0))
        self.assertIsNone(r.step([sh(7, "grep x .")], 2))
        self.assertIsNotNone(r.step([sh(8, "grep x .")], 3))

    def test_new_turn_and_off(self):
        r = AN.ReadStreak(True)
        for i in range(6):
            r.step([sh(i, "grep x .")], None)
        r.new_turn()
        self.assertEqual((r.n, r.fired), (0, False))
        off = AN.ReadStreak(False)
        self.assertIsNone(next((x for x in (off.step([sh(i, "ls")], None) for i in range(9)) if x), None))
        self.assertFalse(AN.on(False, {}))
        self.assertTrue(AN.on(True, {}))
        self.assertFalse(AN.on(True, {AN.ENV: "0"}))


READS = [{"role": "assistant", "content": None, "tool_calls": [tc(i, "run_shell", {"command": f"grep -rn KEY{i} . || true"})]}
         for i in range(1, 9)]
END = [{"role": "assistant", "content": "Done."}] * 3


class TChat(unittest.TestCase):
    def test_chat_nudges_once(self):
        r = run(READS + END, "Find the keys and remove them.", env={"STEWART_AUTO_GATE": "0"})
        ev = kinds(r, "act_nudge")
        self.assertEqual([(e["step"], e["streak"]) for e in ev], [(6, 6)])
        notes = [m for m in r["messages"] if m.get("role") == "user" and "only read and changed nothing" in str(m.get("content"))]
        self.assertEqual(len(notes), 1)
        self.assertEqual(r["summary"].get("act_nudges"), 1)

    def test_chat_write_in_between(self):
        s = READS[:4] + [{"role": "assistant", "content": None, "tool_calls": [tc(20, "write_file", {"path": "a.txt", "content": "x"})]}] \
            + READS[4:] + END
        self.assertEqual(kinds(run(s, "Find the keys.", env={"STEWART_AUTO_GATE": "0"}), "act_nudge"), [])

    def test_chat_off_and_attended(self):
        self.assertEqual(kinds(run(READS + END, "Find.", env={"STEWART_AUTO_GATE": "0", "STEWART_ACT_NUDGE": "0"}), "act_nudge"), [])
        self.assertEqual(kinds(run(READS + END, "Find.", unattended=False), "act_nudge"), [])


if __name__ == "__main__":
    unittest.main()
