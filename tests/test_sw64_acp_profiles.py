"""SW-64: `stewart acp --models <toml>` — 여러 읽기 전용 줄(presto-ro 1024 · moderato-ro 2048, 온도 0.2)과 session/set_model 전환.

- 가짜 백엔드(127.0.0.1 HTTP)가 받은 요청 몸통을 잡아 본다: 줄마다 reasoning_budget_tokens · temperature, set_model 뒤 다음 요청부터 새 값,
  대화 이력 유지, 새 세션은 default 로(세션끼리 섞이지 않음), 다른 프로필 줄은 이력을 넘겨 다시 만든다.
- 목록 찾기(initialize · session/new 만)는 기록 폴더 0 · stderr 0 · 서버 요청 0. --version 그대로, 클라이언트가 붙이는 인자는 버린다.
- 없는 modelId → E_PARAMS. --models 가 없으면 SW-58 한 줄 그대로(test_sw58_acp_models).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from stewart import acp as A, bounds as BND
from tests.test_sw55_acp import CLEAR, Out, reply

PROFILE = '''name = "{name}"
description = "시험용 읽기 전용"
tools = ["read_file", "list_dir", "search", "glob"]
max_steps = 6
max_consecutive_errors = 4
language = "ko"
read_outside = "deny"
memory = false
memory_files = []
skills = false
system = "{system}"
'''

BACKEND = '''[backends.{name}]
description = "가짜"
base_url = "{url}"
model = "m"
precision = "q"
max_context = 100000
enabled = true
timeout_s = 30

[backends.{name}.params]
temperature = 0.2
chat_template_kwargs = {{ enable_thinking = true }}
max_tokens = 8192
reasoning_budget_tokens = {budget}
'''

MODELS = '''default = "presto-ro"

[[models]]
id = "presto-ro"
name = "presto-ro · 예산 1024"
profile = "ro.toml"
backend = "local-fast"

[[models]]
id = "moderato-ro"
name = "moderato-ro · 예산 2048"
profile = "ro.toml"
backend = "local-deep"

[[models]]
id = "other-ro"
name = "other-ro · 다른 지시문"
profile = "ro2.toml"
backend = "local-deep"
'''

LISTED = [{"modelId": "presto-ro", "name": "presto-ro · 예산 1024"}, {"modelId": "moderato-ro", "name": "moderato-ro · 예산 2048"},
          {"modelId": "other-ro", "name": "other-ro · 다른 지시문"}]


class Fake:
    """OpenAI 꼴 가짜 서버: 받은 /chat/completions 몸통을 쌓고, 차례마다 '답N' 하나로 답한다(stream 이면 SSE)."""

    def __init__(self):
        self.bodies: list[dict] = []
        self.paths: list[str] = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                fake.paths.append(self.path)
                self._send(404, b"{}", "application/json")

            def do_POST(self):
                fake.paths.append(self.path)
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.bodies.append(body)
                text = f"답{len(fake.bodies)}"
                if body.get("stream"):
                    chunks = [{"choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]},
                              {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                               "usage": {"prompt_tokens": 10, "completion_tokens": 2}}]
                    out = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks) + "data: [DONE]\n\n"
                    self._send(200, out.encode(), "text/event-stream")
                else:
                    out = {"choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 10, "completion_tokens": 2}}
                    self._send(200, json.dumps(out, ensure_ascii=False).encode(), "application/json")

            def _send(self, code, b, ctype):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"


def write_kit(d: Path, url: str) -> dict:
    """시험대 꼴 설정 셋(backends · 프로필 둘 · models)을 d 에 쓰고 env 를 돌려준다."""
    (d / "cfg").mkdir(parents=True, exist_ok=True)
    (d / "backends.toml").write_text('default = "local-fast"\n\n' + BACKEND.format(name="local-fast", url=url, budget=1024) + "\n"
                                     + BACKEND.format(name="local-deep", url=url, budget=2048), encoding="utf-8")
    (d / "ro.toml").write_text(PROFILE.format(name="ro", system="읽기 전용 일꾼이다."), encoding="utf-8")
    (d / "ro2.toml").write_text(PROFILE.format(name="ro2", system="다른 지시문이다."), encoding="utf-8")
    (d / "models.toml").write_text(MODELS, encoding="utf-8")
    base = {k: v for k, v in os.environ.items() if k not in CLEAR and not k.startswith(("STEWART_", "XDG_"))}
    return {**base, "STEWART_BACKENDS": str(d / "backends.toml"), "STEWART_RUNS_DIR": str(d / "runs"),
            "STEWART_SERVED_CONTEXT": "0", "STEWART_THINK_TEMPERATURE": "0.2", "STEWART_THINKING_BUDGET_KEY": "strata",
            "STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0", "STEWART_MEMORY": "0", "STEWART_HUB_CONFIG": "",
            "STEWART_USER_DIR": str(d / "cfg" / "stewart"), "STEWART_PROFILES_DIR": str(d / "cfg" / "stewart" / "profiles"),
            "STEWART_SKILLS_DIR": str(d / "cfg" / "stewart" / "skills"), "STEWART_MEMORY_DIR": str(d / "state" / "memory"),
            "XDG_CONFIG_HOME": str(d / "cfg"), "XDG_STATE_HOME": str(d / "state"), "XDG_CACHE_HOME": str(d / "cache"),
            "XDG_DATA_HOME": str(d / "share")}


def user_texts(body: dict) -> list[str]:
    return [m.get("content") for m in body["messages"] if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)]


class TProfiles(unittest.TestCase):
    stream = True   # 띄우개와 같은 흘려보내기 길

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.wd = self.tmp / "work"
        self.wd.mkdir()
        (self.wd / "a.txt").write_text("a\n")
        self.fake = Fake()
        self.addCleanup(self.fake.srv.server_close)
        self.addCleanup(self.fake.srv.shutdown)
        p = mock.patch.object(BND, "temp_dirs", lambda: [])
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, write_kit(self.tmp, self.fake.url), clear=True)
        e.start()
        self.addCleanup(e.stop)
        models, default = A.load_models(str(self.tmp / "models.toml"))
        self.out = Out()
        self.srv = A.AcpServer(self.out, runs_dir=str(self.tmp / "runs"), stream=self.stream, models=models, default_model=default)
        self.addCleanup(self.srv.shutdown)
        self.n = 0

    def call(self, method, params=None):
        self.n += 1
        self.srv.feed(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}, ensure_ascii=False))
        return self.out.wait(reply(self.n))

    def new(self) -> dict:
        return self.call("session/new", {"cwd": str(self.wd), "mcpServers": []})["result"]

    def ask(self, sid, text) -> list[dict]:
        """한 차례 돌리고 그 차례에 서버가 받은 몸통들을 돌려준다."""
        k = len(self.fake.bodies)
        res = self.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text}]})
        self.assertEqual(res.get("result", {}).get("stopReason"), "end_turn", res)
        got = self.fake.bodies[k:]
        self.assertTrue(got, "서버가 요청을 받지 못했다")
        return got

    def assert_knobs(self, bodies, budget):
        for b in bodies:
            self.assertEqual(b.get("reasoning_budget_tokens"), budget, {k: v for k, v in b.items() if k != "messages"})
            self.assertEqual(b.get("temperature"), 0.2)

    def test_listing(self):
        init = self.call("initialize", {"protocolVersion": 1})["result"]
        self.assertEqual(init["_meta"]["modelState"], {"currentModelId": "presto-ro", "availableModels": LISTED})
        self.assertEqual(self.new()["models"], {"currentModelId": "presto-ro", "availableModels": LISTED})

    def test_1_2_presto_then_set_model_moderato_keeps_history(self):
        sid = self.new()["sessionId"]
        self.assert_knobs(self.ask(sid, "첫 질문"), 1024)                               # 1. presto-ro → 1024 · 0.2
        res = self.call("session/set_model", {"sessionId": sid, "modelId": "moderato-ro"})["result"]
        self.assertEqual(res["_meta"]["modelState"]["currentModelId"], "moderato-ro")  # 바뀐 값
        got = self.ask(sid, "둘째 질문")
        self.assert_knobs(got, 2048)                                                    # 2. 다음 요청부터 2048 · 0.2
        texts = user_texts(got[0])
        self.assertIn("첫 질문", texts)                                                  # 앞 대화 이력이 몸통에 남음
        self.assertTrue(any(t.startswith("답") for t in texts if t != "첫 질문" and t != "둘째 질문"))
        self.assertEqual(texts[-1], "둘째 질문")
        runs = [p for p in (self.tmp / "runs").iterdir() if "acp-" in p.name]
        self.assertEqual(len(runs), 1)                                                  # 같은 프로필 = 백엔드만 교체, 기록은 한 폴더
        ev = [json.loads(x) for x in (runs[0] / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        sw = [e for e in ev if e.get("kind") == "backend_switch"]
        self.assertEqual([(e["from_backend"], e["to_backend"], e["model_id"]) for e in sw], [("local-fast", "local-deep", "moderato-ro")])
        self.call("session/set_model", {"sessionId": sid, "modelId": "presto-ro"})     # 되돌리면 다시 1024
        self.assert_knobs(self.ask(sid, "셋째 질문"), 1024)

    def test_3_new_session_starts_at_default(self):
        s1 = self.new()["sessionId"]
        self.call("session/set_model", {"sessionId": s1, "modelId": "moderato-ro"})
        n2 = self.new()
        self.assertEqual(n2["models"]["currentModelId"], "presto-ro")
        self.assert_knobs(self.ask(n2["sessionId"], "새 세션"), 1024)                      # 3. 새 세션은 default
        got = self.ask(s1, "옛 세션")
        self.assert_knobs(got, 2048)
        self.assertNotIn("새 세션", user_texts(got[0]))                                  # 세션끼리 섞이지 않음

    def test_set_model_before_first_prompt(self):
        sid = self.new()["sessionId"]
        self.call("session/set_model", {"sessionId": sid, "modelId": "moderato-ro"})
        self.assertIsNone(self.srv.sessions[sid].sess)                                  # 아직 만들지 않았다
        self.assert_knobs(self.ask(sid, "처음"), 2048)
        self.assertEqual(self.srv.sessions[sid].sess.backend.name, "local-deep")

    def test_other_profile_rebuilds_with_history(self):
        sid = self.new()["sessionId"]
        self.ask(sid, "첫 질문")
        self.call("session/set_model", {"sessionId": sid, "modelId": "other-ro"})
        got = self.ask(sid, "둘째 질문")
        self.assert_knobs(got, 2048)
        self.assertIn("다른 지시문이다.", got[0]["messages"][0]["content"])               # 새 프로필의 지시문
        self.assertIn("첫 질문", user_texts(got[0]))                                     # 이력은 넘어간다
        runs = sorted(p for p in (self.tmp / "runs").iterdir() if "acp-" in p.name)
        self.assertEqual(len(runs), 2)

    def test_6_unknown_model_id(self):
        sid = self.new()["sessionId"]
        self.assertEqual(self.call("session/set_model", {"sessionId": sid, "modelId": "nope"})["error"]["code"], A.E_PARAMS)
        self.assertEqual(self.call("session/set_model", {"sessionId": "stw-none", "modelId": "presto-ro"})["error"]["code"], A.E_PARAMS)
        self.assertEqual(self.srv.sessions[sid].model_id, "presto-ro")


class TProfilesNoStream(TProfiles):
    stream = False


class TLoadModels(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def load(self, text):
        (self.tmp / "m.toml").write_text(text, encoding="utf-8")
        return A.load_models(str(self.tmp / "m.toml"))

    def test_relative_profile_and_default(self):
        rows, default = self.load('[[models]]\nid = "a"\nprofile = "p/x.toml"\nbackend = "b"\n[[models]]\nid = "c"\nname = "C"\nprofile = "chat"\n')
        self.assertEqual(default, "a")                                                  # default 가 없으면 첫 줄
        self.assertEqual(rows[0], {"modelId": "a", "name": "a", "profile": str(self.tmp / "p" / "x.toml"), "backend": "b"})
        self.assertEqual(rows[1]["profile"], "chat")                                    # 이름은 그대로(프로필 폴더에서 찾음)

    def test_bad(self):
        for text in ('default = "a"\n', '[[models]]\nname = "x"\n', '[[models]]\nid = "a"\n[[models]]\nid = "a"\n',
                     'default = "z"\n[[models]]\nid = "a"\n', '[[models]]\nid = "a"\nbackend = 3\n'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.load(text)


class TCli(unittest.TestCase):
    """띄우개 꼴 — 별 프로세스로: 목록 찾기 stderr 0 · runs 0 · 서버 요청 0, --version, 클라이언트 인자 무시, 틀린 목록은 rc 2."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.fake = Fake()
        self.addCleanup(self.fake.srv.server_close)
        self.addCleanup(self.fake.srv.shutdown)
        self.env = write_kit(self.tmp, self.fake.url)
        self.env.pop("STEWART_SERVED_CONTEXT")   # 띄우개에는 없다 — 목록 찾기가 서버에 묻지 않음을 본다

    def run_acp(self, extra, lines=None):
        lines = lines if lines is not None else [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
            {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": str(self.tmp), "mcpServers": []}}]
        return subprocess.run([sys.executable, "-m", "stewart", "acp", *extra], input="".join(json.dumps(x) + "\n" for x in lines),
                              capture_output=True, text=True, timeout=60, env=self.env)

    def test_4_5_listing_quiet_and_client_args_ignored(self):
        out = self.run_acp(["--models", str(self.tmp / "models.toml"), "--acp", "--session-dir", "/tmp/x-client-private",
                            "--skill", "/tmp/x-skills", "--append-system-prompt=클라이언트 지시문", "--model", "ignored"])
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        self.assertEqual(out.stderr, "")                                                # stderr 0
        by = {m.get("id"): m for m in (json.loads(x) for x in out.stdout.splitlines() if x.strip())}
        self.assertEqual(by[1]["result"]["_meta"]["modelState"], {"currentModelId": "presto-ro", "availableModels": LISTED})
        self.assertEqual(by[2]["result"]["models"], {"currentModelId": "presto-ro", "availableModels": LISTED})
        self.assertFalse((self.tmp / "runs").exists() and any((self.tmp / "runs").iterdir()))   # runs 증가 0
        self.assertEqual(self.fake.paths, [])                                           # 목록 찾기는 서버에 닿지 않는다

    def test_5_version(self):
        out = self.run_acp(["--models", str(self.tmp / "models.toml"), "--version", "--acp"], lines=[])
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, A.VERSION_LINE + "\n", ""))

    def test_bad_models_rc2(self):
        (self.tmp / "bad.toml").write_text('[[models]]\nid = "a"\nbackend = "no-such"\n', encoding="utf-8")
        out = self.run_acp(["--models", str(self.tmp / "bad.toml")], lines=[])
        self.assertEqual(out.returncode, 2)
        self.assertIn("no-such", out.stderr)
        self.assertEqual(out.stdout, "")


if __name__ == "__main__":
    unittest.main()
