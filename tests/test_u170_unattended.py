"""판 170: 사람 없는 차례(run · chat --once)는 묻지 않고 스스로 끝까지 한다.

- 작업 폴더 밖 쓰기(파일 도구 · 셸)는 거부 · 질문 없이 실행되고, 어디에 썼는지 사건 · 요약 solo · 실행 폴더의 solo.md("혼자 정한 것", 판 170.1 — output.md 에는 붙이지 않는다)에 남는다.
- 설치 명령은 돌고 무엇을 깔았는지 남는다.
- 지시문에서 묻기 · 사람 손 카드 줄이 빠지고 "사람이 없다" 한 줄이 들어간다. ask_user 는 도구 목록에 없다.
- 사람과 대화하는 chat(--once 아님)은 그대로 묻는다. chat 작업자도 그대로 묻는다. STEWART_UNATTENDED=0 이면 판 169 처럼.
- 사용자 설정 폴더(config_guard)는 무인 실행에서도 거부한다.
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import bounds as BND, chat as C, engine, promptlang as PL, tools as T, unattended as UN
from stewart.config import REPO_ROOT, Backend, Profile
from stewart.record import Recorder
from tests.test_cloud import FakeUI

ETC = "/etc/stewart-u170-test.conf"
ETC_R = os.path.realpath(ETC)   # macOS 는 /private/etc — 경계는 실제 경로로 남긴다
_N = [0]


def r(content=None, calls=None):
    msg = {"role": "assistant", "content": content}
    if calls:
        _N[0] += 1
        msg["tool_calls"] = [{"id": f"u{_N[0]}-{i}", "type": "function",
                              "function": {"name": n, "arguments": json.dumps(a, ensure_ascii=False)}} for i, (n, a) in enumerate(calls)]
    return {"choices": [{"message": msg, "finish_reason": "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}, 0.1


def events(rec):
    if not rec._ev.closed:
        rec._ev.flush()
    return [json.loads(x) for x in (rec.dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]


def chat_toml_system() -> str:
    import tomllib
    return tomllib.loads((REPO_ROOT / "profiles" / "chat.toml").read_text(encoding="utf-8"))["system"].strip()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.wd = self.tmp / "work"
        self.out = self.tmp / "outside"
        self.wd.mkdir()
        self.out.mkdir()
        p = mock.patch.object(BND, "temp_dirs", lambda: [])     # 시험 폴더가 임시 폴더라 임시 허용을 끈다
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0"})
        e.start()
        self.addCleanup(e.stop)
        self.bk = Backend("fake", "http://x/v1", "m", "q", 100000)
        real = T.execute
        self.executed = []

        def ex(env, name, args):   # /etc 와 설치는 실제로 돌리지 않는다 — 막히지 않고 실행 자리까지 왔는지만 본다
            self.executed.append((name, dict(args)))
            if name == "write_file" and str(args.get("path", "")).startswith("/etc/"):
                return True, f"{args['path']} 에 썼다"
            if name == "run_shell" and UN.installs(str(args.get("command") or "")):
                return True, "[exit 0]\nSuccessfully installed"
            return real(env, name, args)
        p2 = mock.patch.object(T, "execute", side_effect=ex)
        p2.start()
        self.addCleanup(p2.stop)

    def prof(self, tools=("*",), system="s", **kw):
        return Profile(name="t", path=self.tmp / "p.toml", system=system, tools=list(tools), workdir=self.wd, max_steps=8, **kw)

    SEQ = staticmethod(lambda out: [
        r(calls=[("write_file", {"path": ETC, "content": "x=1\n"})]),
        r(calls=[("write_file", {"path": str(out / "new.txt"), "content": "밖"})]),
        r(calls=[("run_shell", {"command": f"touch {out}/sh.txt"})]),
        r(calls=[("run_shell", {"command": "pip install requests==2.32.3 && echo ok"})]),
        r("다 했다. 혼자 정한 것: requests 를 깔았다."),
    ])


class TPrompt(unittest.TestCase):
    def test_chat_profile_lines(self):
        src = chat_toml_system()
        out, changed = UN.system(src)
        for gone in ("ask_user", "사람 손 카드", "먼저 사람에게 묻는다", "진행할까요", "모르는 것은 묻는다", "외부 질문 카드"):
            self.assertIn(gone, src)
            self.assertNotIn(gone, out, gone)
        self.assertTrue(out.endswith(UN.NOTE))
        self.assertIn("사람이 없다. 스스로 정해서 끝까지 한다. 답의 길이·형식이 정해져 있으면 그 형식만 지키고 정한 것은 답에 적지 않는다. "
                      "형식이 없으면 끝에 정한 것을 짧게 적는다.", out)   # 판 170.2(메인 문구)
        self.assertIn("- 명령은 run_shell로 돌린다.", out)
        self.assertIn("todo_write 로 단계 계획을 내고, 묻지 않고 끝까지 간다", out)
        self.assertIn("- 고친 뒤에는 테스트나 실행으로 확인한다.", out)   # 묻기와 상관없는 줄은 그대로
        self.assertGreaterEqual(len(changed), 6)
        again, changed2 = UN.system(out)
        self.assertEqual(changed2, [])   # 무인판에는 더 뺄 줄이 없다

    def test_english(self):
        out, _ = UN.system(chat_toml_system())
        en = PL.system(out)
        self.assertIn("There is no person.", en)
        self.assertIn("- Run commands with run_shell.", en)
        new = [ln for ln in out.split("\n") if ln not in chat_toml_system().split("\n")]
        self.assertEqual([ln for ln in new if PL.line(ln) == ln], [])   # 무인판에서 새로 생긴 줄은 모두 영어판이 있다

    def test_other_profiles(self):
        import tomllib
        for name in ("code", "code-min", "talk", "worker"):
            sysx = tomllib.loads((REPO_ROOT / "profiles" / f"{name}.toml").read_text(encoding="utf-8")).get("system", "")
            out, _ = UN.system(sysx.strip())
            self.assertNotIn("ask_user", out, name)
            self.assertTrue(out.endswith(UN.NOTE), name)

    def test_installs(self):
        yes = {"pip install requests": "pip install requests", "sudo -E apt-get install -y jq": "apt-get install -y jq",
               "cd x && npm i left-pad": "npm i left-pad", "FOO=1 uv add httpx": "uv add httpx",
               "/usr/local/bin/brew install wget": "brew install wget", "python3 -m pip install -U pip": "python3 -m pip install -U pip"}
        for cmd, want in yes.items():
            self.assertEqual(UN.installs(cmd), [want], cmd)
        for cmd in ("pip list", "npm test", "echo pip install x", "uv run pytest", "ls /etc", "git status"):
            self.assertEqual(UN.installs(cmd), [], cmd)

    def test_knob(self):
        self.assertTrue(UN.on({}))
        for v in ("0", "off", "false", "no"):
            self.assertFalse(UN.on({UN.ENV: v}))


class TFormat(Base):
    """판 170.2: 길이·형식이 정해진 과제 — 지시문은 정한 것을 답에 적지 말라 하고, 엔진도 답(output.md)에 아무것도 붙이지 않는다."""

    def test_format_task_answer_untouched(self):
        sysm, tools = [], []
        seq = [r(calls=[("run_shell", {"command": "pip install sympy"})]),
               r(calls=[("write_file", {"path": str(self.out / "calc.txt"), "content": "6*7"})]), r("42")]

        def fake(backend, messages, *a, **k):
            sysm.append(messages[0]["content"])
            return seq[len(sysm) - 1]
        rec = Recorder(self.tmp / "runs", "f")
        with mock.patch.object(engine, "chat", side_effect=fake), mock.patch.object(engine, "chat_stream", side_effect=fake):
            s = engine.run(self.prof(system=chat_toml_system()), self.bk, "6 곱하기 7 을 숫자 하나로만 답하라.", rec)
        self.assertIn("답의 길이·형식이 정해져 있으면 그 형식만 지키고 정한 것은 답에 적지 않는다", sysm[0])
        self.assertIn("길이·형식·개수 제약", sysm[0])                      # 프로필의 형식 줄도 그대로 남는다
        self.assertEqual((rec.dir / "output.md").read_text(encoding="utf-8"), "42")   # 정한 것 절이 답에 없다
        self.assertNotIn("혼자 정한 것", (rec.dir / "output.md").read_text(encoding="utf-8"))
        self.assertEqual(s["solo"]["installs"], ["pip install sympy"])     # 기록은 solo.md 로
        self.assertIn("pip install sympy", (rec.dir / "solo.md").read_text(encoding="utf-8"))


class TRun(Base):
    def go(self, seq, prof=None, **kw):
        sent, tools = [], []

        def fake(backend, messages, tool_defs=None, *a, **k):
            sent.append(json.loads(json.dumps(messages)))
            tools.append([d["function"]["name"] for d in (tool_defs or [])])
            return seq[len(sent) - 1]
        rec = Recorder(self.tmp / "runs", "t")
        with mock.patch.object(engine, "chat", side_effect=fake), mock.patch.object(engine, "chat_stream", side_effect=fake):
            s = engine.run(prof or self.prof(system=chat_toml_system()), self.bk, "일해", rec, **kw)
        return s, sent, tools, rec

    def test_etc_and_install_run_and_recorded(self):
        s, sent, tools, rec = self.go(self.SEQ(self.out))
        self.assertEqual(s["stop_reason"], "completed")
        self.assertEqual(s["denied"], 0)
        names = [(n, a.get("path") or a.get("command")) for n, a in self.executed]
        self.assertIn(("write_file", ETC), names)                                 # /etc 쓰기가 실행 자리까지 왔다
        self.assertTrue((self.out / "new.txt").exists())                         # 작업 폴더 밖 파일 도구
        self.assertTrue((self.out / "sh.txt").exists())                          # 작업 폴더 밖 셸
        self.assertIn(("run_shell", "pip install requests==2.32.3 && echo ok"), names)   # 설치 명령이 돌았다
        ev = events(rec)
        ow = [e for e in ev if e["kind"] == "unattended_outside_write"]
        self.assertEqual([e["paths"] for e in ow], [[ETC_R], [str(self.out / "new.txt")], [str(self.out / "sh.txt")]])
        self.assertEqual([e["tool"] for e in ow], ["write_file", "write_file", "run_shell"])
        ins = [e for e in ev if e["kind"] == "unattended_install"]
        self.assertEqual([e["commands"] for e in ins], [["pip install requests==2.32.3"]])
        self.assertTrue(any(e["kind"] == "unattended" and e["prompt_changed"] for e in ev))
        self.assertEqual(s["solo"], {"installs": ["pip install requests==2.32.3"],
                                     "outside_writes": [ETC_R, str(self.out / "new.txt"), str(self.out / "sh.txt")]})
        self.assertIs(s["unattended"], True)
        self.assertEqual((rec.dir / "output.md").read_text(encoding="utf-8"), "다 했다. 혼자 정한 것: requests 를 깔았다.")   # 답은 그대로
        self.assertEqual(s["solo_file"], "solo.md")
        solo = (rec.dir / "solo.md").read_text(encoding="utf-8")
        self.assertTrue(solo.startswith("# 혼자 정한 것(엔진 기록)"))
        self.assertIn(f"`{ETC_R}`", solo)
        self.assertIn("`pip install requests==2.32.3`", solo)
        self.assertEqual(json.loads((rec.dir / "summary.json").read_text(encoding="utf-8"))["solo_file"], "solo.md")
        tr = (rec.dir / "transcript.md").read_text(encoding="utf-8")
        self.assertIn("## 혼자 정한 것 → [solo.md](solo.md)", tr)                 # 사람이 읽는 기록이 그 파일을 잇는다
        self.assertIn("`pip install requests==2.32.3`", tr)
        self.assertNotIn("ask_user", tools[0])                                    # 도구 목록에 없다
        sysm = sent[0][0]["content"]
        self.assertIn(UN.NOTE, sysm)
        self.assertNotIn("ask_user 로 묻고 멈춘다", sysm)
        self.assertNotIn("사람 손 카드", sysm)

    def test_no_section_when_nothing_recorded(self):
        s, _, _, rec = self.go([r(calls=[("write_file", {"path": "in.txt", "content": "x"})]), r("끝")])
        self.assertEqual(s["solo"], {"installs": [], "outside_writes": []})
        self.assertEqual((rec.dir / "output.md").read_text(encoding="utf-8"), "끝")
        self.assertFalse((rec.dir / "solo.md").exists())
        self.assertNotIn("solo_file", s)
        self.assertNotIn("혼자 정한 것", (rec.dir / "transcript.md").read_text(encoding="utf-8"))

    def test_shell_deny_rule_still_applies(self):
        p = self.prof()   # deny 는 부모 rule 고리로 준다(규칙 파일과 같은 자리)
        seq = [r(calls=[("run_shell", {"command": f"touch {self.out}/d.txt"})]), r("끝")]
        sent = []

        def fake(backend, messages, *a, **k):
            sent.append(1)
            return seq[len(sent) - 1]
        rec = Recorder(self.tmp / "runs", "t")
        env = T.ToolEnv(workdir=self.wd)
        env.unattended, env.solo = True, UN.new_solo()
        parent = {"env": env, "rule": lambda name, a, deny_only=False: ("deny", "막힘") if name == "run_shell" else (None, "")}
        with mock.patch.object(engine, "chat", side_effect=fake):
            s = engine.run(p, self.bk, "일해", rec, parent=parent)
        self.assertFalse((self.out / "d.txt").exists())                          # 밖 쓰기를 열어도 셸 deny 규칙은 그대로
        self.assertEqual(s["denied"], 1)
        self.assertEqual(env.solo["outside_writes"], [str(self.out / "d.txt")])   # 시도한 밖 경로는 남는다

    def test_config_folder_still_denied(self):
        cfg = self.tmp / "cfg"
        cfg.mkdir()
        with mock.patch.dict(os.environ, {"STEWART_USER_DIR": str(cfg)}):
            s, _, _, rec = self.go([r(calls=[("write_file", {"path": str(cfg / "STEWART.md"), "content": "x"})]), r("끝")])
        self.assertFalse((cfg / "STEWART.md").exists())
        self.assertEqual(s["denied"], 1)

    def test_knob_off_keeps_old(self):
        with mock.patch.dict(os.environ, {UN.ENV: "0"}):
            s, sent, tools, rec = self.go(self.SEQ(self.out))
        self.assertFalse((self.out / "new.txt").exists())
        self.assertNotIn(("write_file", ETC), [(n, a.get("path")) for n, a in self.executed])
        self.assertIn("ask_user", tools[0])
        self.assertNotIn(UN.NOTE, sent[0][0]["content"])
        self.assertNotIn("solo", s)

    def test_interactive_worker_keeps_bounds(self):
        """chat(사람 있음)의 env 를 받은 작업자: 밖 쓰기는 전처럼 거부(ask_outside 없을 때) — 무인으로 바뀌지 않는다."""
        env = T.ToolEnv(workdir=self.wd)
        seq = [r(calls=[("write_file", {"path": str(self.out / "w.txt"), "content": "x"})]), r("끝")]
        n = []

        def fake(backend, messages, *a, **k):
            n.append(1)
            return seq[len(n) - 1]
        with mock.patch.object(engine, "chat", side_effect=fake):
            s = engine.run(self.prof(tools=("read_file", "write_file")), self.bk, "일해", Recorder(self.tmp / "runs", "w"), parent={"env": env})
        self.assertFalse((self.out / "w.txt").exists())
        self.assertEqual(s["denied"], 1)
        self.assertNotIn("solo", s)


class TChatOnce(Base):
    def sess(self, unattended, answers=(), system=None):
        ui = FakeUI(answers)
        s = C.ChatSession(self.prof(system=system or chat_toml_system()), self.bk, Recorder(self.tmp / "runs", "chat-t"), ui,
                          stream=False, mode="auto", unattended=unattended)
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        return s, ui

    def test_once_runs_and_records(self):
        s, ui = self.sess(True)
        with mock.patch.object(C, "chat", side_effect=self.SEQ(self.out)):
            out = s.run_once("일해")
        summ = s.close()
        self.assertEqual(out["stop_reason"], "completed")
        self.assertIn(("write_file", ETC), [(n, a.get("path")) for n, a in self.executed])
        self.assertTrue((self.out / "new.txt").exists())
        self.assertTrue((self.out / "sh.txt").exists())
        self.assertEqual(summ["solo"]["installs"], ["pip install requests==2.32.3"])
        self.assertEqual(summ["solo"]["outside_writes"], [ETC_R, str(self.out / "new.txt"), str(self.out / "sh.txt")])
        self.assertEqual(summ["denied"], 0)
        ev = events(s.rec)
        self.assertEqual(len([e for e in ev if e["kind"] == "unattended_outside_write"]), 3)
        self.assertEqual(len([e for e in ev if e["kind"] == "unattended_install"]), 1)
        self.assertNotIn("outside_approved", [e["kind"] for e in ev])           # 묻지 않았다
        self.assertEqual((s.rec.dir / "output.md").read_text(encoding="utf-8"), "다 했다. 혼자 정한 것: requests 를 깔았다.")
        self.assertEqual(summ["solo_file"], "solo.md")
        self.assertIn(f"`{ETC_R}`", (s.rec.dir / "solo.md").read_text(encoding="utf-8"))
        self.assertIn("## 혼자 정한 것 → [solo.md](solo.md)", (s.rec.dir / "transcript.md").read_text(encoding="utf-8"))
        self.assertNotIn("ask_user", s.tool_names)
        self.assertIn(UN.NOTE, s.messages[0]["content"])
        self.assertNotIn("사람 손 카드", s.messages[0]["content"])

    def test_interactive_chat_still_asks(self):
        s, ui = self.sess(False, answers=["n", "n"])
        seq = [r(calls=[("write_file", {"path": ETC, "content": "x=1\n"})]),
               r(calls=[("write_file", {"path": str(self.out / "new.txt"), "content": "밖"})]), r("끝")]
        with mock.patch.object(C, "chat", side_effect=seq):
            s.turn("써")
        self.assertEqual(ui.answers, [])                                         # 두 번 물었다
        self.assertNotIn(("write_file", ETC), [(n, a.get("path")) for n, a in self.executed])
        self.assertFalse((self.out / "new.txt").exists())
        self.assertIn("ask_user", s.tool_names)
        self.assertNotIn(UN.NOTE, s.messages[0]["content"])
        self.assertIn("사람 손 카드", s.messages[0]["content"])
        self.assertNotIn("solo", s.summary())
        self.assertEqual([e for e in events(s.rec) if e["kind"].startswith("unattended")], [])

    def test_human_boundary_note(self):
        s, _ = self.sess(True)
        note = s._err_watch("sudo ls", "[exit 1]\nsudo: a password is required", {})
        self.assertIn("이 실행에는 사람이 없다", note)
        self.assertNotIn("사람 손 카드", note)
        s2, _ = self.sess(False)
        self.assertIn("사람 손 카드", s2._err_watch("sudo ls", "[exit 1]\nsudo: a password is required", {}))

    def test_once_worker_inherits(self):
        """--once 의 작업자(같은 env 를 쓰는 engine.run): 무인을 따른다 — 밖 쓰기를 돌리고 부모 solo 에 남긴다."""
        s, _ = self.sess(True)
        seq = [r(calls=[("write_file", {"path": str(self.out / "wk.txt"), "content": "x"})]), r("끝")]
        n = []

        def fake(backend, messages, *a, **k):
            n.append(1)
            return seq[len(n) - 1]
        with mock.patch.object(engine, "chat", side_effect=fake):
            ws = engine.run(self.prof(tools=("read_file", "write_file")), self.bk, "일해", Recorder(self.tmp / "runs", "w"),
                            parent={"env": s.env, "ask_outside": lambda *a: "물어봤다"})
        self.assertTrue((self.out / "wk.txt").exists())
        self.assertEqual(ws["denied"], 0)
        self.assertEqual(s.env.solo["outside_writes"], [str(self.out / "wk.txt")])
        self.assertNotIn("solo", ws)   # 작업자 요약에는 두지 않는다(부모 끝 보고에 모인다)



class TCli(unittest.TestCase):
    """실제 명령 `stewart chat --once`(하위 프로세스, 사용자 꼴 환경): 무인이 켜져 밖 쓰기를 묻지 않고 남긴다. =0 이면 전처럼 거부."""

    def go(self, extra_env, cmd="once"):
        from tests.test_hub import msg
        from tests.test_realuse_shape import FakeModel, make_user_shape
        import subprocess
        import sys
        root = Path(tempfile.mkdtemp(prefix="u170c-")).resolve()
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        work, out = root / "work", root / "outside"
        work.mkdir()
        out.mkdir()
        target = out / "cli.txt"
        fm = FakeModel(route=lambda b: msg("끝") if any(m.get("role") == "tool" for m in b.get("messages") or [])
                       else msg(calls=[("write_file", {"path": str(target), "content": "x"})]))
        self.addCleanup(fm.close)
        env = make_user_shape(root, fm.url)
        env.pop("STEWART_UNATTENDED", None)
        env.update(STEWART_MEMORY="0", STEWART_SEARXNG_URL="http://127.0.0.1:9/search", STEWART_REFLECT="0", **extra_env)
        common = ["--backend", "cloud", "-p", "chat", "--workdir", str(work)]
        argv = (["chat", "--once", *common, "밖에 써"] if cmd == "once" else ["run", *common, "--task", "밖에 써"])
        r = subprocess.run([sys.executable, "-m", "stewart", *argv], env=env, cwd=str(root), capture_output=True, text=True,
                           timeout=180, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.lines = r.stdout.strip().splitlines()
        if cmd == "once":
            self.last = json.loads(self.lines[-1])
            run_dir = Path(self.last["run_dir"])
        else:
            run_dir = Path(next(x for x in self.lines if x.startswith("transcript: "))[len("transcript: "):]).parent
        tools = [d["function"]["name"] for d in ([b for b in fm.requests if b.get("tools")][0]["tools"])]
        return target, run_dir, tools

    def test_cli_once_unattended(self):
        target, run_dir, tools = self.go({})
        self.assertTrue(target.exists())
        s = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(s["solo"]["outside_writes"], [str(target)])
        self.assertIs(s["unattended"], True)
        self.assertEqual((run_dir / "output.md").read_text(encoding="utf-8"), "끝")                # 답에는 붙지 않는다
        self.assertEqual(self.last["solo_file"], str(run_dir / "solo.md"))           # 끝 줄이 그 파일을 잇는다
        self.assertIn(f"`{target}`", (run_dir / "solo.md").read_text(encoding="utf-8"))
        self.assertNotIn("ask_user", tools)

    def test_cli_once_knob_off(self):
        target, run_dir, tools = self.go({UN.ENV: "0"})
        self.assertFalse(target.exists())                                          # 물을 사람이 없어 빈 답 = 거부(판 169)
        self.assertIn("ask_user", tools)
        self.assertNotIn("solo", json.loads((run_dir / "summary.json").read_text(encoding="utf-8")))
        self.assertNotIn("solo_file", self.last)
        self.assertFalse((run_dir / "solo.md").exists())


    def test_cli_run_points_to_solo(self):
        target, run_dir, tools = self.go({}, cmd="run")
        self.assertTrue(target.exists())
        self.assertEqual((run_dir / "output.md").read_text(encoding="utf-8"), "끝")
        self.assertEqual(self.lines[-1], f"혼자 정한 것: {run_dir / 'solo.md'}")      # run 끝 줄이 그 파일을 잇는다
        self.assertIn(f"`{target}`", (run_dir / "solo.md").read_text(encoding="utf-8"))
        self.assertNotIn("ask_user", tools)

if __name__ == "__main__":
    unittest.main()
