"""판 185: cutoff._json_prefix 를 명세(JSON 문자열 규칙)에서 거꾸로 쓴 시험 — 원래 코드에 맞춰 쓰지 않았다.

명세: 인자 s 는 JSON 글 리터럴에서 여는 따옴표 뒤의 본문이고 중간에서 잘렸을 수 있다.
- 역빗금은 다음 한 글자를 escape 한다. escape 안 된 첫 `"` 에서 글이 끝난다(그 앞까지만).
- 끝에 걸린 끊긴 escape 만 버린다: escape 안 된(= 앞의 역빗금이 짝수 개인) 역빗금 하나로 시작하는 `\\u` + 16진 0–3 자리,
  또는 홀로 남은 역빗금 하나. escape 된 역빗금 쌍(`\\\\`) 뒤에 오는 글자 `u12` 는 escape 가 아니라 그냥 글이므로 남긴다.
- 그 결과를 JSON 글로 풀어 돌려준다. 풀 수 없으면 None.
외부 검토가 짚은 경계: 고치기 전 정규식은
`\\\\u12`(역빗금 쌍 + 글자 u12)의 두 번째 역빗금을 escape 시작으로 읽어 글을 지웠다.
"""

import json
import unittest

from stewart.cutoff import _json_prefix

BS = "\\"


def body(text: str) -> str:
    """파이썬 글 → JSON 글 본문(따옴표 없이). 기대값을 명세 쪽(json.dumps)에서 만든다."""
    return json.dumps(text)[1:-1]


class TComplete(unittest.TestCase):
    def test_plain_and_quote_end(self):
        self.assertEqual(_json_prefix("abc"), "abc")
        self.assertEqual(_json_prefix('abc"tail'), "abc")
        self.assertEqual(_json_prefix(body('a"b') + '"rest'), 'a"b')

    def test_roundtrip_of_complete_bodies(self):   # 잘리지 않은 본문은 json.dumps 의 거꾸로와 같다
        for text in ["C:\\users\\u12", "a\\u", "x\\\\y", "tab\tnl\n", "é ü 한글", "\\u00e9", "end\\"]:
            with self.subTest(text=text):
                self.assertEqual(_json_prefix(body(text)), text)

    def test_unicode_escape(self):
        self.assertEqual(_json_prefix(BS + "u00e9"), "é")


class TCut(unittest.TestCase):
    def test_cut_unicode_escape_dropped(self):
        for tail in ("u", "u0", "u00", "u00e"):
            with self.subTest(tail=tail):
                self.assertEqual(_json_prefix("x" + BS + tail), "x")

    def test_escaped_backslash_then_letters_kept(self):   # 역빗금 쌍 = 글자 역빗금 하나, 뒤 u12 는 글
        self.assertEqual(_json_prefix("a" + BS * 2 + "u12"), "a" + BS + "u12")
        self.assertEqual(_json_prefix("a" + BS * 2 + "u"), "a" + BS + "u")

    def test_pair_then_cut_escape(self):   # 쌍 하나 남기고 끊긴 \u 만 버린다
        self.assertEqual(_json_prefix("a" + BS * 3 + "u12"), "a" + BS)
        self.assertEqual(_json_prefix("a" + BS * 5 + "u1"), "a" + BS * 2)

    def test_lone_trailing_backslash(self):
        self.assertEqual(_json_prefix("tail" + BS), "tail")
        self.assertEqual(_json_prefix("tail" + BS * 3), "tail" + BS)
        self.assertEqual(_json_prefix("tail" + BS * 2), "tail" + BS)

    def test_invalid(self):
        self.assertIsNone(_json_prefix("a" + BS + "qb"))
        self.assertIsNone(_json_prefix("a\nb"))   # 날 줄바꿈은 JSON 글에 못 온다

    def test_empty(self):
        self.assertEqual(_json_prefix(""), "")


if __name__ == "__main__":
    unittest.main()
