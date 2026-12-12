"""판 169: 기본 생성 상한 — 표(backends params)·프로필에 max_tokens 가 없으면 요청 몸에 min(8192, 문맥/4).

판정: 값 없음 → 몸에 기본 상한, 값 있음 → 그 값 그대로(기본이 덮지 않는다), 아주 작은 문맥 → 문맥/4.
요약·bench 행에 "값(프로필|표|기본)". 상한에서 끊긴 글 답(엔진)은 stop_reason = length(completed 아님).
"""

import argparse
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import backend as B, chat as C, cli, compact, cutoff as CO, engine
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_u169_slot_pin import server


def be(ctx=100000, **params):
    return Backend("f", "http://127.0.0.1:9/v1", "m", "q", ctx, retries=0, params=params)


def prof(tmp, mt=None):
    return Profile(name="t", path=tmp / "p.toml", system="s", tools=["read_file"], workdir=tmp, max_steps=3, max_tokens=mt)


def r(content, finish="stop"):
    return {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}, 0.1


class TBody(unittest.TestCase):
    MSG = [{"role": "user", "content": "x"}]

    def test_no_value_gets_default(self):
        self.assertEqual(B._body(be(), self.MSG)["max_tokens"], 8192)            # 문맥/4 = 25000 > 8192
        self.assertEqual(B._body(be(16384), self.MSG)["max_tokens"], 4096)       # 문맥/4 가 더 작다
        self.assertEqual(B.max_tokens_label(None, be()), "8192(기본)")

    def test_table_value_wins(self):
        self.assertEqual(B._body(be(max_tokens=30000), self.MSG)["max_tokens"], 30000)   # 기본(8192)보다 커도 표가 이긴다
        self.assertEqual(B._body(be(max_tokens=100), self.MSG)["max_tokens"], 100)
        body = B._body(be(max_completion_tokens=700), self.MSG)
        self.assertEqual((body.get("max_tokens"), body["max_completion_tokens"]), (None, 700))   # 다른 이름의 상한도 존중
        self.assertEqual(B.max_tokens_label(None, be(max_tokens=30000)), "30000(표)")

    def test_call_value_wins(self):
        self.assertEqual(B._body(be(max_tokens=30000), self.MSG, max_tokens=512)["max_tokens"], 512)   # 걸음마다 준 값(프로필·생각 상한)
        tmp = Path(tempfile.mkdtemp())
        self.assertEqual(B.max_tokens_label(prof(tmp, 1000), be(max_tokens=30000)), "1000(프로필)")

    def test_tiny_context(self):
        self.assertEqual(B._body(be(2048), self.MSG)["max_tokens"], 512)
        self.assertEqual(B._body(be(3), self.MSG)["max_tokens"], 1)             # 0 은 보내지 않는다
        self.assertEqual(B._body(be(0), self.MSG)["max_tokens"], 8192)           # 문맥을 모르면 8192
        self.assertEqual(B.max_tokens_label(None, be(2048)), "512(기본)")

    def test_reserve_unchanged_note_uses_default(self):
        tmp = Path(tempfile.mkdtemp())
        self.assertEqual(compact.reply_reserve(prof(tmp), be(2048)), 0)          # 접기 여유는 전과 같다(적힌 값만) — 접는 때가 바뀌지 않게
        self.assertEqual(compact.reply_reserve(prof(tmp), be(max_tokens=300)), 300)
        self.assertEqual(CO.limit_of(prof(tmp), be(16384)), "4096")              # 끊김 알림의 상한(전: "서버 기본값")

    def test_anthropic_label_only(self):
        from stewart import anthropic_backend as AB
        tmp = Path(tempfile.mkdtemp())
        b = Backend("a", "https://x/v1", "m", "q", 200000, retries=0, kind="anthropic")
        self.assertEqual(B.max_tokens_label(None, b), f"{AB.DEFAULT_MAX_TOKENS}(기본)")   # 실제로 싣는 값(그 모듈의 기본)
        self.assertEqual(compact.reply_reserve(prof(tmp), b), 0)                        # 접기 여유는 전과 같다


class TWire(unittest.TestCase):
    """가짜 서버가 받은 몸: 값 없음 · 값 있음 · 작은 문맥."""

    def test_sent(self):
        srv, url, bodies = server(lambda body: {"role": "assistant", "content": "끝"})
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        for b, want in ((Backend("f", url, "m", "q", 100000, retries=0), 8192),
                        (Backend("f", url, "m", "q", 100000, retries=0, params={"max_tokens": 20000}), 20000),
                        (Backend("f", url, "m", "q", 1000, retries=0), 250)):
            B.chat(b, [{"role": "user", "content": "x"}])
            self.assertEqual(bodies[-1]["max_tokens"], want)


class TSummary(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.tmp = Path(tempfile.mkdtemp())

    def test_engine_summary_and_meta(self):
        for b, mt, want in ((be(), None, "8192(기본)"), (be(max_tokens=20000), None, "20000(표)"),
                            (be(1000), None, "250(기본)"), (be(max_tokens=20000), 777, "777(프로필)")):
            with self.subTest(want=want):
                rec = Recorder(self.tmp / "runs", "t")
                with mock.patch.object(engine, "chat", side_effect=lambda *a, **k: r("답")):
                    s = engine.run(prof(self.tmp, mt), b, "과제", rec)
                self.assertEqual(s["max_tokens"], want)
                ev = [json.loads(l) for l in (rec.dir / "events.jsonl").read_text().splitlines()]
                meta = next(e["meta"] for e in ev if e["kind"] == "run_start")
                v, src = want[:-1].split("(")
                self.assertEqual((meta["max_tokens"], meta["max_tokens_src"]), (int(v), src))

    def test_engine_cut_answer_is_length(self):
        rec = Recorder(self.tmp / "runs", "t")
        with mock.patch.object(engine, "chat", side_effect=[r("길게 쓰다가 상한에서", "length"), r("안 닿아야 한다")]) as m:
            s = engine.run(prof(self.tmp), be(), "과제", rec)
        self.assertEqual((s["stop_reason"], s["success"], m.call_count, s["length_stops"]), ("length", False, 1, 1))
        ev = [json.loads(l) for l in (rec.dir / "events.jsonl").read_text().splitlines()]
        cut = [e for e in ev if e["kind"] == "cut_answer"]
        self.assertEqual(cut[0]["max_tokens"], "8192")

    def test_chat_summary(self):
        from tests.test_cloud import FakeUI
        s = C.ChatSession(prof(self.tmp), be(2048), Recorder(self.tmp / "runs", "c"), FakeUI(), stream=False, mode="auto")
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        self.assertEqual(s.summary()["max_tokens"], "512(기본)")

    def test_bench_row(self):
        a = argparse.Namespace(jobs=1, workdir=None, setup=None, runs_dir=str(self.tmp / "runs"), n=1, keep_old=3, task_file=None, max_steps=2)
        with mock.patch.object(engine, "chat", side_effect=lambda *x, **k: r("답")):
            self.assertEqual(cli.cmd_bench(a, prof(self.tmp), be(), "과제"), 0)
        bd = next((self.tmp / "runs").glob("bench-*"))
        self.assertEqual(json.loads((bd / "bench.json").read_text())["runs"][0]["max_tokens"], "8192(기본)")
        md = (bd / "bench.md").read_text()
        self.assertIn("| max_tokens |", md)
        self.assertIn("| 8192(기본) |", md)


if __name__ == "__main__":
    unittest.main()
