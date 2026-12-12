"""판 179 P1: 줄이기가 찾은 줄을 가리지 않게 — 긴 줄은 가운데를 자르고 줄은 남기며, 생략 구간을 알린다(STEWART_OUTPUT_LINECUT)."""

import unittest

from stewart import longrun as LR
from tests.u179_harness import kinds, run, tc

LONG9 = "\n".join(f"f{i}.json:{'x' * 600}KEY{i}{'y' * 700}" for i in range(9))
HEX93 = "\n".join(f"{i:04x} " + "ab " * 42 for i in range(93))


class TLineCut(unittest.TestCase):
    def test_few_long_lines_all_kept(self):
        text, m = LR.reduced_text(LONG9, 8000, "ko", "/r/o.txt", linecut=True)
        self.assertEqual(m["mode"], "linecut")
        self.assertEqual(m["omitted"], [])
        self.assertEqual(m["cut_lines"], 9)
        for i in range(9):
            self.assertIn(f"f{i}.json:", text)
        body = text.split("\n[엔진]")[0].split("\n")
        self.assertEqual(len(body), 9)
        self.assertTrue(all(len(x) <= m["line_limit"] + 20 for x in body))
        self.assertIn("…[+", text)
        self.assertIn("줄은 모두 남김", text)
        self.assertIn("/r/o.txt", text)

    def test_many_lines_whole_lines_and_ranges(self):
        text, m = LR.reduced_text(HEX93, 8000, "en", "/r/o.txt", linecut=True)
        self.assertEqual(m["mode"], "lines")
        kept = {int(ln[:4], 16) + 1 for ln in text.splitlines() if len(ln) > 4 and ln[4] == " " and ln[:4].isalnum()}
        omitted = {n for a, b in m["omitted"] for n in range(a, b + 1)}
        self.assertEqual(kept | omitted, set(range(1, 94)))
        self.assertFalse(kept & omitted)
        a, b = m["omitted"][0]
        self.assertIn(f"sed -n '{a},{b}p' /r/o.txt", text)
        self.assertIn(f"[… lines {a}–{b} omitted …]", text)
        self.assertIn("93 lines", text)
        self.assertLessEqual(len(text), 8000 + 400)

    def test_error_line_in_middle_kept(self):
        t = HEX93.replace("0030 ab", "0030 error ab")
        text, m = LR.reduced_text(t, 8000, "en", None, linecut=True)
        self.assertIn("0030 error", text)
        self.assertEqual(m["error_lines"], 1)

    def test_under_cap_none(self):
        self.assertIsNone(LR.reduced_text("short\n", 8000, "en", None, linecut=True))

    def test_off_is_old_reduce(self):
        self.assertEqual(LR.reduced_text(LONG9, 8000, "ko", "/r/o.txt", linecut=False),
                         LR.reduced_text(LONG9, 8000, "ko", "/r/o.txt"))
        old = LR.reduced_text(HEX93, 8000, "en", "/r/o.txt")
        self.assertIn("shortened to the head, the tail", old[0])

    def _run(self, env, unattended=True):
        cmd = "python3 -c \"print('\\n'.join('f%d.json:' % i + 'x' * 1300 for i in range(9)))\""
        s = [{"role": "assistant", "content": None, "tool_calls": [tc(1, "run_shell", {"command": cmd})]},
             {"role": "assistant", "content": "Done."}]
        return run(s, "Look at the files and report.", env={"STEWART_AUTO_GATE": "0", "STEWART_TOOL_OUTPUT_MAX": "8000", **env},
                   unattended=unattended)

    def test_chat_unattended_default_on(self):
        ev = kinds(self._run({}), "output_reduced")
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["mode"], "linecut")

    def test_chat_knob_off_and_attended_old(self):
        ev = kinds(self._run({"STEWART_OUTPUT_LINECUT": "0"}), "output_reduced")
        self.assertNotIn("mode", ev[0])
        ev = kinds(self._run({}, unattended=False), "output_reduced")
        self.assertTrue(all("mode" not in e for e in ev))


if __name__ == "__main__":
    unittest.main()
