"""판 169 가3: 슬롯 고정(클라이언트 쪽) — backends 표 slot_pin = true(기본 끔)면 메인은 id_slot 0, 작업자·검증자는 1, cache_prompt 켬.

판정: 가짜 서버가 받은 요청 몸에 자리 번호가 맞게 실린다(메인 → 작업자 → 메인 = 0 → 1 → 0). 끄면 두 칸이 없다.
"""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from stewart import backend as B, chat as C
from stewart.config import Backend, Profile, load_backends
from stewart.record import Recorder
from tests.test_cloud import FakeUI


def server(script):
    """POST /v1/chat/completions 의 몸을 모두 적고 script(몸) 의 메시지로 답하는 가짜 서버. 다른 길은 404."""
    bodies = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            bodies.append(body)
            msg = script(body)
            out = json.dumps({"choices": [{"message": msg, "finish_reason": "stop"}],
                              "usage": {"prompt_tokens": 10, "completion_tokens": 2}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def do_GET(self):
            self.send_response(404)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1", bodies


def script(body):
    ms = body["messages"]
    if str(ms[0]["content"]).startswith("너는 부모 에이전트가 맡긴"):   # 작업자
        return {"role": "assistant", "content": "작업자 보고: 다 봤다"}
    if not any(m.get("role") == "tool" for m in ms):
        return {"role": "assistant", "content": None, "tool_calls": [{"id": "d1", "type": "function",
                "function": {"name": "delegate", "arguments": json.dumps({"task": "a.txt 를 읽고 한 줄로 알려라"})}}]}
    return {"role": "assistant", "content": "끝"}


class TSlotPin(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0"})
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop("STEWART_SLOT_PIN", None)

    def flow(self, pin: bool):
        srv, url, bodies = server(script)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        tmp = Path(tempfile.mkdtemp())
        (tmp / "a.txt").write_text("x")
        p = Profile(name="chat", path=tmp / "p.toml", system="s", tools=["read_file", "delegate"], workdir=tmp, max_steps=6, raw={})
        b = Backend("f", url, "m", "q", 100000, slot_pin=pin, retries=0)
        s = C.ChatSession(p, b, Recorder(tmp / "runs", "c"), FakeUI(), stream=False, mode="auto")
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        s.turn("a.txt 를 맡겨서 봐")
        return bodies

    def test_main_worker_main(self):
        bodies = self.flow(True)
        roles = ["worker" if str(x["messages"][0]["content"]).startswith("너는 부모 에이전트가 맡긴") else "main" for x in bodies]
        self.assertEqual(roles, ["main", "worker", "main"])                       # 실제로 작업자가 돌았다
        self.assertEqual([x.get("id_slot") for x in bodies], [0, 1, 0])
        self.assertTrue(all(x.get("cache_prompt") is True for x in bodies))

    def test_off_by_default(self):
        bodies = self.flow(False)
        self.assertEqual(len(bodies), 3)
        self.assertTrue(all("id_slot" not in x and "cache_prompt" not in x for x in bodies))

    def test_env_wins(self):
        b = Backend("f", "http://x/v1", "m", "q", 1000)
        with mock.patch.dict(os.environ, {"STEWART_SLOT_PIN": "1"}):
            self.assertEqual(B.slot_fields(b), {"id_slot": 0, "cache_prompt": True})
            with B.as_worker():
                self.assertEqual(B.slot_fields(b)["id_slot"], 1)
            self.assertEqual(B.slot_fields(b)["id_slot"], 0)                     # 문맥을 나가면 다시 메인
        b2 = Backend("f", "http://x/v1", "m", "q", 1000, slot_pin=True)
        with mock.patch.dict(os.environ, {"STEWART_SLOT_PIN": "0"}):
            self.assertEqual(B.slot_fields(b2), {})
        self.assertEqual(B.slot_fields(Backend("a", "http://x", "m", "q", 1000, slot_pin=True, kind="anthropic")), {})   # OpenAI 꼴 서버만

    def test_thread_and_process_role(self):
        b = Backend("f", "http://x/v1", "m", "q", 1000, slot_pin=True)
        seen = []
        t = threading.Thread(target=lambda: seen.append(B.slot_fields(b)["id_slot"]))
        t.start(); t.join()
        self.assertEqual(seen, [0])                                               # 새 실의 기본은 메인
        B.set_process_role("worker")
        try:
            self.assertEqual(B.slot_fields(b)["id_slot"], 1)                     # 허브 작업자 프로세스
        finally:
            B.set_process_role("main")

    def test_config_key(self):
        d = Path(tempfile.mkdtemp())
        (d / "backends.toml").write_text('[backends.a]\nbase_url = "http://x/v1"\nmodel = "m"\nslot_pin = true\n\n'
                                         '[backends.b]\nbase_url = "http://x/v1"\nmodel = "m"\n', encoding="utf-8")
        bs, _ = load_backends(d / "backends.toml")
        self.assertTrue(bs["a"].slot_pin)
        self.assertFalse(bs["b"].slot_pin)


if __name__ == "__main__":
    unittest.main()
