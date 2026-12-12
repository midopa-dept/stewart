"""판 169(고침): 측정 칸이 서버에 보낸 요청을 모두 센다 — 걸음 · 버리고 다시 보낸 요청(retry) · 도구 없이 한 번 더(side).

- prompt_tokens_total = 보낸 요청 전부의 입력 합(engine · chat 같은 뜻). 버린 몫은 retry_* 칸에 따로.
- 다시 보냄 사건(length_retry · empty_retry)에 timings 를 싣는다. 옛 기록(timings 없음)은 retry_untimed, retry_prompt_ms = null.
- 도중에 끊은 요청(think_repeat_cut — usage 없음)은 retry_unmeasured.
- runstat.from_events 가 같은 값을 다시 센다(옛 기록도).
"""

import argparse
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import chat as C, cli, engine, runstat as RS, think as TH
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI

TIM = lambda pn, pms, cn: {"prompt_n": pn, "prompt_ms": pms, "cache_n": cn, "predicted_n": 5, "predicted_ms": 10.0}


def resp(content=None, calls=None, pt=0, ct=5, tim=None, finish="stop", think=None):
    m = {"role": "assistant", "content": content, **({"reasoning_content": think} if think else {})}
    if calls:
        m["tool_calls"] = [{"id": f"c{os.urandom(2).hex()}", "type": "function",
                            "function": {"name": n, "arguments": json.dumps(a)}} for n, a in calls]
    out = {"choices": [{"message": m, "finish_reason": finish}], "usage": {"prompt_tokens": pt, "completion_tokens": ct}}
    if tim:
        out["timings"] = tim
    return out, 0.1


def seq_with_retries(timed=True):
    """걸음 1(도구) → 생각만 하다 상한(버림) → 걸음 2 답. 생각만 하고 멈춤(버림)은 두 번째 차례에."""
    t = TIM if timed else (lambda *a: None)
    return [resp(calls=[("read_file", {"path": "a.txt"})], pt=1000, tim=t(1000, 400.0, 0)),
            resp("", pt=1100, ct=8192, tim=t(100, 30.0, 1000), finish="length", think="생각 " * 50),
            resp("다 읽었다.", pt=1120, ct=7, tim=t(20, 6.0, 1100))]


class TAcc(unittest.TestCase):
    def test_kinds(self):
        a = RS.Acc()
        a.add({"prompt_tokens": 100, "completion_tokens": 5}, TIM(100, 50.0, 0))
        a.add({"prompt_tokens": 110, "completion_tokens": 8192}, TIM(10, 4.0, 100), "retry")
        a.add({"prompt_tokens": 120, "completion_tokens": 9}, TIM(20, 6.0, 100), "side")
        self.assertEqual(a.prompt_tokens, 330)
        f = a.fields()
        self.assertEqual((f["prompt_ms_total"], f["cache_n_total"]), (60.0, 200))
        self.assertEqual({k: f[k] for k in ("retry_n", "retry_prompt_tokens", "retry_completion_tokens", "retry_prompt_ms")},
                         {"retry_n": 1, "retry_prompt_tokens": 110, "retry_completion_tokens": 8192, "retry_prompt_ms": 4.0})
        self.assertNotIn("retry_untimed", f)
        a.add({"prompt_tokens": 90, "completion_tokens": 31}, None, "retry")   # timings 없음(옛 기록 · 그런 서버)
        a.cut()                                                                  # 도중에 끊음(usage 없음)
        f = a.fields()
        self.assertEqual((f["retry_n"], f["retry_prompt_tokens"], f["retry_untimed"], f["retry_unmeasured"]), (3, 200, 1, 1))
        self.assertIsNone(f["retry_prompt_ms"])                                  # 0 으로 메우지 않는다

    def test_old_record_recount(self):
        """판 169 전 꼴(다시 보냄 사건에 usage 만) — K03 probe 와 같은 짜임."""
        d = Path(tempfile.mkdtemp())
        ev = [{"kind": "step", "step": 1, "response": {"usage": {"prompt_tokens": 6522, "completion_tokens": 66},
                                                       "timings": {"prompt_n": 269, "prompt_ms": 3721.0, "cache_n": 6253}}},
              {"kind": "step", "step": 2, "response": {"usage": {"prompt_tokens": 6712, "completion_tokens": 313},
                                                       "timings": {"prompt_n": 194, "prompt_ms": 3405.0, "cache_n": 6518}}},
              {"kind": "empty_retry", "step": 3, "usage": {"prompt_tokens": 6943, "completion_tokens": 31}},
              {"kind": "step", "step": 3, "response": {"usage": {"prompt_tokens": 6987, "completion_tokens": 35}, "content": "답",
                                                       "timings": {"prompt_n": 48, "prompt_ms": 2022.0, "cache_n": 6939}}},
              {"kind": "reflect", "step": 3, "usage": {"prompt_tokens": 7000, "completion_tokens": 40}},
              {"kind": "think_repeat_cut", "step": 3}]
        (d / "events.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in ev), encoding="utf-8")
        s = RS.from_events(d)
        self.assertEqual(s["prompt_tokens_total"], 20221 + 6943 + 7000)
        self.assertEqual((s["retry_n"], s["retry_prompt_tokens"], s["retry_completion_tokens"]), (2, 6943, 31))
        self.assertEqual((s["retry_untimed"], s["retry_unmeasured"], s["retry_prompt_ms"]), (1, 1, None))
        self.assertEqual(s["prompt_ms_total"], 9148.0)                           # 시간 있는 요청만(걸음 셋)


class TPaths(unittest.TestCase):
    """engine · chat 같은 대본 → 같은 칸, 기록을 다시 읽은 값과 같다."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "a.txt").write_text("x")
        self.env = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file"], workdir=self.tmp, max_steps=6)
        self.b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0)

    KEYS = ("prompt_tokens_total", "prompt_ms_total", "cache_n_total", "retry_n", "retry_prompt_tokens",
            "retry_completion_tokens", "retry_prompt_ms")

    def run_both(self, seq_fn):
        rec = Recorder(self.tmp / "runs", "t")
        q = seq_fn()
        with mock.patch.object(engine, "chat", side_effect=lambda *a, **k: q.pop(0)):
            se = engine.run(self.p, self.b, "a.txt 를 읽어라", rec)
        s = C.ChatSession(self.p, self.b, Recorder(self.tmp / "runs", "c"), FakeUI(), stream=False, mode="auto")
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        q = seq_fn()
        with mock.patch.object(C, "chat", side_effect=lambda *a, **k: q.pop(0)):
            s.turn("a.txt 를 읽어라")
        return se, rec.dir, s.summary(), s.rec.dir

    def test_length_retry_counted_same(self):
        se, edir, sc, cdir = self.run_both(seq_with_retries)
        want = {"prompt_tokens_total": 3220, "prompt_ms_total": 436.0, "cache_n_total": 2100, "retry_n": 1,
                "retry_prompt_tokens": 1100, "retry_completion_tokens": 8192, "retry_prompt_ms": 30.0}
        for name, summ, d in (("engine", se, edir), ("chat", sc, cdir)):
            with self.subTest(path=name):
                self.assertEqual({k: summ.get(k) for k in self.KEYS}, want)
                re_ = RS.from_events(d)
                self.assertEqual({k: re_.get(k) for k in self.KEYS}, want)   # 기록을 다시 읽어도 같다
                self.assertEqual(summ["completion_tokens"], 5 + 8192 + 7)    # 생성은 한 번씩만
                ev = [json.loads(x) for x in (d / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
                lr = [e for e in ev if e["kind"] == "length_retry"][0]
                self.assertEqual(lr["timings"]["prompt_ms"], 30.0)            # 다시 보냄 사건에 timings

    def test_untimed_server(self):
        se, edir, sc, cdir = self.run_both(lambda: seq_with_retries(timed=False))
        for summ, d in ((se, edir), (sc, cdir)):
            self.assertEqual((summ["retry_n"], summ["retry_untimed"], summ["retry_prompt_ms"]), (1, 1, None))
            self.assertEqual(RS.from_events(d)["retry_prompt_ms"], None)

    def test_think_cut_unmeasured(self):
        from tests.test_u169_think_near import KO, stream_fake
        f, calls = stream_fake(KO)
        b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0, params={"chat_template_kwargs": {"enable_thinking": True}})
        rec = Recorder(self.tmp / "runs", "t")
        with mock.patch.dict(os.environ, {TH.ENV_REPEAT: "3"}), mock.patch.object(engine, "chat_stream", side_effect=f), \
                mock.patch.object(engine, "chat", side_effect=f):
            s = engine.run(self.p, b, "과제", rec)
        self.assertEqual((s["retry_n"], s["retry_unmeasured"], s["retry_prompt_ms"]), (2, 2, None))
        self.assertEqual({k: RS.from_events(rec.dir)[k] for k in ("retry_n", "retry_unmeasured")}, {"retry_n": 2, "retry_unmeasured": 2})


class TBench(unittest.TestCase):
    def test_bench_row_and_table(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "a.txt").write_text("x")
        p = Profile(name="t", path=tmp / "p.toml", system="s", tools=["read_file"], workdir=tmp, max_steps=4)
        b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0)
        for timed, cell in ((True, "| 30.0 |"), (False, "| 시간 없음 |")):
            with self.subTest(timed=timed):
                q = seq_with_retries(timed)
                a = argparse.Namespace(jobs=1, workdir=None, setup=None, runs_dir=str(tmp / f"runs{timed}"), n=1, keep_old=3,
                                       task_file=None, max_steps=4)
                with mock.patch.dict(os.environ, {"STEWART_REFLECT": "0"}), \
                        mock.patch.object(engine, "chat", side_effect=lambda *x, **k: q.pop(0)):
                    self.assertEqual(cli.cmd_bench(a, p, b, "a.txt 를 읽어라"), 0)
                bd = next((tmp / f"runs{timed}").glob("bench-*"))
                agg = json.loads((bd / "bench.json").read_text())
                self.assertEqual((agg["retry_prompt_tokens"], agg["runs"][0]["retry_n"]), (1100, 1))
                self.assertEqual(agg["retry_prompt_ms"], 30.0 if timed else None)
                md = (bd / "bench.md").read_text()
                self.assertIn("| retry_prompt_tokens | retry_prompt_ms |", md)
                self.assertIn(cell, md)
                self.assertIn("버리고 다시 보낸 몫 1100", md)


if __name__ == "__main__":
    unittest.main()


# 판 171: 이 묶음은 판 169–170 길(끊은 · 빈 생각을 버리고 생각 끄고 다시)을 본다 — 새 길(생각 잇기)은 test_u171_long_run
_KEEP_OFF = None


def setUpModule():
    global _KEEP_OFF
    from unittest import mock as _mock
    _KEEP_OFF = _mock.patch.dict(os.environ, {"STEWART_KEEP_THOUGHT": "0", "STEWART_AUTO_GATE": "0"})
    _KEEP_OFF.start()


def tearDownModule():
    _KEEP_OFF.stop()
