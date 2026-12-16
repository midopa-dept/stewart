"""판 185: 사람이 보는 화면의 주소에서도 사용자 정보(user:password@)를 가린다 — 명세에서 거꾸로 쓴 시험.

명세: 화면(캡처되어 남과 나눌 수 있다)에 보이는 주소는 사용자 정보를 *** 로 가린 꼴이다. 호스트 · 경로는 남긴다.
대상: cli `stewart backends` 출력, tierview 표(text)의 '서버' 칸과 줄 자료(rows — 허브 화면 JSON 도 이것), chat 도구 호출 한 줄 요약.
(한계, 사실: 모델이 쓴 tool_call 인자 자체는 대화 기록에 그대로 남는다 — 여기서 다루지 않는다.)
"""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import chat, cli, tierview
from stewart.config import Backend

SECRET = "hunter2"
URL = f"http://bob:{SECRET}@127.0.0.1:8080/v1"


class TChatSummary(unittest.TestCase):
    def test_web_fetch_summary(self):
        s = chat._arg_summary("web_fetch", {"url": f"https://bob:{SECRET}@example.org/p"})
        self.assertNotIn(SECRET, s)
        self.assertIn("example.org/p", s)
        self.assertEqual(chat._arg_summary("web_fetch", {"url": "https://example.org/p"}), "https://example.org/p")


class TTierView(unittest.TestCase):
    def test_rows_and_text(self):
        b = Backend(name="x", base_url=URL, model="m", precision="q4", max_context=4096)
        rs = tierview.rows({"x": b}, "x", {})
        self.assertNotIn(SECRET, repr(rs))
        self.assertNotIn(SECRET, tierview.text(rs))
        self.assertIn("127.0.0.1:8080", tierview.text(rs))


class TCliBackends(unittest.TestCase):
    def test_backends_listing(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "backends.toml"
            f.write_text(f'default = "x"\n\n[backends.x]\nbase_url = "{URL}"\nmodel = "m"\nprecision = "q4"\nmax_context = 4096\n',
                         encoding="utf-8")
            out = io.StringIO()
            with mock.patch.dict(os.environ, {"STEWART_BACKENDS": str(f)}), contextlib.redirect_stdout(out):
                rc = cli.main(["backends"])
            self.assertEqual(rc, 0)
            self.assertNotIn(SECRET, out.getvalue())
            self.assertIn("127.0.0.1:8080/v1", out.getvalue())


if __name__ == "__main__":
    unittest.main()
