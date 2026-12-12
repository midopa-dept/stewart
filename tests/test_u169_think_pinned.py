"""판 169: 백엔드가 생각을 박아 끄면 조용히 덮지 않는다 · 공개 예시는 생각을 박지 않는다.

- 예시 backends.example.toml 의 백엔드 params 에 enable_thinking 이 없다(생각 켬/끔은 등급 think 가 정한다).
- 예시의 등급 칸(주석)을 풀어 그대로 쓰면 presto · moderato 가 생각 켬으로 돈다(요청 몸 enable_thinking = true).
- 백엔드 params 가 enable_thinking = false 를 박았는데 등급 · 프로필 · 환경이 생각 손잡이(노력 · 생각 상한 · 샘플링 · 끊개)를 바라면
  경고 한 줄(시작 화면 · 요약 think_warning · 사건 think_pinned_off). 등급 think 로 켬끔을 정했으면 그것이 이겨 경고하지 않는다.
"""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import chat as C, cli, engine, spawn as SP, think as TH
from stewart.config import REPO_ROOT, Backend, Profile, load_backends
from stewart.record import Recorder
from tests.test_cloud import FakeUI
from tests.test_u169_slot_pin import server

EXAMPLE = REPO_ROOT / "backends.example.toml"


def unfold_tiers(text: str) -> str:
    """예시의 presto · moderato 칸(주석)을 푼다 — "# [tiers.presto]" 부터 한글 설명 줄("# 등급마다 …") 앞까지,
    "# 키 = 값" · "# [표]" 줄만 풀고 "# # 설명" 줄은 주석으로 남긴다."""
    out, on = [], False
    for ln in text.splitlines():
        if ln.startswith("# [tiers.presto]"):
            on = True
        if on and ln.startswith("# ") and not ln.startswith("# # "):
            if ln[2:3] == "[" or (ln[2:3].isascii() and ln[2:3].isalpha()):
                ln = ln[2:]
            else:
                on = False
        out.append(ln)
    return "\n".join(out) + "\n"


def prof(tmp, tier_raw=None):
    return Profile(name="t", path=tmp / "p.toml", system="s", tools=["read_file"], workdir=tmp, max_steps=2,
                   raw={"tier": tier_raw} if tier_raw else {})


def answer(*a, **k):
    return {"choices": [{"message": {"role": "assistant", "content": "답"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2}}, 0.1


class TExample(unittest.TestCase):
    def test_backends_do_not_pin_thinking(self):
        bs, _ = load_backends(EXAMPLE)
        for name in ("local", "cloud"):
            ctk = bs[name].params.get("chat_template_kwargs") or {}
            self.assertNotIn("enable_thinking", ctk, name)
            self.assertFalse(TH.pinned_off(bs[name]))
        self.assertIn("생각 켬/끔은 등급(think)이 정한다", EXAMPLE.read_text(encoding="utf-8"))

    def test_example_tiers_think_on(self):
        srv, url, bodies = server(lambda body: {"role": "assistant", "content": "끝"})
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        d = Path(tempfile.mkdtemp())
        f = d / "backends.toml"
        f.write_text(unfold_tiers(EXAMPLE.read_text(encoding="utf-8")).replace("http://127.0.0.1:8080/v1", url), encoding="utf-8")
        tiers = SP.load_tiers(f)
        self.assertEqual({k: tiers[k]["think"].get("think") for k in ("presto", "moderato")}, {"presto": True, "moderato": True})
        bs, default = load_backends(f)
        b = bs[default]
        self.assertEqual(b.base_url, url)
        for name in ("presto", "moderato"):
            with self.subTest(tier=name):
                tmp = Path(tempfile.mkdtemp())
                err = io.StringIO()
                with mock.patch.dict(os.environ, {"STEWART_REFLECT": "0"}), contextlib.redirect_stderr(err):
                    s = engine.run(prof(tmp, SP.tier_raw(tiers[name], b)), b, "과제", Recorder(tmp / "runs", "t"))
                self.assertEqual(s["stop_reason"], "completed")
                self.assertIs(bodies[-1]["chat_template_kwargs"]["enable_thinking"], True)   # 생각 켬으로 나간다
                self.assertNotIn("think_warning", s)
                self.assertNotIn("생각을 끔", err.getvalue())
                if name == "presto":
                    self.assertEqual(bodies[-1]["chat_template_kwargs"].get("reasoning_effort"), "low")   # 판 159 기본이 먹는다


class TWarning(unittest.TestCase):
    PINNED = {"temperature": 0.2, "chat_template_kwargs": {"enable_thinking": False}}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def b(self, **kw):
        return Backend("pin", "http://127.0.0.1:9/v1", "m", "q", 65536, retries=0, params=json.loads(json.dumps(self.PINNED)), **kw)

    def run_engine(self, tier_raw):
        rec = Recorder(self.tmp / "runs", "t")
        err = io.StringIO()
        with mock.patch.object(engine, "chat", side_effect=answer), contextlib.redirect_stderr(err):
            s = engine.run(prof(self.tmp, tier_raw), self.b(), "과제", rec)
        ev = [json.loads(x) for x in (rec.dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        return s, err.getvalue(), ev

    def test_engine_warns(self):
        s, err, ev = self.run_engine({"think": {"think_max_tokens": 3072, "think_repeat_cut": 3, "think_sampling": "qwen"}})
        w = s["think_warning"]
        self.assertTrue(w.startswith("백엔드 pin 가 생각을 끔(params chat_template_kwargs.enable_thinking = false) — 등급 생각 칸 무시됨("))
        for k in ("think_max_tokens(tier)", "think_repeat_cut(tier)", "think_sampling(tier)"):
            self.assertIn(k, w)
        self.assertIn("think = true", w)                      # 고칠 곳
        self.assertIn(f"경고 — {w}", err)                     # 시작 화면(표준 오류) 한 줄
        pe = [e for e in ev if e["kind"] == "think_pinned_off"]
        self.assertEqual((len(pe), pe[0]["backend"]), (1, "pin"))
        self.assertIn("think_warning", cli.SUMMARY_KEYS)      # 요약 줄 · bench 행

    def test_env_and_default_effort(self):
        with mock.patch.dict(os.environ, {TH.ENV_REPEAT: "3"}):   # 환경 손잡이도 무시되면 알린다
            s, _, _ = self.run_engine(None)
        self.assertIn("think_repeat_cut(env)", s["think_warning"])
        t = SP.tier_raw({"name": "presto", "think": {}}, self.b())   # presto 기본 노력 low(판 159)도 생각 끔이면 뜻이 없다
        s, _, _ = self.run_engine(t)
        self.assertIn("reasoning_effort low(default)", s["think_warning"])

    def test_no_warning(self):
        for why, tier_raw, b in (("등급 think = true 가 이긴다", {"think": {"think": True, "think_repeat_cut": 3}}, None),
                                 ("등급이 일부러 끔", {"think": {"think": False, "think_max_tokens": 3072}}, None),
                                 ("손잡이 없음", None, None),
                                 ("생각 고정 API", {"think": {"think_max_tokens": 3072}}, self.b(thinking_control="none"))):
            with self.subTest(why=why):
                rec = Recorder(self.tmp / "runs", "t")
                calls = []

                def f(*a, **k):
                    calls.append(k)
                    return answer()
                with mock.patch.object(engine, "chat", side_effect=f), mock.patch.object(engine, "chat_stream", side_effect=f), \
                        contextlib.redirect_stderr(io.StringIO()):
                    s = engine.run(prof(self.tmp, tier_raw), b or self.b(), "과제", rec)
                self.assertNotIn("think_warning", s)
                if why.startswith("등급 think = true"):
                    self.assertIs(calls[0].get("thinking"), True)   # 백엔드의 false 를 등급이 덮는다(backend.thinking_kwargs)

    def test_chat_warns(self):
        ui = FakeUI()
        s = C.ChatSession(prof(self.tmp, {"think": {"think_max_tokens": 3072}}), self.b(), Recorder(self.tmp / "runs", "c"), ui,
                          stream=False, mode="auto")
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        self.assertIn("생각을 끔", ui.out.getvalue())
        self.assertIn("think_max_tokens(tier)", s.summary()["think_warning"])
        s2 = C.ChatSession(prof(self.tmp, {"think": {"think": True, "think_max_tokens": 3072}}), self.b(),
                           Recorder(self.tmp / "runs", "c2"), FakeUI(), stream=False, mode="auto")
        self.addCleanup(lambda: s2.rec._ev.closed or s2.rec._ev.close())
        self.assertNotIn("think_warning", s2.summary())


if __name__ == "__main__":
    unittest.main()
