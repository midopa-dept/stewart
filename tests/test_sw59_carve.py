"""SW-59 외과적 조각 — 손잡이마다 양성(켜면 바뀜) · 음성(기본 끔이면 그대로) 시험.

⑤ STEWART_THINKING_BUDGET_KEY · ④ STEWART_OUTPUT_LINECUT=whole · STEWART_COMPACT_CLIP_LINES · ② STEWART_KIND_AWARE ·
③ 프로필 oneshot · ① STEWART_NOTE_IN_TOOL · 미번역 [엔진] 문구 둘(entr.py).
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import carve as CV, chat as C, compact as CP, engine, entr, guard as G, longrun as LR, reflect as RF
from stewart import steer as ST, think as TH, toolrepair as TR, webnudge as WN
from stewart.config import Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI
from tests.test_u170_unattended import events, r
from tests.test_u175_run_path import Base as RunBase

THINK = {"chat_template_kwargs": {"enable_thinking": True}}
RO = ("read_file", "list_dir", "search", "glob")


def env(**kw):
    return mock.patch.dict(os.environ, {k: str(v) for k, v in kw.items()})


# ── ⑤ 서버 생각 예산 키 ─────────────────────────────────────────────
class TBudgetKey(unittest.TestCase):
    def kw(self, e: dict):
        bk = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, params=dict(THINK))
        p = Profile(name="t", path=Path("/x/p.toml"), system="s", tools=[], workdir=Path("/tmp"))
        with mock.patch.dict(os.environ, e, clear=False):
            s = TH.settings(p)
        return s, TH.call_kwargs(bk, s, None, 1000)

    def test_default_is_vllm_key(self):   # 음성: 키 손잡이가 없으면 판 123 그대로
        s, kw = self.kw({"STEWART_THINKING_TOKEN_BUDGET": "1500"})
        self.assertEqual(kw["overrides"], {"thinking_token_budget": 1500})
        self.assertNotIn("budget_keys", s)

    def test_strata_key(self):   # 양성: strata 키 이름으로만
        _, kw = self.kw({"STEWART_THINKING_TOKEN_BUDGET": "1500", "STEWART_THINKING_BUDGET_KEY": "strata"})
        self.assertEqual(kw["overrides"], {"reasoning_budget_tokens": 1500})

    def test_all_keys_and_bad_value(self):
        _, kw = self.kw({"STEWART_THINKING_TOKEN_BUDGET": "900", "STEWART_THINKING_BUDGET_KEY": "all"})
        self.assertEqual(kw["overrides"], {"thinking_token_budget": 900, "reasoning_budget_tokens": 900, "thinking_budget_tokens": 900})
        _, kw = self.kw({"STEWART_THINKING_TOKEN_BUDGET": "900", "STEWART_THINKING_BUDGET_KEY": "nope"})
        self.assertEqual(kw["overrides"], {"thinking_token_budget": 900})

    def test_no_budget_no_key(self):   # 음성: 예산이 없으면 키 손잡이만으로는 아무것도 싣지 않는다
        s, kw = self.kw({"STEWART_THINKING_BUDGET_KEY": "strata"})
        self.assertEqual(kw, {})
        self.assertIsNone(TH.budget_check(s, "x" * 99999))

    def test_budget_check(self):
        s = {"budget": 1000, "budget_keys": ["reasoning_budget_tokens"]}
        self.assertTrue(TH.budget_check(s, "a" * 2650)["honored"])         # 약 1,000 토큰
        bad = TH.budget_check(s, "a" * 2650 * 3)
        self.assertEqual((bad["honored"], bad["keys"]), (False, ["reasoning_budget_tokens"]))


class TBudgetChat(unittest.TestCase):
    """⑤ 길: 서버가 생각을 닫으므로 엔진 user 말이 없다 — current_turn 되돌려 넣기에서 앞 걸음 사고가 남는다."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        (self.tmp / "a.txt").write_text("a\n")

    def test_budget_key_on_request_and_passback_kept(self):
        sent = []

        def f(backend, messages, tools=None, *a, **kw):
            sent.append((json.loads(json.dumps(messages)), kw))
            if len(sent) == 1:
                resp, dt = r(None, [("read_file", {"path": "a.txt"})])
            else:
                resp, dt = r("끝")
            resp["choices"][0]["message"]["reasoning_content"] = "생각" * 50
            return resp, dt
        bk = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0, params=dict(THINK))
        p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file"], workdir=self.tmp, max_steps=5)
        with env(STEWART_THINKING_TOKEN_BUDGET=800, STEWART_THINKING_BUDGET_KEY="strata", STEWART_REFLECT=0, STEWART_ENV_BLOCK=0):
            s = C.ChatSession(p, bk, Recorder(self.tmp / "runs", "c"), FakeUI(), stream=False, mode="auto")
            self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
            with mock.patch.object(C, "chat", side_effect=f):
                s.turn("읽어라")
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0][1]["overrides"].get("reasoning_budget_tokens"), 800)
        self.assertNotIn("thinking_token_budget", sent[0][1]["overrides"])
        second = sent[1][0]
        self.assertFalse([m for m in second[2:] if m["role"] == "user"], "엔진 user 말이 끼지 않았다")
        self.assertTrue(any(m["role"] == "assistant" and m.get("reasoning_content") for m in second), "앞 걸음 사고가 실렸다")
        ev = [e for e in events(s.rec) if e["kind"] == "server_think_budget"]
        self.assertTrue(ev and ev[0]["honored"] and ev[0]["keys"] == ["reasoning_budget_tokens"])


# ── ④ 출력 줄이기 · 접기 ─────────────────────────────────────────────
GRID = "\n".join(("#" if i % 3 else ".") * 270 for i in range(44)) + "\n"   # dev16 #1 꼴: 44줄 × 270자 = 11,924자


class TLinecutWhole(unittest.TestCase):
    def test_mode_from_env(self):
        self.assertEqual(LR.linecut_mode({}), "cut")
        self.assertIsNone(LR.linecut_mode({"STEWART_OUTPUT_LINECUT": "0"}))
        self.assertEqual(LR.linecut_mode({"STEWART_OUTPUT_LINECUT": "whole"}), "whole")

    def test_whole_keeps_lines_intact(self):   # 양성: 남긴 줄은 원본 줄 그대로, 생략 범위와 다시 보는 명령
        text, m = LR.reduced_text(GRID, 8000, "en", "/r/o.txt", linecut="whole")
        self.assertEqual((m["mode"], m["cut_lines"]), ("whole-lines", 0))
        body = [ln for ln in text.splitlines() if ln and not ln.startswith("[")]
        self.assertTrue(body and all(len(ln) == 270 for ln in body))
        self.assertIn("omitted", text)
        self.assertIn("sed -n", text)
        self.assertLessEqual(len(text), 8000 + 400)

    def test_cut_mode_cuts_line_middles(self):   # 음성 대조: 판 179 기본(cut)은 줄 안 가운데를 자른다
        text, m = LR.reduced_text(GRID, 8000, "en", "/r/o.txt", linecut=True)
        self.assertGreater(m["cut_lines"], 0)
        self.assertIn("…[+", text)

    def test_off_is_head_tail(self):
        text, m = LR.reduced_text(GRID, 8000, "en", None, linecut=False)
        self.assertIn("shortened to the head, the tail", text)

    def test_chat_reads_knob(self):
        tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        p = Profile(name="t", path=tmp / "p.toml", system="s", tools=["run_shell"], workdir=tmp)
        bk = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0)
        for v, want in ((None, "cut"), ("whole", "whole")):
            e = {"STEWART_REFLECT": "0"} if v is None else {"STEWART_REFLECT": "0", "STEWART_OUTPUT_LINECUT": v}
            with mock.patch.dict(os.environ, e):
                os.environ.pop("STEWART_OUTPUT_LINECUT", None) if v is None else None
                s = C.ChatSession(p, bk, Recorder(tmp / "runs", "c"), FakeUI(), stream=False, mode="auto", unattended=True)
            s.rec._ev.close()
            self.assertEqual(s.lr["linecut"], want)


class TClipLines(unittest.TestCase):
    TXT = "\n".join(f"{i:>5}\tline number {i} " + "x" * 40 for i in range(1, 60))

    def test_off_is_300_chars(self):   # 음성
        out = CP._clip(self.TXT, 300)
        self.assertTrue(out.startswith(self.TXT[:300]))
        self.assertIn("원래", out)
        self.assertNotIn("줄 1–", out)

    def test_on_keeps_whole_lines(self):   # 양성
        with env(STEWART_COMPACT_CLIP_LINES=1):
            out = CP._clip(self.TXT, 300)
        kept = out.split("\n…(압축:")[0].split("\n")
        self.assertEqual(kept, self.TXT.split("\n")[:len(kept)])
        self.assertIn(f"줄 1–{len(kept)} 만 남김", out)
        self.assertIn("compacted", entr.text(out))


# ── ② 일 종류 알아보기 ──────────────────────────────────────────────
class TKindAware(unittest.TestCase):
    def test_helpers(self):
        self.assertTrue(CV.is_json_answer('{"verdict": "SILENT", "findings": []}'))
        self.assertTrue(CV.is_json_answer('```json\n{"a": 1}\n```'))
        self.assertFalse(CV.is_json_answer("- 한 줄 목록"))
        note = "[엔진이 붙인 환경 정보 — 과제가 아니다]\n환경:\n- OS: mac\n- 셸: run_shell 은 /bin/bash 에서 돈다\n- 작업 폴더: /w\n- 파이썬: python3 있음"
        self.assertEqual(CV.drop_shell_lines(note).splitlines()[-1], "- 작업 폴더: /w")

    def test_language_check(self):
        p = Profile(name="t", path=Path("/x"), system="s", tools=list(RO), workdir=Path("/tmp"), language="ko")
        js = '{"verdict": "SILENT", "findings": []}'
        self.assertIsNotNone(engine._language_problem(p, js))   # 음성: 기본은 지금처럼 되돌린다
        with env(STEWART_KIND_AWARE=1):
            self.assertIsNone(engine._language_problem(p, js))   # 양성
            self.assertIsNotNone(engine._language_problem(p, "This is an English report."))   # JSON 아닌 영어는 그대로

    def test_read_streak_nudge(self):
        g = G.LoopGuard()
        self.assertIsNone(g.step_names({"read_file"}))
        outs = [g.step_names({"read_file"}) for _ in range(5)]
        self.assertTrue(outs[-1])   # 음성: 기본은 6단계에 재촉
        g2 = G.LoopGuard()
        g2.streak_nudge = False
        self.assertFalse(any(g2.step_names({"read_file"}) for _ in range(12)))   # 양성


class TKindAwareRun(RunBase):
    def first_user(self, tools, on: bool):
        e = {"STEWART_ENV_BLOCK": "1", **({"STEWART_KIND_AWARE": "1"} if on else {})}
        with mock.patch.dict(os.environ, e):
            if not on:
                os.environ.pop("STEWART_KIND_AWARE", None)
            s, sent, ev, _ = self.run_seq([r("끝")], prof=self.prof(tools=tools), unattended=True)
        return next(m["content"] for m in sent[0] if m["role"] == "user")

    def test_ro_profile_no_shell_lines(self):
        self.assertIn("run_shell", self.first_user(RO, False))   # 음성: 기본은 셸 줄이 붙는다(H4)
        self.assertNotIn("run_shell", self.first_user(RO, True))   # 양성
        self.assertIn("run_shell", self.first_user((*RO, "run_shell"), True))   # 대조: 셸이 있으면 그대로


# ── ③ 단발 무도구 ─────────────────────────────────────────────────
class TOneshot(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        (self.tmp / "a.py").write_text("x = 1\ny = 2\n")
        (self.tmp / ".env").write_text("TOKEN=secret\n")
        (self.tmp / "b.bin").write_bytes(b"\0\1\2")
        self.bk = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0, params=dict(THINK))

    def prof(self, raw):
        return Profile(name="ex", path=self.tmp / "p.toml", system="뽑아라", tools=list(RO), workdir=self.tmp, raw=raw)

    def test_single_request_no_tools(self):   # 양성
        calls = []

        def f(backend, messages, tools=None, *a, **kw):
            calls.append((messages, tools, kw))
            return r("- x 는 1")
        rec = Recorder(self.tmp / "runs", "ex")
        with mock.patch.object(engine, "chat", side_effect=f):
            s = engine.run(self.prof({"oneshot": True, "oneshot_files": ["*"]}), self.bk, "값을 적어라", rec)
        self.assertEqual(len(calls), 1)
        msgs, tools, kw = calls[0]
        self.assertIsNone(tools)
        self.assertEqual((kw["thinking"], kw["max_tokens"], kw["overrides"]), (False, 4096, {"temperature": 0.2}))
        user = msgs[1]["content"]
        self.assertIn("[파일 a.py", user)
        self.assertIn("    1\tx = 1", user)
        self.assertNotIn("secret", user)       # 비밀 꼴은 넣지 않는다
        self.assertNotIn("b.bin\n", user)
        self.assertEqual((s["stop_reason"], s["steps"], s["tool_calls"]), ("completed", 1, 0))
        self.assertEqual((Path(s["run_dir"]) / "output.md").read_text(), "- x 는 1")
        skipped = {m["path"]: m.get("skipped") for m in s["oneshot_files"]}
        self.assertEqual((skipped[".env"], skipped["b.bin"]), ("secret_or_hidden", "binary"))

    def test_thinking_and_temperature_knobs(self):
        calls = []
        with mock.patch.object(engine, "chat", side_effect=lambda b, m, t=None, *a, **kw: (calls.append(kw), r("ok"))[1]):
            engine.run(self.prof({"oneshot": True, "oneshot_thinking": True, "oneshot_temperature": 0.5, "oneshot_max_tokens": 1024}),
                       self.bk, "x", Recorder(self.tmp / "runs", "ex"))
        self.assertEqual((calls[0]["thinking"], calls[0]["max_tokens"], calls[0]["overrides"]), (True, 1024, {"temperature": 0.5}))

    def test_off_is_normal_path(self):   # 음성: oneshot 이 없으면 보통 길(도구 정의가 실림)
        calls = []
        with mock.patch.object(engine, "chat", side_effect=lambda b, m, t=None, *a, **kw: (calls.append(t), r("ok"))[1]), \
                mock.patch.object(engine, "chat_stream", side_effect=lambda b, m, t=None, *a, **kw: (calls.append(t), r("ok"))[1]), \
                env(STEWART_REFLECT=0):
            engine.run(self.prof({}), self.bk, "x", Recorder(self.tmp / "runs", "ex"))
        self.assertTrue(calls and calls[0])


# ── ① 알림을 tool 꼬리에 ─────────────────────────────────────────────
class TNoteInTool(unittest.TestCase):
    def msgs(self):
        return [{"role": "system", "content": "s"}, {"role": "user", "content": "과제"},
                {"role": "assistant", "content": None, "reasoning_content": "앞 걸음 사고", "tool_calls": [{"id": "c1"}]},
                {"role": "tool", "tool_call_id": "c1", "content": "결과"}]

    def test_off_appends_user_and_drops_thought(self):   # 음성: 지금 길 — user 말이 끼면 current_turn 이 앞 사고를 뺀다
        m = self.msgs()
        RF.append_user(m, "[엔진] 알림")
        self.assertEqual(m[-1]["role"], "user")
        self.assertNotIn("reasoning_content", TR.strip_old_turns(m)[2])

    def test_on_appends_to_tool_and_keeps_thought(self):   # 양성
        m = self.msgs()
        with env(STEWART_NOTE_IN_TOOL=1):
            RF.append_user(m, "[엔진] 알림")
            self.assertEqual(CV.add_note(m, "[엔진] 둘째"), "tool")
        self.assertEqual((m[-1]["role"], m[-1]["content"]), ("tool", "결과\n\n[엔진] 알림\n\n[엔진] 둘째"))
        self.assertEqual(TR.strip_old_turns(m)[2]["reasoning_content"], "앞 걸음 사고")

    def test_on_falls_back_to_user_when_no_tool_before(self):
        m = [{"role": "system", "content": "s"}, {"role": "user", "content": "과제"}, {"role": "assistant", "content": "답"}]
        with env(STEWART_NOTE_IN_TOOL=1):
            self.assertEqual(CV.add_note(m, "[엔진] x"), "user")
        self.assertEqual(m[-1], {"role": "user", "content": "[엔진] x"})


class TNoteInToolBrake(unittest.TestCase):
    """① 위에서 제동(할 일 알림)을 다시 켜도 앞 걸음 사고가 남는다 — 같은 대본을 손잡이 끔 · 켬으로."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        (self.tmp / "a.txt").write_text("a\n")

    def run_once(self, on: bool):
        sent, n = [], [0]
        plan = [("todo_write", {"items": [{"content": "읽기", "status": "in_progress"}]})] + [("read_file", {"path": "a.txt"})] * 5

        def f(backend, messages, tools=None, *a, **kw):
            sent.append(json.loads(json.dumps(messages)))
            i = n[0]
            n[0] += 1
            resp, dt = r(None, [plan[i]]) if i < len(plan) else r("끝")
            resp["choices"][0]["message"]["reasoning_content"] = f"사고{i}"
            return resp, dt
        bk = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0, params=dict(THINK))
        p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["read_file", "todo_write"], workdir=self.tmp, max_steps=10)
        e = {"STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0", "STEWART_TODO_NUDGE": "1", "STEWART_NOTE_IN_TOOL": "1" if on else "0"}
        with mock.patch.dict(os.environ, e):
            s = C.ChatSession(p, bk, Recorder(self.tmp / "runs", f"c{on}"), FakeUI(), stream=False, mode="auto")
            self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
            with mock.patch.object(C, "chat", side_effect=f):
                s.turn("읽어라")
        nudges = [e for e in events(s.rec) if e["kind"] == "todo_nudge"]
        return sent[len(plan)], nudges   # 마지막 도구 걸음 뒤 요청(최종 답 앞 — 답 뒤 알림은 앞이 tool 이 아니라 user 로 간다)

    def test_brake_without_losing_thought(self):
        last_off, nudges_off = self.run_once(False)
        last_on, nudges_on = self.run_once(True)
        self.assertTrue(nudges_off and nudges_on, "할 일 알림(제동)이 두 길 모두 걸렸다")
        kept = lambda msgs: sum(1 for m in msgs if m["role"] == "assistant" and m.get("reasoning_content"))   # noqa: E731
        self.assertFalse([m for m in last_on[2:] if m["role"] == "user"], "켬: 알림이 user 말로 끼지 않았다")
        self.assertTrue([m for m in last_off[2:] if m["role"] == "user"], "끔: 알림이 user 말로 끼었다")
        self.assertGreater(kept(last_on), kept(last_off), "켬이 앞 걸음 사고를 더 많이 싣는다")
        self.assertTrue(any("todo list has not changed" in str(m.get("content")) or "할 일 목록이 도구" in str(m.get("content"))
                            for m in last_on if m["role"] == "tool"))


# ── 미번역 [엔진] 문구 둘 ───────────────────────────────────────────
class TTranslations(unittest.TestCase):
    def test_missing_command_and_secret_note(self):
        self.assertIn("is not in this shell", entr.text(WN.missing_note("file", [])))
        self.assertIn("(for Python use `python3`)", entr.text(WN.missing_note("python", ["python3"])))
        en = entr.text(ST.SECRET_READ_NOTE.format(paths="/tmp/a.key"))
        self.assertTrue(en.startswith("[engine] /tmp/a.key is a secret-looking file."))
        self.assertNotIn("[엔진]", en)


if __name__ == "__main__":
    unittest.main()
