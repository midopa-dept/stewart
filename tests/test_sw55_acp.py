"""SW-55: `stewart acp` — ACP(Agent Client Protocol) 에이전트(stdio JSON-RPC).

- initialize · session/new · session/prompt(흘려보내기 session/update) · session/cancel · session/request_permission · session/close.
- 모르는 요청은 -32601, 모르는 알림은 버린다. 한 세션에 차례는 하나씩(-32000).
- CLI: `stewart acp --version` 은 숫자 없는 한 줄, 클라이언트가 붙이는 고정 인자(--acp)는 버리고, stdout 에는 JSON-RPC 줄만.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from stewart import acp as A, bounds as BND, chat as C
from stewart.config import Backend, Profile
from tests.test_u170_unattended import r

CLEAR = ("STEWART_AUTO_GATE", "STEWART_UNATTENDED", "STEWART_THINK_BUDGET", "STEWART_PROGRESS", "STEWART_LIMIT_NOTE")


class Out:
    """Conn 이 쓰는 stdout 대역: 줄마다 JSON 으로 읽어 쌓고, 기다리는 쪽을 깨운다."""

    def __init__(self):
        self.msgs: list[dict] = []
        self.cv = threading.Condition()

    def write(self, s: str) -> None:
        with self.cv:
            for line in s.splitlines():
                if line.strip():
                    self.msgs.append(json.loads(line))
            self.cv.notify_all()

    def flush(self) -> None:
        pass

    def wait(self, pred, timeout: float = 10.0) -> dict:
        with self.cv:
            ok = self.cv.wait_for(lambda: any(pred(m) for m in self.msgs), timeout)
            if not ok:
                raise AssertionError(f"기다린 메시지가 오지 않았다. 받은 것: {self.msgs}")
            return next(m for m in self.msgs if pred(m))

    def updates(self, kind: str | None = None) -> list[dict]:
        with self.cv:
            u = [m["params"]["update"] for m in self.msgs if m.get("method") == "session/update"]
        return [x for x in u if kind is None or x["sessionUpdate"] == kind]


def reply(rid):
    return lambda m: m.get("id") == rid and ("result" in m or "error" in m)


class Base(unittest.TestCase):
    mode = "edits"
    stream = False

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.wd = self.tmp / "work"
        self.wd.mkdir()
        (self.wd / "a.txt").write_text("a\n")
        p = mock.patch.object(BND, "temp_dirs", lambda: [])
        p.start()
        self.addCleanup(p.stop)
        base = {k: v for k, v in os.environ.items() if k not in CLEAR}
        e = mock.patch.dict(os.environ, {**base, "STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0"}, clear=True)
        e.start()
        self.addCleanup(e.stop)
        prof = Profile(name="t", path=self.tmp / "p.toml", system="s",
                       tools=["read_file", "write_file", "edit_file", "run_shell"], workdir=self.wd, max_steps=6)
        bk = Backend("fake", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0)

        def fake_resolve(name, backend, workdir=None, check_workdir=True):
            prof.workdir = Path(workdir)
            return prof, bk
        rp = mock.patch("stewart.cli.resolve", side_effect=fake_resolve)
        rp.start()
        self.addCleanup(rp.stop)
        self.out = Out()
        self.srv = A.AcpServer(self.out, mode=self.mode, runs_dir=str(self.tmp / "runs"), stream=self.stream)
        self.addCleanup(self.srv.shutdown)
        self.n = 0

    def send(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.n += 1
            msg["id"] = self.n
        self.srv.feed(json.dumps(msg, ensure_ascii=False))
        return None if notify else self.n

    def call(self, method, params=None):
        return self.out.wait(reply(self.send(method, params)))

    def new(self) -> str:
        self.call("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        return self.call("session/new", {"cwd": str(self.wd), "mcpServers": []})["result"]["sessionId"]

    def prompt(self, sid, text):
        return self.send("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text}]})


class TProtocol(Base):
    def test_initialize(self):
        res = self.call("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": True}}})["result"]
        self.assertEqual(res["protocolVersion"], 1)
        self.assertIs(res["agentCapabilities"]["loadSession"], False)
        self.assertEqual(res["authMethods"], [])
        self.assertEqual(res["agentInfo"]["name"], "stewart")
        self.assertEqual(self.call("initialize", {"protocolVersion": 7})["result"]["protocolVersion"], 1)   # 클라이언트가 높으면 우리 판
        self.assertEqual(self.call("initialize", {})["error"]["code"], A.E_PARAMS)

    def test_unknown_method_notification_and_bad_json(self):
        self.assertEqual(self.call("session/set_mode", {"sessionId": "x", "modeId": "y"})["error"]["code"], A.E_METHOD)
        n = len(self.out.msgs)
        self.send("x/unknown_notice", {}, notify=True)
        self.assertEqual(len(self.out.msgs), n)   # 모르는 알림은 답하지 않는다
        self.srv.feed("{not json")
        self.assertEqual(self.out.msgs[-1]["error"]["code"], A.E_PARSE)

    def test_new_needs_absolute_existing_cwd(self):
        self.assertEqual(self.call("session/new", {"cwd": "work", "mcpServers": []})["error"]["code"], A.E_PARAMS)
        self.assertEqual(self.call("session/new", {"cwd": str(self.tmp / "none"), "mcpServers": []})["error"]["code"], A.E_PARAMS)

    def test_prompt_unknown_session_and_empty(self):
        self.assertEqual(self.out.wait(reply(self.prompt("stw-none", "x")))["error"]["code"], A.E_PARAMS)
        sid = self.new()
        rid = self.send("session/prompt", {"sessionId": sid, "prompt": [{"type": "image", "data": "", "mimeType": "image/png"}]})
        self.assertEqual(self.out.wait(reply(rid))["error"]["code"], A.E_PARAMS)

    def test_close(self):
        sid = self.new()
        self.assertEqual(self.call("session/close", {"sessionId": sid})["result"], {})
        self.assertNotIn(sid, self.srv.sessions)
        self.assertEqual(self.out.wait(reply(self.prompt(sid, "x")))["error"]["code"], A.E_PARAMS)

    def test_prompt_text_blocks(self):
        t = A.prompt_text([{"type": "text", "text": "고쳐라"}, {"type": "resource_link", "uri": "file:///w/a.py", "name": "a.py"},
                           {"type": "resource", "resource": {"uri": "file:///w/b.py", "text": "x = 1"}}])
        self.assertIn("고쳐라", t)
        self.assertIn("[a.py](file:///w/a.py)", t)
        self.assertIn("```file:///w/b.py\nx = 1\n```", t)


class TTurn(Base):
    def test_answer_streams_message_and_end_turn(self):
        sid = self.new()
        with mock.patch.object(C, "chat", side_effect=[r("답이다")]):
            res = self.out.wait(reply(self.prompt(sid, "안녕")))
        self.assertEqual(res["result"], {"stopReason": "end_turn"})
        txt = "".join(u["content"]["text"] for u in self.out.updates("agent_message_chunk"))
        self.assertIn("답이다", txt)
        i_upd = next(i for i, m in enumerate(self.out.msgs) if m.get("method") == "session/update")
        self.assertLess(i_upd, self.out.msgs.index(res))   # 알림이 답보다 먼저

    def test_edit_tool_call_and_diff(self):
        sid = self.new()
        seq = [r(None, [("write_file", {"path": "b.txt", "content": "bee\n"})]), r("만들었다")]
        with mock.patch.object(C, "chat", side_effect=seq):
            res = self.out.wait(reply(self.prompt(sid, "b.txt 를 만들어라")))
        self.assertEqual(res["result"]["stopReason"], "end_turn")
        self.assertEqual((self.wd / "b.txt").read_text(), "bee\n")
        call = self.out.updates("tool_call")[0]
        self.assertEqual((call["kind"], call["status"]), ("edit", "in_progress"))
        self.assertTrue(call["title"].startswith("write_file"))
        upd = self.out.updates("tool_call_update")[0]
        self.assertEqual((upd["toolCallId"], upd["status"]), (call["toolCallId"], "completed"))
        self.assertIn("```diff", upd["content"][0]["content"]["text"])
        self.assertIn("+bee", upd["content"][0]["content"]["text"])

    def test_busy_second_prompt(self):
        sid = self.new()
        gate, entered = threading.Event(), threading.Event()

        def slow(*a, **k):
            entered.set()
            gate.wait(10)
            return r("끝")
        with mock.patch.object(C, "chat", side_effect=slow):
            first = self.prompt(sid, "하나")
            self.assertTrue(entered.wait(10))
            self.assertEqual(self.out.wait(reply(self.prompt(sid, "둘")))["error"]["code"], A.E_BUSY)
            gate.set()
            self.assertEqual(self.out.wait(reply(first))["result"]["stopReason"], "end_turn")

    def test_cancel_at_step_boundary(self):
        sid = self.new()
        box = {}

        def f(*a, **k):
            if not box:
                box["n"] = 1
                self.send("session/cancel", {"sessionId": sid}, notify=True)   # 첫 응답을 받는 사이에 끊김
                return r(None, [("read_file", {"path": "a.txt"})])
            return r("끝")
        with mock.patch.object(C, "chat", side_effect=f):
            res = self.out.wait(reply(self.prompt(sid, "읽어라")))
        self.assertEqual(res["result"]["stopReason"], "cancelled")
        with mock.patch.object(C, "chat", side_effect=[r("다시 답")]):   # 끊긴 뒤 다음 차례는 그대로 돈다
            self.assertEqual(self.out.wait(reply(self.prompt(sid, "계속")))["result"]["stopReason"], "end_turn")


class TStream(Base):
    stream = True

    def test_thought_and_message_chunks_once(self):
        sid = self.new()

        def fs(backend, messages, tools=None, *a, on_delta=None, on_first=None, **kw):
            on_delta("", "생각 조각")
            on_delta("흘린 답", "")
            return {"choices": [{"message": {"role": "assistant", "content": "흘린 답", "reasoning_content": "생각 조각"},
                                 "finish_reason": "stop"}], "usage": {"prompt_tokens": 5, "completion_tokens": 3}}, 0.1
        with mock.patch.object(C, "chat_stream", side_effect=fs):
            res = self.out.wait(reply(self.prompt(sid, "생각하고 답해")))
        self.assertEqual(res["result"]["stopReason"], "end_turn")
        self.assertEqual([u["content"]["text"] for u in self.out.updates("agent_thought_chunk")], ["생각 조각"])
        msg = "".join(u["content"]["text"] for u in self.out.updates("agent_message_chunk"))
        self.assertEqual(msg.count("흘린 답"), 1)   # 흘린 답을 assistant() 로 다시 보내지 않는다


class TPermission(Base):
    mode = "ask"   # 읽기 말고 다 묻는다

    def run_shell_turn(self, answer):
        sid = self.new()
        seq = [r(None, [("run_shell", {"command": "touch made.txt"})]), r("끝")]
        with mock.patch.object(C, "chat", side_effect=seq):
            rid = self.prompt(sid, "파일을 만들어라")
            req = self.out.wait(lambda m: m.get("method") == "session/request_permission")
            answer(sid, req)
            return req, self.out.wait(reply(rid))

    def test_allow(self):
        req, res = self.run_shell_turn(lambda sid, q: self.srv.feed(json.dumps(
            {"jsonrpc": "2.0", "id": q["id"], "result": {"outcome": {"outcome": "selected", "optionId": "allow"}}})))
        p = req["params"]
        self.assertEqual([o["kind"] for o in p["options"]], ["allow_once", "reject_once"])
        self.assertEqual(p["toolCall"]["kind"], "execute")
        self.assertEqual(p["toolCall"]["rawInput"].get("command"), "touch made.txt")
        self.assertEqual(res["result"]["stopReason"], "end_turn")
        self.assertTrue((self.wd / "made.txt").exists())
        self.assertEqual(self.out.updates("tool_call_update")[0]["status"], "completed")

    def test_reject(self):
        _, res = self.run_shell_turn(lambda sid, q: self.srv.feed(json.dumps(
            {"jsonrpc": "2.0", "id": q["id"], "result": {"outcome": {"outcome": "selected", "optionId": "reject"}}})))
        self.assertEqual(res["result"]["stopReason"], "end_turn")
        self.assertFalse((self.wd / "made.txt").exists())
        upd = self.out.updates("tool_call_update")   # 돌리지 않은 호출도 카드를 닫는다(까닭과 함께)
        self.assertEqual([u["status"] for u in upd], ["failed"])
        self.assertIn("거부", upd[0]["content"][0]["content"]["text"])

    def test_client_cancelled_outcome_is_deny(self):
        _, res = self.run_shell_turn(lambda sid, q: self.srv.feed(json.dumps(
            {"jsonrpc": "2.0", "id": q["id"], "result": {"outcome": {"outcome": "cancelled"}}})))
        self.assertEqual(res["result"]["stopReason"], "end_turn")
        self.assertFalse((self.wd / "made.txt").exists())

    def test_session_cancel_while_asking(self):
        _, res = self.run_shell_turn(lambda sid, q: self.send("session/cancel", {"sessionId": sid}, notify=True))
        self.assertEqual(res["result"]["stopReason"], "cancelled")
        self.assertFalse((self.wd / "made.txt").exists())


class TCli(unittest.TestCase):
    def test_version_line_has_no_digits(self):
        out = subprocess.run([sys.executable, "-m", "stewart", "acp", "--version"], capture_output=True, text=True, timeout=60)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, A.VERSION_LINE))
        self.assertFalse(any(ch.isdigit() for ch in out.stdout))

    def test_stdio_only_jsonrpc_and_extra_args_ignored(self):
        tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
                 {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": str(tmp), "mcpServers": []}},
                 {"jsonrpc": "2.0", "id": 3, "method": "session/set_mode", "params": {}}]
        inp = "".join(json.dumps(x) + "\n" for x in lines)
        env = {**os.environ, "STEWART_RUNS_DIR": str(tmp / "runs")}
        out = subprocess.run([sys.executable, "-m", "stewart", "acp", "--acp", "--approval-mode", "default"], input=inp,
                             capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        msgs = [json.loads(x) for x in out.stdout.splitlines() if x.strip()]   # 줄마다 JSON 이 아니면 여기서 깨진다
        by = {m.get("id"): m for m in msgs}
        self.assertEqual(by[1]["result"]["protocolVersion"], 1)
        self.assertTrue(by[2].get("result", {}).get("sessionId", "").startswith("stw-"), by[2])
        self.assertEqual(by[3]["error"]["code"], A.E_METHOD)


if __name__ == "__main__":
    unittest.main()
