"""판 169: 생각 되풀이 끊개 — 가까운 되풀이(rule = near) · chat 길 length_retry 에 생각 글.

- 같은 문단(rule = exact)은 전과 같게 걸린다(뒤로 맞음).
- 조금씩 바뀌며 도는 문단(숫자 · 문장부호 · 낱말 한둘)도 창 안에서 N번이면 끊는다.
- 거짓 양성 없음: 짧은 확인 말 되풀이 · 보통 생각 · 파일을 차례로 보는 같은 꼴 문단 · 창 밖으로 멀어진 되풀이.
- 사건 · 구성 요소 기록에 어떤 규칙으로 끊었는지(rule, near 면 similarity).
- chat 길의 length_retry · empty_retry 사건에 끊긴 걸음의 생각 글(engine 길과 같은 꼴).
"""

import dataclasses
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import chat as C, engine, think as TH
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI

KO = ["잠깐, 다시 생각해 보면 x 값은 3 이어야 한다. 그러니 config.py 의 7번째 줄을 다시 확인해야 한다.",
      "잠깐, 다시 생각해 보면 x 값은 4 이어야 한다. 그러니 config.py 의 8번째 줄을 한 번 더 확인해야 한다.",
      "잠깐만, 다시 생각해 보면 x 의 값은 3 이어야 한다! 그러니 config.py 의 7번째 줄을 다시 확인해야겠다."]
EN = ["Wait, let me reconsider. The value of x should be 3, so I need to check line 7 of config.py again.",
      "Wait, let me reconsider again. The value of x should be 5, so I need to re-check line 9 of config.py.",
      "Wait, let me reconsider. The value of x should be 3, so I must check line 7 of config.py once more."]
REAL = ["사용자는 README 의 첫 줄을 바꾸고 싶어 한다. 요구 사항은 여섯 가지다: 이름, 버전, 설명, 설치 방법, 예시, 라이선스.",
        "먼저 파일을 확인하자. README.md 가 있는지, 그리고 그 첫 줄이 지금 무엇인지 본다. 없으면 새로 만들어야 한다.",
        "버전은 pyproject.toml 의 version 칸과 같아야 한다. 0.3.1 로 적혀 있으니 README 에도 0.3.1 로 쓴다.",
        "설치 방법은 uv 를 쓰는 꼴로 쓴다. pip 를 쓰지 말라는 규칙이 있으니 uv sync 한 줄과 uv run 예시를 넣는다.",
        "라이선스는 LICENSE 파일을 보고 MIT 인지 확인한다. 확인되면 README 끝에 한 줄로 적는다.",
        "이제 요구 사항 1번부터 차례로 처리한다. 1번은 이름이고, 이름은 pyproject 의 name 칸과 같게 한다.",
        "요구 사항 2번은 버전이다. 위에서 본 0.3.1 을 쓴다. 3번은 설명인데, 설명은 한 문장으로 짧게 쓴다.",
        "Now I should double-check the example section. The example must run with uv run, and the output should match.",
        "Let me make sure the example output matches what the program prints when called with the --help flag."]
# 서로 다른 채움 문단 90개(정해진 순서로 뽑은 한글 낱말 — 둘씩 겹치는 4-gram 이 거의 없다)
def _fill(n, seed=12345):
    x, out = seed, []
    for _ in range(n):
        ws = []
        for _ in range(20):
            x = (x * 1103515245 + 12345) % 2 ** 31
            ws.append(chr(0xAC00 + x % 11172) + chr(0xAC00 + (x // 11172) % 11172))
        out.append(" ".join(ws) + "을 살펴본다.")
    return out


FILL = _fill(90)
WALK = [f"이제 tests/test_{n}.py 를 돌려 본다. 실패하면 오류 줄을 읽고 원인을 찾은 뒤 해당 함수를 고친다."
        for n in ("alpha", "beta", "gamma", "delta", "epsilon")]


def feed_all(w, paras, sep="\n\n"):
    for p in paras:
        hit = w.feed(p + sep)
        if hit:
            return hit
    return None


class TWatch(unittest.TestCase):
    def test_exact_still_exact(self):
        long = KO[0]   # 60자 넘는 문단도 똑같이 세 번이면 전처럼 exact
        hit = feed_all(TH.RepeatWatch(3), [long, REAL[0], long, long])
        self.assertEqual((hit["rule"], hit["count"]), ("exact", 3))
        self.assertEqual(hit["paragraph"], TH.norm_para(long))
        hit = feed_all(TH.RepeatWatch(3, near=False), [long] * 3)
        self.assertEqual(hit["rule"], "exact")
        short = "The user wants the README first line. Let me read it."   # 60자 밑(가까운 셈 밖) — exact 는 그대로
        self.assertEqual(feed_all(TH.RepeatWatch(3), [short] * 3)["rule"], "exact")

    def test_near_ko_en(self):
        for paras in (KO, EN):
            with self.subTest(p=paras[0][:10]):
                hit = feed_all(TH.RepeatWatch(3), paras)
                self.assertEqual((hit["rule"], hit["count"], hit["at"], hit["paragraphs"]), ("near", 3, 3, 3))
                self.assertGreaterEqual(hit["similarity"], TH.NEAR_SIM)
                self.assertEqual(len(hit["para_hash"]), 12)
                self.assertIsNone(feed_all(TH.RepeatWatch(3), paras[:2]))   # 두 번은 아직
                self.assertIsNone(feed_all(TH.RepeatWatch(3, near=False), paras))   # 끄면 같은 문단만

    def test_numbers_only_change(self):
        paras = [f"단계 {i}: 변수 목록을 다시 훑어보고 경계 값 {i * 13} 이 맞는지 확인한 다음, 처음부터 다시 하나씩 따져 보기로 한다." for i in range(3)]
        self.assertEqual(feed_all(TH.RepeatWatch(3), paras)["rule"], "near")

    def test_no_false_positive_short_confirmations(self):
        w = TH.RepeatWatch(3)
        shorts = ["잠깐, 다시 확인하자.", "좋다, 맞다.", "Wait.", "Hmm, let me check.", "확인했다. 맞다."]
        self.assertIsNone(feed_all(w, shorts * 20))
        varied = [f"좋아, 이 값이 맞는지 한 번 더 확인해 보자({i})." for i in range(20)]   # 24자 넘지만 60자 밑, 번호만 다름
        self.assertIsNone(feed_all(TH.RepeatWatch(3), varied))

    def test_no_false_positive_normal_thinking(self):
        self.assertIsNone(feed_all(TH.RepeatWatch(3), REAL))
        self.assertIsNone(feed_all(TH.RepeatWatch(3), REAL + REAL[:2]))   # 앞 문단을 한 번 되짚는 것은 괜찮다(두 번)

    def test_no_false_positive_file_walk(self):
        self.assertIsNone(feed_all(TH.RepeatWatch(3), WALK))   # 같은 꼴이어도 새 파일 이름을 들고 오면 진전

    def test_window(self):
        far = [KO[0]] + FILL[:45] + [KO[1]] + FILL[45:90] + [KO[2]]   # 사이에 서로 다른 문단 45개 — 창(40) 밖
        self.assertIsNone(feed_all(TH.RepeatWatch(3), far))
        near = [KO[0]] + FILL[:10] + [KO[1]] + FILL[10:20] + [KO[2]]   # 창 안이면 끊는다
        self.assertEqual(feed_all(TH.RepeatWatch(3), near)["rule"], "near")
        self.assertIsNone(feed_all(TH.RepeatWatch(3), FILL))            # 채움 글 자체는 되풀이가 아니다

    def test_paragraphless_loop(self):
        w = TH.RepeatWatch(3)
        hit = None
        for _ in range(400):
            hit = w.feed("잠깐, 다시 생각해 보면 이 값은 3 이어야 한다. 그러니 다시 확인한다. ")
            if hit:
                break
        self.assertEqual(hit["rule"], "near")
        self.assertLess(hit["think_chars"], 4 * TH.LONG_UNIT)

    def test_long_normal_paragraph(self):
        body = " ".join(REAL + FILL)   # 빈 줄 없이 긴 보통 생각
        self.assertGreater(len(body), 3 * TH.LONG_UNIT)
        self.assertIsNone(feed_all(TH.RepeatWatch(3), [body[i:i + 50] for i in range(0, len(body), 50)], sep=""))

    def test_setting(self):
        s = TH.settings(None, env={TH.ENV_REPEAT: "3"})
        self.assertEqual((s["repeat_cut"], s.get("repeat_near", True)), (3, True))
        s = TH.settings(None, env={TH.ENV_REPEAT: "3", TH.ENV_REPEAT_NEAR: "0"})
        self.assertEqual((s["repeat_cut"], s["repeat_near"]), (3, False))
        s = TH.settings(None, env={TH.ENV_REPEAT: "3", TH.ENV_REPEAT_NEAR: "x"})
        self.assertIn(TH.ENV_REPEAT_NEAR, s["ignored"])
        self.assertNotIn("repeat_near", TH.settings(None, env={TH.ENV_REPEAT_NEAR: "0"}))   # 끊개가 꺼져 있으면 칸 없음


def stream_fake(paras, answer="답이다", loops=99):
    """chat · chat_stream 대역: 생각 켬이면 앞 loops 번은 paras 를 문단씩 흘리고(on_delta 가 끊으면 거기서 멈춤) 답, 그 뒤 · 생각 끔이면 바로 답.
    calls: (thinking, overrides) 목록."""
    calls = []

    def f(backend, messages, tools=None, *a, on_delta=None, on_first=None, **kw):
        calls.append((kw.get("thinking"), dict(kw.get("overrides") or {})))
        if kw.get("thinking") is not False and len([c for c in calls if c[0] is not False]) <= loops:
            for p in paras:
                if on_delta:
                    try:
                        on_delta("", p + "\n\n")
                    except TH.ThinkRepeat as e:
                        e.partial = {"reasoning_content": "".join(x + "\n\n" for x in paras)}
                        raise
        return {"choices": [{"message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5}}, 0.1
    return f, calls


def evs(rec):
    return [json.loads(x) for x in (rec.dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]


class TPaths(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0", TH.ENV_REPEAT: "3"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file"], workdir=self.tmp, max_steps=3)
        self.b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0,
                         params={"chat_template_kwargs": {"enable_thinking": True}})

    def check(self, ev, rule):
        cut = [e for e in ev if e["kind"] == "think_repeat_cut"]
        self.assertEqual(len(cut), 2)   # 기본 2단계: 생각 켠 채 다시 → 또 끊겨 생각 끔
        self.assertEqual({c["rule"] for c in cut}, {rule})
        self.assertTrue(cut[0]["reasoning_content"])   # 끊은 데까지의 생각 글이 기록에 닿는다
        comp = [e for e in ev if e["kind"] == "component" and e.get("name") == "think_repeat"]
        self.assertEqual(comp[0]["trigger"], "near_paragraph" if rule == "near" else "same_paragraph")
        self.assertEqual(comp[0]["detail"]["rule"], rule)
        self.assertEqual([(e["stage"], e["next"]) for e in cut], [(1, "think_again"), (2, "think_off")])
        self.assertEqual(cut[0]["retry_sampling"]["presence_penalty"], TH.REPEAT_PENALTY)
        self.assertEqual("similarity" in comp[0]["detail"], rule == "near")

    def go_engine(self, f):
        rec = Recorder(self.tmp / "runs", "t")
        with mock.patch.object(engine, "chat_stream", side_effect=f), mock.patch.object(engine, "chat", side_effect=f):
            s = engine.run(self.p, self.b, "과제", rec)
        return s, evs(rec)

    def go_chat(self, f):
        s = C.ChatSession(self.p, self.b, Recorder(self.tmp / "runs", "c"), FakeUI(), stream=True, mode="auto")
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        with mock.patch.object(C, "chat_stream", side_effect=f), mock.patch.object(C, "chat", side_effect=f):
            self.assertEqual(s.turn("해"), "answered")
        return s, evs(s.rec)

    def test_rules_both_paths(self):
        for path in ("engine", "chat"):
            for paras, rule in ((KO, "near"), ([KO[0]] * 3, "exact"), (EN, "near")):
                with self.subTest(path=path, rule=rule, p=paras[0][:6]):
                    f, calls = stream_fake(paras)
                    s, ev = (self.go_engine if path == "engine" else self.go_chat)(f)
                    if path == "engine":
                        self.assertEqual(s["stop_reason"], "completed")
                    self.assertEqual([c[0] for c in calls], [None, None, False])   # 생각 켬 · 생각 켬(다시) · 생각 끔
                    self.assertGreater(calls[1][1]["presence_penalty"], 0)
                    self.assertIn("seed", calls[1][1])
                    self.check(ev, rule)

    def test_recovered_with_thinking(self):   # 둘째(생각 켠 채)에서 되풀이가 멎으면 생각 끔으로 가지 않는다
        for path in ("engine", "chat"):
            with self.subTest(path=path):
                f, calls = stream_fake(KO, loops=1)
                s, ev = (self.go_engine if path == "engine" else self.go_chat)(f)
                self.assertEqual([c[0] for c in calls], [None, None])
                done = [e for e in ev if e["kind"] == "think_repeat_done"]
                self.assertEqual([(d["cuts"], d["ended"]) for d in done], [(1, "think_on")])
                summ = s if path == "engine" else s.summary()
                self.assertEqual((summ["think_repeat_cuts"], summ["think_repeat_ended_on"]), (1, 1))

    def test_knobs(self):
        with mock.patch.dict(os.environ, {TH.ENV_REPEAT_RETRY: "0"}):   # 0 = 판 159 길(바로 생각 끔)
            f, calls = stream_fake(KO)
            self.go_engine(f)
            self.assertEqual([c[0] for c in calls], [None, False])
        with mock.patch.dict(os.environ, {TH.ENV_REPEAT_RETRY: "2", TH.ENV_REPEAT_PENALTY: "0.5"}):
            f, calls = stream_fake(KO)
            s, ev = self.go_engine(f)
            self.assertEqual([c[0] for c in calls], [None, None, None, False])
            self.assertEqual([c[1].get("presence_penalty") for c in calls[1:3]], [0.5, 1.0])   # 단계마다 더 올린다
            self.assertEqual([e["stage"] for e in ev if e["kind"] == "think_repeat_cut"], [1, 2, 3])
        p = dataclasses.replace(self.p, raw={"tier": {"think": {"think_repeat_cut": 3, "think_repeat_retry": 0}}})
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(TH.ENV_REPEAT, None)
            s = TH.settings(p, env={})
            self.assertEqual((s["repeat_cut"], s["repeat_retry"], s["repeat_penalty"]), (3, 0, TH.REPEAT_PENALTY))
            s = TH.settings(dataclasses.replace(p, raw={"tier": {"think": {"think_repeat_cut": 3, "think_repeat_penalty": 9}}}), env={})
            self.assertIn("think_repeat_penalty", s["ignored"])


class TChatLengthRetry(unittest.TestCase):
    """① chat 길의 length_retry · empty_retry 에 끊긴 걸음의 생각 글(engine 길과 같은 꼴)."""

    def test_reasoning_logged(self):
        tmp = Path(tempfile.mkdtemp())
        p = Profile(name="t", path=tmp / "p.toml", system="s", tools=["read_file"], workdir=tmp, max_steps=3)
        b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0)
        loop = "\n\n".join(KO) * 3

        def resp(content, think, finish, details=None):
            u = {"prompt_tokens": 10, "completion_tokens": 8192, **({"completion_tokens_details": details} if details else {})}
            return {"choices": [{"message": {"role": "assistant", "content": content, "reasoning_content": think},
                                 "finish_reason": finish}], "usage": u}, 0.1
        with mock.patch.dict(os.environ, {"STEWART_REFLECT": "0"}):
            for kind, first in (("length_retry", resp("", loop, "length", {"reasoning_tokens": 8190})),
                                ("empty_retry", resp("", loop, "stop"))):
                with self.subTest(kind=kind):
                    s = C.ChatSession(p, b, Recorder(tmp / "runs", "c"), FakeUI(), stream=False, mode="auto")
                    self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
                    with mock.patch.object(C, "chat", side_effect=[first, resp("답", None, "stop")]):
                        self.assertEqual(s.turn("해"), "answered")
                    e = [x for x in evs(s.rec) if x["kind"] == kind][0]
                    self.assertEqual(e["reasoning_content"], loop)
                    if kind == "length_retry":
                        self.assertEqual(e["think_tokens"], 8190)
                        self.assertGreater(e["length_stats"]["think"]["dup16"], 0.3)   # 되풀이 지표도 engine 길처럼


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
