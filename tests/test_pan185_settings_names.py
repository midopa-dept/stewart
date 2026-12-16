"""판 185: settings 이름 꼴(TOOL_NAME · NAME)을 명세에서 거꾸로 쓴 시험(외부 검토 지적, 원래 코드에서 재현).

명세: 도구 이름은 소문자로 시작하고 소문자 · 숫자 · _ 만, 1–41자. 백엔드 · 등급 이름은 영숫자 · _ · - 만, 1–40자.
**이름 전체**가 꼴에 맞아야 한다 — 끝 줄바꿈 하나도 이름의 글자다(정규식 `$` 는 끝 줄바꿈 앞에서도 맞아 이를 지나보냈다).
"""
import unittest

from stewart import settings
from stewart.settings import NAME, TOOL_NAME, _clean


def ok(rx, s) -> bool:
    return bool(rx.match(s))


class TNames(unittest.TestCase):
    def test_tool_name(self):
        for s in ["read_file", "a", "x" + "1" * 40]:
            self.assertTrue(ok(TOOL_NAME, s), s)
        for s in ["read_file\n", "Read", "1a", "", "a b", "a-b", "x" + "1" * 41, "run_shell\n\n", "\nrun_shell"]:
            self.assertFalse(ok(TOOL_NAME, s), repr(s))

    def test_backend_tier_name(self):
        for s in ["local", "gpu-b", "A_1"]:
            self.assertTrue(ok(NAME, s), s)
        for s in ["local\n", "a/b", "", "x" * 41]:
            self.assertFalse(ok(NAME, s), repr(s))

    def test_clean_rejects_newline_tool_names(self):   # tools_deny 에 "run_shell\n" 이 들어가면 거부가 조용히 빠진다
        with self.assertRaises(ValueError):
            _clean({"tools_deny": ["run_shell\n"]}, settings.TIER_KEYS, "등급")
        self.assertEqual(_clean({"tools_deny": ["run_shell"]}, settings.TIER_KEYS, "등급"), {"tools_deny": ["run_shell"]})


if __name__ == "__main__":
    unittest.main()
