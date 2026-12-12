"""판 169 가2: 측정 칸 — 입력 토큰·prompt_ms·cache_n 합, 작업자에서 돌아온 첫 메인 걸음의 prompt_n, 최종 답 한자 수.

판정: 엔진(run)·대화(chat)가 센 값이 기록(events.jsonl)을 다시 읽어 센 값(runstat.from_events)과 같고, 손셈과도 같다.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import chat as C, engine, runstat as RS
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_u78 import sess


def r(content=None, calls=None, pt=0, pn=0, pms=0.0, cn=0):
    m = {"role": "assistant", "content": content}
    if calls:
        m["tool_calls"] = [{"id": f"c{i}{os.urandom(2).hex()}", "type": "function",
                            "function": {"name": n, "arguments": json.dumps(a)}} for i, (n, a) in enumerate(calls)]
    return ({"choices": [{"message": m, "finish_reason": "stop"}], "usage": {"prompt_tokens": pt, "completion_tokens": 5},
             "timings": {"prompt_n": pn, "prompt_ms": pms, "cache_n": cn, "predicted_n": 5, "predicted_ms": 10.0}}, 0.1)


R0 = {"retry_n": 0, "retry_prompt_tokens": 0, "retry_completion_tokens": 0, "retry_prompt_ms": 0.0}   # 판 169(고침): 다시 보냄 없음


class THanja(unittest.TestCase):
    def test_count(self):
        self.assertEqual(RS.hanja_count("한국어 답이다. 漢字 두 자"), 2)
        self.assertEqual(RS.hanja_count("한글·かな·カナ·ABC 만"), 0)                  # 한글·가나·라틴은 안 센다
        self.assertEqual(RS.hanja_count("확장 A 㐀 하나"), 1)
        self.assertEqual(RS.hanja_count("코드 `漢` 와\n```\n字字\n```\n밖 字"), 1)      # 코드 안은 안 센다
        self.assertEqual(RS.hanja_count(None), 0)


class TAcc(unittest.TestCase):
    def test_after_worker(self):
        a = RS.Acc()
        a.add({"prompt_tokens": 100}, {"prompt_n": 100, "prompt_ms": 50.0, "cache_n": 0})
        a.calls(["delegate"])
        a.add({"prompt_tokens": 130}, {"prompt_n": 30, "prompt_ms": 12.5, "cache_n": 100})   # 작업자 뒤 첫 걸음
        a.add({"prompt_tokens": 140}, {"prompt_n": 10, "prompt_ms": 2.0, "cache_n": 130})
        a.calls(["workers", "read_file"])
        a.add({"prompt_tokens": 150}, {})                                                    # timings 없는 서버
        self.assertEqual(a.prompt_tokens, 520)
        self.assertEqual(a.fields(), {"prompt_ms_total": 64.5, "cache_n_total": 230, "after_worker_prompt_n": [30, None], **R0})

    def test_from_events_after_worker(self):
        d = Path(tempfile.mkdtemp())
        ev = [{"kind": "step", "response": {"usage": {"prompt_tokens": 100}, "timings": {"prompt_n": 100, "prompt_ms": 40.0},
                                            "tool_calls": [{"name": "delegate"}]}},
              {"kind": "step", "response": {"usage": {"prompt_tokens": 180}, "timings": {"prompt_n": 25, "prompt_ms": 9.0, "cache_n": 155},
                                            "content": "끝 字", "tool_calls": []}}]
        (d / "events.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in ev), encoding="utf-8")
        self.assertEqual(RS.from_events(d), {"prompt_tokens_total": 280, "prompt_ms_total": 49.0, "cache_n_total": 155,
                                             "after_worker_prompt_n": [25], "hanja_leak": 1, **R0})


class TEngine(unittest.TestCase):
    def test_run_matches_record(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "a.txt").write_text("x")
        prof = Profile(name="t", path=tmp / "p.toml", system="s", tools=["read_file"], workdir=tmp, max_steps=6)
        seq = [r(calls=[("read_file", {"path": "a.txt"})], pt=1000, pn=1000, pms=400.0, cn=0),
               r("다 읽었다. 結果는 x 다.", pt=1100, pn=100, pms=35.5, cn=1000)]
        rec = Recorder(tmp / "runs", "t")
        with mock.patch.object(engine, "chat", side_effect=lambda *a, **k: seq.pop(0)), \
                mock.patch.dict(os.environ, {"STEWART_REFLECT": "0"}):
            s = engine.run(prof, Backend("fake", "http://x/v1", "m", "q", 100000), "a.txt 를 읽어라", rec)
        hand = {"prompt_tokens_total": 2100, "prompt_ms_total": 435.5, "cache_n_total": 1000, "after_worker_prompt_n": [], "hanja_leak": 2, **R0}
        self.assertEqual({k: s[k] for k in hand}, hand)
        self.assertEqual(RS.from_events(rec.dir), hand)
        self.assertIn("최종 답 한자 수 | 2", (rec.dir / "transcript.md").read_text())


class TChat(unittest.TestCase):
    def test_turns_match_record(self):
        s = sess({})
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        seq = [r(calls=[("list_dir", {"path": "."})], pt=500, pn=500, pms=100.0),
               r("첫 답 漢", pt=560, pn=60, pms=20.0, cn=500),
               r("둘째 답(한자 없음)", pt=600, pn=40, pms=8.0, cn=560)]
        with mock.patch.object(C, "chat", side_effect=lambda *a, **k: seq.pop(0)):
            s.turn("목록")
            s.turn("다음")
        sm = s.summary()
        hand = {"prompt_tokens_total": 1660, "prompt_ms_total": 128.0, "cache_n_total": 1060, "after_worker_prompt_n": [],
                "hanja_leak": 1, "hanja_by_turn": [1, 0], **R0}
        self.assertEqual({k: sm[k] for k in hand}, hand)
        self.assertEqual(RS.from_events(s.rec.dir), hand)


if __name__ == "__main__":
    unittest.main()
