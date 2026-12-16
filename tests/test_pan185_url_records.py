"""판 185: 기록 · 사건에 남는 주소에서 사용자 정보(user:password@)를 가린다 — 명세에서 거꾸로 쓴 시험.

명세: 실행 기록(meta · 요약 머리줄)과 도구 기록(fetch_log)에 적는 주소는 사용자 정보를 *** 로 가린 꼴이다. 호스트 · 경로는 남긴다.
대상(판 185 grep): tools.web_fetch 의 fetch_log 항목 url, Backend.public() 의 base_url(run meta · record.md 머리줄 · oneshot · probe),
engine 실행 meta 의 web_search.url_host(검색 주소). 사용자 정보가 없는 주소는 그대로.
"""
import tempfile
import unittest
from pathlib import Path

from stewart import engine, tools
from stewart.config import Backend

SECRET = "hunter2"


class TFetchLog(unittest.TestCase):
    def test_fetch_log_url_redacted(self):
        with tempfile.TemporaryDirectory() as d:
            env = tools.ToolEnv(workdir=Path(d), web={"url": "", "fetch": True, "timeout_s": 1})
            ok, msg = tools.web_fetch(env, f"https://bob:{SECRET}@example.invalid/p")
            self.assertFalse(ok)
            self.assertEqual(len(env.fetch_log), 1)
            self.assertNotIn(SECRET, repr(env.fetch_log))
            self.assertIn("example.invalid/p", env.fetch_log[0]["url"])
            self.assertNotIn(SECRET, msg)


class TBackendPublic(unittest.TestCase):
    def test_base_url_redacted(self):
        b = Backend(name="x", base_url=f"http://bob:{SECRET}@192.0.2.5:8080/v1", model="m", precision="q4", max_context=4096)
        pub = b.public()
        self.assertNotIn(SECRET, repr(pub))
        self.assertIn("192.0.2.5:8080/v1", pub["base_url"])
        self.assertEqual(b.base_url, f"http://bob:{SECRET}@192.0.2.5:8080/v1")   # 요청에 쓰는 값은 그대로

    def test_plain_url_unchanged(self):
        b = Backend(name="x", base_url="http://127.0.0.1:8080/v1", model="m", precision="q4", max_context=4096)
        self.assertEqual(b.public()["base_url"], "http://127.0.0.1:8080/v1")


class TWebMeta(unittest.TestCase):
    def test_url_host_redacted(self):
        m = engine._web_meta({"url": f"https://bob:{SECRET}@searx.lan:8888/search", "fetch": True})
        self.assertNotIn(SECRET, repr(m))
        self.assertNotIn("url", m)
        self.assertEqual(m["url_host"], "***@searx.lan:8888")
        self.assertEqual(engine._web_meta({"url": "http://searx.lan/search", "fetch": False})["url_host"], "searx.lan")


if __name__ == "__main__":
    unittest.main()
