"""판 169 가4: 한자 지킴이 — 전역 한 칸 hanja_guard(off 기본 · auto · on), 금지 목록은 백엔드 칸 hanja_ban_file.

판정(가짜 어휘): 문맥에 한자가 있으면 끄고 없으면 켠다. 요청 몸에 금지 목록이 실린다(logit_bias).
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import backend as B, chat as C, hanja as HJ
from stewart.config import Backend, Profile, load_backends
from stewart.record import Recorder
from tests.test_cloud import FakeUI
from tests.test_u169_slot_pin import server

# 가짜 어휘: 번호 → 풀어 쓴 바이트(바이트 수준 BPE 꼴 — 조각 토큰은 UTF-8 이 아니다)
VOCAB = {
    0: b"hello", 1: "가".encode(), 2: "漢".encode(), 3: "字幕".encode(), 4: "か".encode(),
    5: "㐀".encode(),            # 확장 A
    6: "漢".encode()[:2],             # E6 BC — 한자 머리 조각
    7: "가".encode()[:2],             # EA B0 — 한글 머리 조각(막지 않음)
    8: "か".encode()[:2],             # E3 81 — 가나 머리 조각(막지 않음)
    9: b"a" + "中".encode(),          # 섞인 토큰
    10: "中".encode()[2:],            # 이음 바이트만(머리가 아님 — 막지 않음)
    11: "鿿".encode(), 12: "一".encode(),
}
BAN = [2, 3, 5, 6, 9, 11, 12]


def guard(mode, ban=BAN):
    return HJ.Guard(mode, ban)


class TBan(unittest.TestCase):
    def test_build(self):
        self.assertEqual(HJ.build_ban(VOCAB), BAN)
        self.assertEqual(HJ.build_ban({str(k): v.decode("utf-8", errors="replace") if k in (1, 2) else v for k, v in VOCAB.items()}), BAN)


class TGuard(unittest.TestCase):
    def test_auto_turns(self):
        g = guard("auto")
        g.start_turn()
        self.assertEqual(g.fields([{"role": "user", "content": "이 파일을 고쳐라"}]), {HJ.BODY_KEY: BAN})         # 한자 없음 → 켬
        g.start_turn()
        msgs = [{"role": "user", "content": "이 글을 옮겨라"}, {"role": "tool", "content": "第一章 漢字 字幕"}]
        self.assertEqual(g.fields(msgs), {})                                                               # 문맥 한자 ≥ 3 → 끔
        self.assertEqual(g.fields(msgs[:1]), {})                                                           # 한 번 끈 차례는 끝까지
        g.start_turn()
        self.assertEqual(g.fields([{"role": "user", "content": "漢字"}]), {HJ.BODY_KEY: BAN})                # 2자는 문턱 아래
        self.assertEqual(g.fields([{"role": "assistant", "content": "漢字漢字"}]), {HJ.BODY_KEY: BAN})       # 모델 말은 세지 않는다
        self.assertEqual(g.state(), {"mode": "auto", "status": "ok", "ban_n": len(BAN), "turns_on": 2, "turns_off": 1})

    def test_on_off_empty(self):
        msgs = [{"role": "user", "content": "漢字漢字漢字"}]
        self.assertEqual(guard("on").fields(msgs), {HJ.BODY_KEY: BAN})
        self.assertEqual(guard("off").fields([]), {})
        self.assertEqual(guard("on", []).fields([]), {})
        self.assertEqual(HJ.Guard("on", BAN, kind="anthropic").fields([]), {})

    def test_setting(self):
        d = Path(tempfile.mkdtemp())
        f = d / "backends.toml"
        f.write_text('hanja_guard = "auto"\ndefault = "a"\n\n[backends.a]\nbase_url = "http://x/v1"\nmodel = "m"\nhanja_ban_file = "ban.json"\n',
                     encoding="utf-8")
        self.assertEqual(HJ.setting(f, env={}), "auto")
        self.assertEqual(HJ.setting(f, env={HJ.ENV: "on"}), "on")
        self.assertEqual(HJ.setting(f, env={HJ.ENV: "bogus"}), "auto")
        self.assertEqual(HJ.setting(d / "none.toml", env={}), "off")
        bs, _ = load_backends(f)
        self.assertEqual(bs["a"].hanja_ban_file, "ban.json")
        (d / "ban.json").write_text(json.dumps(BAN))
        g = HJ.Guard.for_backend(bs["a"], f, env={})
        self.assertEqual((g.mode, g.ban), ("auto", BAN))
        (d / "ban.json").write_text('{"ids": [1, "x"]}')
        g2 = HJ.Guard.for_backend(bs["a"], f, env={HJ.ENV: "auto"})
        self.assertEqual(g2.ban, [])
        self.assertIn("why_empty", g2.state())
        self.assertTrue(g2.status.startswith("목록 없음(꼴이 아님"))
        f.write_text('[backends.a]\nbase_url = "http://x/v1"\nmodel = "m"\n', encoding="utf-8")
        self.assertEqual(HJ.setting(f, env={}), "off")                                                     # 기본 off

    def test_merge(self):
        b = {"logit_bias": {"2": 5}}
        HJ.merge_bias(b, [2, 3])
        self.assertEqual(b["logit_bias"], {"2": 5, "3": -100})                                             # 사람이 적은 값이 이긴다
        b2 = {"logit_bias": [[3, 1.0]]}
        HJ.merge_bias(b2, [2, 3])
        self.assertEqual(b2["logit_bias"], [[3, 1.0], [2, False]])
        b3 = {}
        HJ.merge_bias(b3, [])
        self.assertEqual(b3, {})


class TRequestBody(unittest.TestCase):
    """진짜 요청 길(backend._body → HTTP)로 — 가짜 서버가 받은 몸."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0", HJ.ENV: "auto"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def sess(self, params=None):
        srv, url, bodies = server(lambda body: {"role": "assistant", "content": "답이다"})
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        tmp = Path(tempfile.mkdtemp())
        (tmp / "ban.json").write_text(json.dumps(BAN))
        p = Profile(name="chat", path=tmp / "p.toml", system="s", tools=["read_file"], workdir=tmp, max_steps=4, raw={})
        b = Backend("f", url, "m", "q", 100000, retries=0, hanja_ban_file=str(tmp / "ban.json"), params=params or {})
        s = C.ChatSession(p, b, Recorder(tmp / "runs", "c"), FakeUI(), stream=False, mode="auto")
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        return s, bodies

    def test_auto_in_body(self):
        s, bodies = self.sess(params={"logit_bias": {"0": 2}})
        s.turn("이 함수 이름을 바꿔 줘")
        s.turn("이 문장을 옮겨 줘: 天地玄黃 宇宙洪荒")
        s.turn("고마워")
        lb = [x.get("logit_bias") for x in bodies]
        self.assertEqual(lb[0], {**{str(i): -100 for i in BAN}, "0": 2})                                   # 켬 + params 의 값과 합침
        self.assertEqual(lb[1], {"0": 2})                                                                   # 문맥에 한자 → 그 차례 끔
        self.assertEqual(lb[2], lb[0])                                                                      # 다음 차례 다시 켬
        self.assertTrue(all("_ban_tokens" not in x for x in bodies))                                        # 속 칸 이름은 나가지 않는다
        sm = s.summary()
        self.assertEqual(sm["hanja_guard"], {"mode": "auto", "status": "ok", "ban_n": len(BAN), "turns_on": 2, "turns_off": 1})
        ev = [json.loads(l) for l in (s.rec.dir / "events.jsonl").read_text().splitlines()]
        self.assertEqual([e["turn"] for e in ev if e["kind"] == "hanja_guard"], [2])

    def test_off_default(self):
        with mock.patch.dict(os.environ, {HJ.ENV: ""}):
            os.environ.pop(HJ.ENV)
            with mock.patch.object(HJ, "setting", return_value="off"):
                s, bodies = self.sess()
                s.turn("안녕")
        self.assertNotIn("logit_bias", bodies[0])
        self.assertNotIn("hanja_guard", s.summary())


class TMissingList(unittest.TestCase):
    """판 169(고침): 켜져 있는데 목록을 못 읽으면 조용히 비우지 않는다 — on 은 시작 거부, auto 는 경고 + 상태 칸(차례 기록·bench 행)."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def backend(self, how):
        f = Path(tempfile.mkdtemp()) / "ban.json"   # 경우마다 새 자리(앞 경우의 파일이 남지 않게)
        if how == "denied":
            f.write_text(json.dumps(BAN))
            f.chmod(0)
            self.addCleanup(f.chmod, 0o600)
            try:
                f.read_text()
                self.skipTest("이 자리에서는 읽기 거부를 만들 수 없다(관리자 권한 등)")
            except PermissionError:
                pass
        return Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0, hanja_ban_file=str(f))

    WHY = {"denied": "목록 없음(읽기 거부(PermissionError): ban.json)", "missing": "목록 없음(파일 없음: ban.json)"}

    def test_on_refuses_start(self):
        from stewart.config import ConfigError
        from stewart import engine
        for how in ("denied", "missing"):
            with self.subTest(how=how):
                b = self.backend(how)
                with mock.patch.dict(os.environ, {HJ.ENV: "on"}):
                    with self.assertRaises(ConfigError) as cm:
                        HJ.Guard.for_backend(b)
                    self.assertIn(self.WHY[how][len("목록 없음("):-1], str(cm.exception))
                    tmp = Path(tempfile.mkdtemp())
                    p = Profile(name="chat", path=tmp / "p.toml", system="s", tools=["read_file"], workdir=tmp, max_steps=2, raw={})
                    with self.assertRaises(ConfigError):
                        C.ChatSession(p, b, Recorder(tmp / "runs", "c"), FakeUI(), stream=False, mode="auto")
                    with mock.patch.object(engine, "chat", side_effect=AssertionError("모델을 부르면 안 된다")), self.assertRaises(ConfigError):
                        engine.run(p, b, "과제", Recorder(tmp / "runs2", "t"))

    def test_auto_warns_and_marks(self):
        from tests.test_u169_runstat import r
        for how in ("denied", "missing"):
            with self.subTest(how=how):
                b = self.backend(how)
                with mock.patch.dict(os.environ, {HJ.ENV: "auto"}):
                    g = HJ.Guard.for_backend(b)
                    self.assertEqual(g.status, self.WHY[how])
                    self.assertIn(self.WHY[how], g.warning)
                    self.assertEqual(g.fields([{"role": "user", "content": "x"}]), {})
                    tmp = Path(tempfile.mkdtemp())
                    p = Profile(name="chat", path=tmp / "p.toml", system="s", tools=["read_file"], workdir=tmp, max_steps=2, raw={})
                    ui = FakeUI()
                    s = C.ChatSession(p, b, Recorder(tmp / "runs", "c"), ui, stream=False, mode="auto")
                    self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
                    self.assertIn(self.WHY[how], ui.out.getvalue())   # 화면 경고 한 줄
                    with mock.patch.object(C, "chat", side_effect=lambda *a, **k: r("답")):
                        s.turn("안녕")
                    ev = [json.loads(l) for l in (s.rec.dir / "events.jsonl").read_text().splitlines()]
                    self.assertEqual([e.get("hanja_guard") for e in ev if e["kind"] == "turn_end"], [self.WHY[how]])   # 차례 기록
                    self.assertEqual(s.summary()["hanja_guard"]["status"], self.WHY[how])

    def test_auto_bench_row(self):
        import argparse
        from stewart import cli, engine
        from tests.test_u169_runstat import r
        for how in ("denied", "missing"):
            with self.subTest(how=how):
                b = self.backend(how)
                tmp = Path(tempfile.mkdtemp())
                p = Profile(name="t", path=tmp / "p.toml", system="s", tools=["read_file"], workdir=tmp, max_steps=2)
                a = argparse.Namespace(jobs=1, workdir=None, setup=None, runs_dir=str(tmp / "runs"), n=1, keep_old=3,
                                       task_file=None, max_steps=2)
                with mock.patch.dict(os.environ, {HJ.ENV: "auto"}), mock.patch.object(engine, "chat", side_effect=lambda *x, **k: r("답")):
                    self.assertEqual(cli.cmd_bench(a, p, b, "과제"), 0)
                bd = next((tmp / "runs").glob("bench-*"))
                row = json.loads((bd / "bench.json").read_text())["runs"][0]
                self.assertEqual(row["hanja_guard"]["status"], self.WHY[how])
                self.assertIn(f"| {self.WHY[how]} |", (bd / "bench.md").read_text())

    def test_off_untouched(self):
        b = self.backend("missing")
        with mock.patch.dict(os.environ, {HJ.ENV: "off"}):
            g = HJ.Guard.for_backend(b)
        self.assertEqual((g.status, g.warning), ("off", ""))


if __name__ == "__main__":
    unittest.main()
