"""SW-58: `stewart acp` 가 모델 목록(표준 ACP SessionModelState)을 알린다 — 클라이언트 피커가 읽는 자리.

- session/new 응답 models{currentModelId, availableModels[{modelId, name}]}(session 꼴: aug 자리), initialize 응답 _meta.modelState(initialize 꼴: grok 자리).
- 기본은 실제 프로필 · 모드로 만든 한 줄(stewart-chat · "stewart · chat · edits"), --model-id · --model-name 으로 바꾼다. session/set_model 은 목록 안 id 만 받는다.
- 목록 찾기(session/new 뒤 버림)는 기록 폴더를 남기지 않는다 — ChatSession 은 첫 prompt 때 만든다.
- aug 자리가 붙이는 인자(--acp · --session-dir · --skill · --append-system-prompt=…)는 버린다.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import acp as A, chat as C
from tests.test_sw55_acp import Base, reply
from tests.test_u170_unattended import r

STATE = {"currentModelId": "stewart-chat", "availableModels": [{"modelId": "stewart-chat", "name": "stewart · chat · edits"}]}


class TModels(Base):
    def test_initialize_meta_model_state(self):
        res = self.call("initialize", {"protocolVersion": 1})["result"]
        self.assertEqual(res["_meta"]["modelState"], STATE)
        self.assertNotIn("delete", res["agentCapabilities"]["sessionCapabilities"])   # aug 자리는 세션 지우기를 요구하지 않는다

    def test_session_new_carries_models(self):
        self.call("initialize", {"protocolVersion": 1})
        res = self.call("session/new", {"cwd": str(self.wd), "mcpServers": []})["result"]
        self.assertTrue(res["sessionId"].startswith("stw-"))
        self.assertEqual(res["models"], STATE)
        st = res["models"]
        self.assertIn(st["currentModelId"], [m["modelId"] for m in st["availableModels"]])

    def test_set_model(self):
        sid = self.new()
        self.assertEqual(self.call("session/set_model", {"sessionId": sid, "modelId": "stewart-chat"})["result"], {})
        self.assertEqual(self.call("session/set_model", {"sessionId": sid, "modelId": "other"})["error"]["code"], A.E_PARAMS)
        self.assertEqual(self.call("session/set_model", {"sessionId": "stw-none", "modelId": "stewart-chat"})["error"]["code"],
                         A.E_PARAMS)

    def test_listing_session_leaves_no_run_dir(self):   # 피커 목록 찾기: new → close(또는 버림)는 기록 폴더 0
        runs = self.tmp / "runs"
        sid = self.new()
        self.assertIsNone(self.srv.sessions[sid].sess)
        self.assertEqual(self.call("session/close", {"sessionId": sid})["result"], {})
        self.assertFalse(runs.exists() and any(runs.iterdir()))
        sid2 = self.new()   # 첫 prompt 에서 만든다 — 차례는 그대로 돈다
        with mock.patch.object(C, "chat", side_effect=[r("답")]):
            self.assertEqual(self.out.wait(reply(self.prompt(sid2, "안녕")))["result"]["stopReason"], "end_turn")
        self.assertIsNotNone(self.srv.sessions[sid2].sess)
        self.assertEqual(len([p for p in runs.iterdir() if "acp-" in p.name]), 1)

    def test_custom_model_line(self):
        srv = A.AcpServer(self.out, runs_dir=str(self.tmp / "runs"), stream=False, model_id="m2", model_name="M2 이름")
        self.addCleanup(srv.shutdown)
        self.assertEqual(srv.models(), {"currentModelId": "m2", "availableModels": [{"modelId": "m2", "name": "M2 이름"}]})

    def test_default_name_matches_real_profile_and_mode(self):
        """기본 피커 이름은 실제로 쓰는 프로필 · 모드를 그대로 보이고, 권한(읽기 전용)을 따로 단정하지 않는다."""
        from stewart.config import load_profile
        writes = {"write_file", "edit_file", "run_shell"}
        for prof, mode in (("chat", "edits"), ("research", "ask")):
            srv = A.AcpServer(self.out, profile=prof, mode=mode, runs_dir=str(self.tmp / "runs"), stream=False)
            self.addCleanup(srv.shutdown)
            line = srv.models()["availableModels"][0]
            self.assertEqual(line, {"modelId": f"stewart-{prof}", "name": f"stewart · {prof} · {mode}"})
            self.assertEqual((srv.profile, srv.mode), (prof, mode))   # 이름에 보인 값 = 세션을 만들 때 쓰는 값
            tools = set(load_profile(prof).tools)
            can_write = "*" in tools or bool(tools & writes)
            self.assertEqual(can_write, prof == "chat")   # chat 은 쓰기 · 셸 도구가 있고 research 는 없다
            for word in ("읽기 전용", "read-only", "-ro"):
                self.assertNotIn(word, line["name"] + line["modelId"])


class TCliAug(unittest.TestCase):
    def run_acp(self, extra):
        tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
                 {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": str(tmp), "mcpServers": []}}]
        env = {**os.environ, "STEWART_RUNS_DIR": str(tmp / "runs")}
        out = subprocess.run([sys.executable, "-m", "stewart", "acp", *extra], input="".join(json.dumps(x) + "\n" for x in lines),
                             capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        by = {m.get("id"): m for m in (json.loads(x) for x in out.stdout.splitlines() if x.strip())}
        self.assertFalse((tmp / "runs").exists() and any((tmp / "runs").iterdir()), "목록 찾기는 기록 폴더를 남기지 않는다")
        return by

    def test_aug_style_args_ignored_and_models_listed(self):
        by = self.run_acp(["--acp", "--session-dir", "/tmp/x-client-private", "--skill", "/tmp/x-skills",
                           "--append-system-prompt=클라이언트 지시문", "--model", "ignored"])
        self.assertEqual(by[1]["result"]["_meta"]["modelState"], STATE)
        self.assertEqual(by[2]["result"]["models"], STATE)

    def test_model_flags(self):
        by = self.run_acp(["--model-id", "q2", "--model-name", "Q2 이름", "--acp"])
        self.assertEqual(by[2]["result"]["models"], {"currentModelId": "q2", "availableModels": [{"modelId": "q2", "name": "Q2 이름"}]})


if __name__ == "__main__":
    unittest.main()
