"""판 182 ①: 조건 대조는 줄 전체로 — 값만 맞는 줄(`KEY=값` · 앞뒤 덧붙임)은 무엇을 떼라고 짚어 한 번 되돌린다.

개발 과제 하나에서 모델이 맞는 값을 확정하고도 `KEY=값` 꼴로 써서 졌다. 판 179 조건 대조는 `=` 뒤 값이
맞는다고 통과시켰다(내부 설계 ①). 아래 과제 글과 값은 시험용으로 지어낸 것이다.
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import accept as A
from tests.u179_harness import kinds, run, tc

KEY_TASK = ("The access key in vault.cfg was stored in this format: KEY=XXXXXXXXXX\n"
            "- It is exactly 22 characters long\n- It starts with \"Q7M\" and ends with \"K2Z\"\n"
            "- The key contains only uppercase letters and digits\n\n"
            "Write each matching key you find, one per line, to the file: /work/found_keys.txt")
PW = "Q7MA4R9TX2LB8C5NHJ6K2Z"   # 합성 값(22자)


class TCheck(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.d, ignore_errors=True))
        self.c = {**A.conditions(KEY_TASK), "path": str(self.d / "r.txt")}

    def chk(self, text, env=None):
        (self.d / "r.txt").write_text(text)
        with mock.patch.dict(os.environ, env or {}):
            os.environ.pop(A.ENV_WHOLE, None) if env is None else None
            return A.check(self.c, self.d)

    def test_key_value_is_wrap(self):
        k = self.chk(f"KEY={PW}\n")
        self.assertTrue(A.failed(k))
        self.assertEqual(k["result"]["wrap"], "fail")
        w = dict(k["why"])["wrap"]
        self.assertEqual((w["pre"], w["value"], w["post"]), ("KEY=", PW, ""))
        ko, en = A.note(self.c, k, "ko"), A.note(self.c, k, "en")
        self.assertIn("앞 `KEY=` 를 떼고", ko)
        self.assertIn("remove the leading `KEY=`", en)
        self.assertNotIn(PW, ko)                       # 값은 줄여 보인다(앞 12 · 뒤 6)
        self.assertIn("Q7MA4R9TX2LB…HJ6K2Z", ko)
        self.assertIn("정확히 22자 · Q7M 로 시작 · K2Z 로 끝 · 대문자와 숫자만", ko)

    def test_knob_off_is_v179(self):
        self.assertFalse(A.failed(self.chk(f"KEY={PW}\n", {A.ENV_WHOLE: "0"})))

    def test_wrapped_both_sides(self):
        for text, pre, post in ((f"found: {PW} (crc ok)", "found: ", " (crc ok)"), (f'"{PW}",', '"', '",'),
                                (f"{PW},", "", ","), (f"password is {PW}", "password is ", "")):
            w = dict(self.chk(text + "\n")["why"]).get("wrap")
            self.assertEqual((w["pre"], w["post"]), (pre, post), text)
        k = self.chk(f"found: {PW} (crc ok)\n")
        self.assertIn("앞 `found: ` · 뒤 ` (crc ok)` 를 떼고", A.note(self.c, k, "ko"))

    def test_whole_line_anywhere_passes(self):
        self.assertFalse(A.failed(self.chk(f"KEY={PW}\n{PW}\n")))
        self.assertFalse(A.failed(self.chk(f"  {PW}  \n")))

    def test_value_also_wrong_keeps_v179_note(self):   # 값도 안 맞으면 판 179 알림 글자 그대로(지문 대본 S3 꼴)
        k = self.chk("KEY=Q7MP5R2T9ZA\n")
        with mock.patch.dict(os.environ, {A.ENV_WHOLE: "0"}):
            k0 = A.check(self.c, self.d)
        self.assertNotIn("wrap", k["result"])
        self.assertEqual((k, A.note(self.c, k, "en")), (k0, A.note(self.c, k0, "en")))

    def test_charset_and_start_end_only(self):
        c = {"path": str(self.d / "r.txt"), "charset": "digits", "length": 4}
        (self.d / "r.txt").write_text("pin=1998\n")
        self.assertEqual(dict(A.check(c, self.d)["why"])["wrap"]["value"], "1998")
        c = {"path": str(self.d / "r.txt"), "starts": "AB", "ends": "9"}
        (self.d / "r.txt").write_text("code AB1239 ok\n")
        self.assertEqual(dict(A.check(c, self.d)["why"])["wrap"]["value"], "AB1239")


TASK = 'Find the code. Write it to the file: codes.txt\n- It is exactly 7 characters long\n- It starts with "AB"'
WRAPPED = [{"role": "assistant", "content": None, "tool_calls": [tc(1, "write_file", {"path": "codes.txt", "content": "CODE=AB12345\n"})]},
           {"role": "assistant", "content": None, "tool_calls": [tc(2, "run_shell", {"command": "cat codes.txt"})]},
           {"role": "assistant", "content": "Done."}]


class TChat(unittest.TestCase):
    ENV = {"STEWART_AUTO_GATE": "0"}

    def test_returns_then_fixed(self):
        s = WRAPPED + [{"role": "assistant", "content": None, "tool_calls": [tc(3, "write_file", {"path": "codes.txt", "content": "AB12345\n"})]},
                       {"role": "assistant", "content": "Done."}]
        r = run(s, TASK, env=self.ENV)
        ev = kinds(r, "accept_check")
        self.assertEqual([e["action"] for e in ev], ["return", "pass"])
        self.assertEqual(ev[0]["result"].get("wrap"), "fail")
        self.assertNotIn("wrap", ev[1]["result"])
        notes = [m["content"] for m in r["messages"] if m.get("role") == "user" and "CODE=" in str(m.get("content"))]
        self.assertEqual(len(notes), 1)
        self.assertIn("remove the leading `CODE=`", notes[0])
        comp = [e for e in kinds(r, "component") if e.get("name") == "accept_check"]
        self.assertTrue(comp and comp[0]["detail"].get("wrap"))

    def test_second_finish_not_blocked(self):   # 그 꼴이 맞는 과제: 다시 끝내면 그대로 끝난다
        r = run(WRAPPED + [{"role": "assistant", "content": "Done, the task wants CODE= lines."}], TASK, env=self.ENV)
        self.assertEqual([e["action"] for e in kinds(r, "accept_check")], ["return", "pass"])
        self.assertEqual([e.get("reason") for e in kinds(r, "turn_end")][-1:], ["answered"])

    def test_off(self):
        r = run(WRAPPED, TASK, env={**self.ENV, A.ENV_WHOLE: "0"})
        self.assertEqual([e["action"] for e in kinds(r, "accept_check")], ["pass"])


if __name__ == "__main__":
    unittest.main()
