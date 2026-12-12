"""판 179 시험 도우미: 무인 · 스트리밍 chat --once 꼴 ChatSession 에 가짜 모델 대본을 흘리고 요청 · 사건 · 작업 폴더를 돌려준다.

test_u177_d2b_bytes.one 과 같은 꼴에 (가) 사건 읽기 (나) 응답 timings(생성 속도) (다) 앞채움(마지막 메시지가 assistant) 기록 ·
거부(BackendError 400)를 더했다. 설정 자리는 비운다(빈 STEWART_HUB_CONFIG · XDG_CONFIG_HOME).
"""

import inspect
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from stewart import chat as C
from stewart.backend import BackendError
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI

BASE = {"STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0", "STEWART_UNATTENDED": "1", "STEWART_PROMPT_LANG": "en"}
CLEAR = ("STEWART_TASK_LANG", "STEWART_THINK_REPEAT_CONT", "STEWART_THINK_REPEAT_NEAR", "STEWART_THINK_REPEAT_CUT", "STEWART_COMPACT_AT",
         "STEWART_TOOL_OUTPUT_MAX", "STEWART_TOOL_OUTPUT_MODE", "STEWART_REQ_PLAN", "STEWART_REQ_EVIDENCE", "STEWART_THINK_BUDGET",
         "STEWART_THINK_BUDGET_TIME", "STEWART_ARG_CAP", "STEWART_OUTPUT_LINECUT", "STEWART_ACCEPT_CHECK", "STEWART_ACT_NUDGE",
         "STEWART_THINK_BUDGET_SECS", "STEWART_THINK_CUT_MODE", "STEWART_AUTO_GATE", "STEWART_CHECK_ON_STOP", "STEWART_TODO_NUDGE",
         "STEWART_THINKOFF_PREFILL", "STEWART_PUBKEY_READ", "STEWART_PIPE_HANG",
         "STEWART_ACCEPT_WHOLE", "STEWART_SHELL_HANDOFF", "STEWART_REWRITE_CHECK",
         "STEWART_PASSBACK_AUTO", "STEWART_ZERO_THINK_WATCH", "STEWART_THINK_TEMPERATURE", "STEWART_CONT_THINK_CAP")


def tc(i, name, args):
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def run(script, task, env=None, unattended=True, speed=None, prefill_ok=True, files=None, tools=None, echo_prefill=None,
        reopen=False):
    """대본을 돌린다. 돌려줌: {"sent": [요청], "events": [사건], "wd": 작업 폴더 글 {이름: 내용}, "prefills": [앞채움 요청 번호]}.
    reopen(판 184): 앞채움 요청에도 대본의 생각을 흘려보내고 돌려준다(닫은 생각 뒤 생각을 다시 여는 모델)."""
    cfg = Path(tempfile.mkdtemp()).resolve()
    tmp = Path(tempfile.mkdtemp()).resolve()
    wd = tmp / "work"
    wd.mkdir()
    for k, v in (files or {}).items():
        (wd / k).write_text(v, encoding="utf-8")
    e = {**BASE, "STEWART_HUB_CONFIG": str(cfg / "none.toml"), "XDG_CONFIG_HOME": str(cfg), **(env or {})}
    try:
        with mock.patch.dict(os.environ, e):
            for k in CLEAR:
                if k not in (env or {}):
                    os.environ.pop(k, None)
            p = Profile(name="t", path=tmp / "p.toml", system="You are a coding agent. Use the tools.",
                        tools=tools or ["read_file", "list_dir", "write_file", "edit_file", "search", "glob", "run_shell", "shell_output",
                                        "shell_kill", "todo_write"], workdir=wd, max_steps=40, max_tokens=4096)
            b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0,
                        params={"temperature": 0.2, "chat_template_kwargs": {"enable_thinking": True}})
            kw = dict(stream=True, mode="auto", unattended=unattended)
            if "lean" in inspect.signature(C.ChatSession.__init__).parameters:
                kw.update(lean=unattended, task=task)
            s = C.ChatSession(p, b, Recorder(tmp / "runs", "chat-t"), FakeUI(), **kw)
            sent, prefills, idx = [], [], [0]

            def f(backend, messages, tools=None, *a, on_delta=None, on_first=None, **k):
                sent.append({"messages": json.loads(json.dumps(messages)), "kw": k})
                if messages and messages[-1].get("role") == "assistant":
                    prefills.append(len(sent) - 1)
                    if prefill_ok is not True:
                        raise BackendError("prefill refused", status=prefill_ok or 400)
                m = script[min(idx[0], len(script) - 1)]
                idx[0] += 1
                th = m.get("reasoning_content") or ""
                if on_delta and th and k.get("thinking") is not False and (reopen or not (messages and messages[-1].get("role") == "assistant")):
                    got = ""
                    for piece in re.split(r"(?<=\n\n)", th):
                        got += piece
                        try:
                            on_delta("", piece)
                        except Exception as ex:  # noqa: BLE001 — chat_stream 처럼 받은 데까지를 붙여 올린다
                            ex.partial = {"reasoning_content": got}
                            raise
                msg = dict(m)
                is_pre = bool(messages) and messages[-1].get("role") == "assistant"
                if k.get("thinking") is False or (is_pre and not reopen):
                    msg.pop("reasoning_content", None)
                if is_pre and echo_prefill and msg.get("content") is not None:   # llama-server 처럼 앞채움 글을 content 앞에 붙여 돌려준다
                    msg["content"] = echo_prefill(messages[-1]["content"]) + msg["content"]
                tm = {"predicted_n": 100, "predicted_per_second": speed} if speed else {}
                return {"choices": [{"message": msg, "finish_reason": "tool_calls" if m.get("tool_calls") else "stop"}],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 10}, "timings": tm}, 0.1
            summ = {}
            try:
                with mock.patch.object(C, "chat_stream", side_effect=f), mock.patch.object(C, "chat", side_effect=f):
                    s.run_once(task)
                summ = s.summary()
            finally:
                try:
                    s.rec._ev.close()
                except Exception:  # noqa: BLE001
                    pass
                C.T.close_env(s.env)
            evs = []
            for fp in (tmp / "runs").rglob("events.jsonl"):
                evs += [json.loads(x) for x in fp.read_text(encoding="utf-8").splitlines() if x.strip()]
            out = {x.name: x.read_text(encoding="utf-8", errors="replace") for x in wd.iterdir() if x.is_file()}
            return {"sent": sent, "events": evs, "wd": out, "prefills": prefills, "messages": s.messages,
                    "summary": summ}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(cfg, ignore_errors=True)


def kinds(res, kind):
    return [e for e in res["events"] if e.get("kind") == kind]
