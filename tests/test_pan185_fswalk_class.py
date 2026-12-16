"""판 185: fswalk._translate 의 문자 클래스를 glob 명세에서 거꾸로 쓴 시험 — 원래 코드에 맞춰 쓰지 않았다.

명세(gitignore · glob 경로 규칙, 앞서 좁혔던 문장을 되살림):
- `*` 는 `/` 를 뺀 글자 줄(빈 줄 포함), `?` 는 `/` 를 뺀 한 글자.
- `**/` 는 0단 이상의 폴더, `/` 앞이 아닌 `**` 는 `/` 를 포함한 무엇이든.
- `[...]` 는 집합의 한 글자(`a-z` 범위), `[!...]` · `[^...]` 는 집합에 없는 한 글자. **클래스는 어떤 꼴이든 `/` 를 맞추지 않는다**
  (경로 구분자는 와일드카드 · 클래스로 넘지 않는다). 뒤에 `]` 가 없는 `[` 는 글자 `[`.
- 역빗금은 다음 글자를 글자 그대로, 맨 끝 역빗금은 글자 역빗금. 그 밖의 글자(정규식 메타 글자 포함)는 글자 그대로.
명세 시험에서 고치기 전 코드의 `[!a]x` 가 `/x` 를 맞춰 떨어졌다.
"""

import re
import tempfile
import unittest
from pathlib import Path

from stewart import fswalk
from stewart.fswalk import _translate

BS = "\\"


def m(pat: str, path: str) -> bool:
    return re.fullmatch(_translate(pat), path) is not None


TABLE = [   # (패턴, 맞아야 하는 경로, 맞으면 안 되는 경로) — 명세 시험 표 + 좁혔던 칸 되살림
    ("*.py", ["a.py", ".py", "x.y.py"], ["a/b.py", "a.pyc", "apy"]),
    ("a?c", ["abc", "a.c"], ["ac", "abbc", "a/c"]),
    ("**/x", ["x", "a/x", "a/b/x"], ["ax", "a/xy"]),
    ("a/**/b", ["a/b", "a/x/b", "a/x/y/b"], ["ab", "a/xb", "b"]),
    ("a/**", ["a/b", "a/b/c", "a/"], ["a", "ab", "b/a/c"]),
    ("**", ["", "a", "a/b/c"], []),
    ("[abc].txt", ["a.txt", "c.txt"], ["d.txt", "ab.txt"]),
    ("[a-c]x", ["bx"], ["dx", "Ax"]),
    ("[!a]x", ["bx", "zx"], ["ax", "/x"]),          # 되살린 칸: 부정 클래스는 / 를 맞추지 않는다
    ("[^a]x", ["bx"], ["ax", "/x"]),
    ("[ab]", ["a"], ["/"]),
    ("[a/]x", ["ax"], ["/x"]),                       # 집합에 / 를 적어도 / 는 맞추지 않는다
    ("x[y", ["x[y"], ["xy", "xay"]),
    ("a" + BS + "*b", ["a*b"], ["axb", "ab"]),
    ("end" + BS, ["end" + BS], ["end"]),
    ("a.b+(c)$^|{d}", ["a.b+(c)$^|{d}"], ["axb+(c)$^|{d}", "abb(c)"]),
]


class TTranslate(unittest.TestCase):
    def test_table(self):
        for pat, yes, no in TABLE:
            for p in yes:
                with self.subTest(pat=pat, path=p, want=True):
                    self.assertTrue(m(pat, p))
            for p in no:
                with self.subTest(pat=pat, path=p, want=False):
                    self.assertFalse(m(pat, p))

    def test_negated_class_never_crosses_separator(self):
        self.assertTrue(m("x[!a]y", "xby"))
        self.assertFalse(m("x[!a]y", "x/y"))
        self.assertFalse(m("[!.]*", "/etc"))
        self.assertTrue(m("[!.]*", "etc"))


class TCallers(unittest.TestCase):
    """이 함수를 쓰는 쪽: glob 도구(glob_match · path_rx) · .gitignore 규칙(Rule) · 비밀 꼴(is_secret)."""

    def test_glob_tool(self):
        self.assertFalse(fswalk.glob_match("src/lib.py", "src[!_]lib.py"))
        self.assertTrue(fswalk.glob_match("srcXlib.py", "src[!_]lib.py"))
        self.assertTrue(fswalk.glob_match("a/b/srcXlib.py", "src[!_]lib.py"))
        self.assertIsNone(fswalk.path_rx("a[!x]b").match("a/b"))
        self.assertIsNotNone(fswalk.path_rx("a[!x]b").match("ayb"))

    def test_gitignore_rule(self):
        base = Path(tempfile.gettempdir())
        r = fswalk.Rule(base, "foo[!x]bar")
        self.assertFalse(r.match(base / "foo" / "bar", False))
        self.assertTrue(r.match(base / "fooybar", False))
        self.assertTrue(r.match(base / "d" / "fooybar", False))

    def test_secret_names_unchanged(self):   # 이름(마지막 조각)에만 맞추므로 / 가 없다 — 판정이 바뀌지 않는다
        for name, want in [(".env", True), (".env.local", True), ("a.pem", True), ("id_rsa", True), (".env.example", False),
                           ("main.py", False), ("my_credentials.json", True)]:
            with self.subTest(name=name):
                self.assertEqual(fswalk.is_secret(name, win=False), want)
        self.assertTrue(fswalk.is_secret("k1.key", ("k[!x].key",), (), win=False))
        self.assertFalse(fswalk.is_secret("kx.key", ("k[!x].key",), (), win=False))


if __name__ == "__main__":
    unittest.main()
