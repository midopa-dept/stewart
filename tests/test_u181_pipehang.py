"""판 181: 파이프 묶임 — `서버 start 2>&1 | tail -20` 에서 데몬으로 떨어져 나간 자식이 파이프 쓰기 끝을 쥐면 tail 이 EOF 를 못 받아
run_shell 이 상한까지 돌아오지 않았다(P-E11 과제 7 mailman, 내부 기록).

- STEWART_PIPE_HANG(초, 기본 30, 0 = 끔): 출력 없이 그만큼 지나면 이 명령에서 생긴 셸 자식을 본다. 남은 것이 파이프 거르개(tail · grep …)뿐이고
  (사이 셸은 건너뜀) CPU 도 그대로면 그 거르개만 끝내고, 명령은 이어 돈다(뒤 명령 · 셸 상태 그대로). 데몬은 건드리지 않는다.
- 켜져 있으면 run_shell 의 background 설명에 "서버 · 데몬 시작은 이것으로" 덧줄. 끄면 판 180 요청 그대로(test_u181_bytes).
"""

import os
import signal
import sys
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from stewart import osdep, promptlang as PL, shell as S, tools as T

DAEMON = ("{py} -c \"import os,time\nif os.fork(): os._exit(0)\nos.setsid()\nopen('dpid','w').write(str(os.getpid()))\n"
          "print('daemon up', flush=True)\ntime.sleep(20)\" 2>&1 | tail -20")


def tab(**procs):
    """시험용 표: 이름=(ppid, 명령[, stdin_pipe])."""
    out = {}
    for k, v in procs.items():
        out[int(k[1:])] = {"ppid": v[0], "cmd": v[1], "cpu": 0, "stdin_pipe": v[2] if len(v) > 2 else None}
    return out


class TFns(unittest.TestCase):
    def test_knob(self):
        self.assertEqual(S.pipe_hang_s({}), 30.0)
        for v in ("0", "off", "false", "no"):
            self.assertEqual(S.pipe_hang_s({S.ENV_PIPE_HANG: v}), 0.0)
        self.assertEqual(S.pipe_hang_s({S.ENV_PIPE_HANG: "5"}), 5.0)
        self.assertEqual(S.pipe_hang_s({S.ENV_PIPE_HANG: "x"}), 30.0)

    def test_only_filter_left(self):
        t = tab(p10=(1, "/bin/bash"), p11=(10, "/usr/bin/tail -20"))
        self.assertEqual(set(S.stuck_filters(10, {10}, t)), {11})

    def test_producer_alive(self):
        t = tab(p10=(1, "bash"), p11=(10, "tail -20"), p12=(10, "sleep 9"))
        self.assertIsNone(S.stuck_filters(10, {10}, t))

    def test_subshell_skipped(self):   # ( a | tail ) — 사이 셸은 건너뛰고 거르개만 끝낸다
        t = tab(p10=(1, "bash"), p11=(10, "bash"), p12=(11, "tail -3"), p13=(11, "grep x"))
        self.assertEqual(set(S.stuck_filters(10, {10}, t)), {12, 13})

    def test_stdin_not_pipe(self):     # tail -f 파일처럼 stdin 이 파이프가 아니면 손대지 않는다(Linux 에서 알 때)
        t = tab(p10=(1, "bash"), p11=(10, "tail -f log", False))
        self.assertIsNone(S.stuck_filters(10, {10}, t))

    def test_before_excluded(self):    # 앞 명령이 남긴 자식(백그라운드 서버 등)은 보지 않는다
        t = tab(p10=(1, "bash"), p11=(10, "tail -20"))
        self.assertIsNone(S.stuck_filters(10, {10, 11}, t))
        t = tab(p10=(1, "bash"), p11=(10, "tail -20"), p12=(10, "python3 server.py"))
        self.assertEqual(set(S.stuck_filters(10, {10, 12}, t)), {11})

    def test_reparented_daemon_in_group(self):   # setsid 하지 않은 데몬(부모 1)은 셸 아래가 아니라 보지 않는다
        t = tab(p10=(1, "bash"), p11=(10, "tail -20"), p20=(1, "mailman master"))
        self.assertEqual(set(S.stuck_filters(10, {10}, t)), {11})

    def test_none(self):
        self.assertIsNone(S.stuck_filters(10, {10}, None))
        self.assertIsNone(S.stuck_filters(10, {10}, tab(p10=(1, "bash"))))


class TLinuxProc(unittest.TestCase):
    """Linux /proc 길(TB 그릇 안): note 의 꼴 — bash 135 아래 tail 686(stdin 파이프), mailman master 688(부모 1, 같은 묶음이면)."""
    STAT = {"135": "135 (bash) S 120 135 135 0 -1 4194560 900 0 0 0 40 12 0 0 20 0 1 0 100 0 0",
            "686": "686 (tail) S 135 135 135 0 -1 4194304 100 0 0 0 5 3 0 0 20 0 1 0 200 0 0",
            "688": "688 (mailman (master)) S 1 135 135 0 -1 4194368 50 0 0 0 70 9 0 0 20 0 1 0 210 0 0",
            "700": "700 (other) S 1 700 700 0 -1 0 0 0 0 0 1 1 0 0 20 0 1 0 1 0 0",
            "701": "701 (dead) Z 135 135 135 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 1 0 0"}
    CMD = {"135": b"bash\0--noprofile\0--norc\0", "686": b"tail\0-20\0", "688": b"/usr/bin/python3\0/usr/bin/mailman\0start\0",
           "700": b"x\0", "701": b""}
    FD0 = {"135": "pipe:[1]", "686": "pipe:[77]", "688": "/dev/null"}

    def test_parse(self):
        import builtins
        import io
        real_open, real_isdir = builtins.open, os.path.isdir

        def fopen(path, mode="r", *a, **k):
            parts = str(path).split("/")
            if str(path).startswith("/proc/") and len(parts) == 4 and parts[2] in self.STAT:
                return io.BytesIO(self.STAT[parts[2]].encode() if parts[3] == "stat" else self.CMD[parts[2]])
            return real_open(path, mode, *a, **k)

        def readlink(path):
            pid = str(path).split("/")[2]
            if pid not in self.FD0:
                raise FileNotFoundError(path)
            return self.FD0[pid]
        with mock.patch.object(osdep, "IS_WIN", False), \
                mock.patch.object(osdep.os.path, "isdir", lambda p: True if p == "/proc/self" else real_isdir(p)), \
                mock.patch.object(osdep.os, "listdir", lambda p: list(self.STAT) + ["self", "stat"] if p == "/proc" else []), \
                mock.patch.object(osdep.os, "readlink", readlink), mock.patch("builtins.open", fopen):
            t = osdep.proc_table(135)
        self.assertEqual(set(t), {135, 686, 688})                     # 다른 묶음 · 좀비는 빠진다
        self.assertEqual(t[686], {"ppid": 135, "cmd": "tail -20", "cpu": 8, "stdin_pipe": True})
        self.assertEqual((t[688]["ppid"], t[688]["cpu"], t[688]["stdin_pipe"]), (1, 79, False))
        self.assertEqual(set(S.stuck_filters(135, {135}, t)), {686})   # 부모 1 인 데몬은 셸 아래가 아니다


class TDesc(unittest.TestCase):
    def bg(self):
        return T.definitions(["run_shell"])[0]["function"]["parameters"]["properties"]["background"]["description"]

    def test_on_off(self):
        with mock.patch.dict(os.environ, {S.ENV_PIPE_HANG: "0"}):
            self.assertEqual(self.bg(), T.BG_DESC)
        with mock.patch.dict(os.environ):
            os.environ.pop(S.ENV_PIPE_HANG, None)
            self.assertEqual(self.bg(), T.BG_DESC_181)
            self.assertEqual(PL.missing("", T.definitions(["run_shell"]))["descs"], [])   # 영어 표에 있다


@unittest.skipIf(osdep.IS_WIN, "POSIX 만")
class TShell(unittest.TestCase):
    def setUp(self):
        self.wd = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.wd, ignore_errors=True))
        if osdep.proc_table(os.getpgrp()) is None:
            self.skipTest("이 플랫폼은 프로세스 표를 못 읽는다")

    def shell(self, env):
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        sh = S.Shell(self.wd)
        self.addCleanup(sh.close)
        return sh

    def kill_daemon(self):
        f = self.wd / "sub" / "dpid"
        if f.exists():
            try:
                os.kill(int(f.read_text()), signal.SIGKILL)
                return True
            except ProcessLookupError:
                return False
        return None

    def test_daemon_holds_pipe(self):
        sh = self.shell({S.ENV_PIPE_HANG: "1"})
        (self.wd / "sub").mkdir()
        self.assertEqual(sh.run("cd sub && X=1", 10)[0], 0)
        self.addCleanup(self.kill_daemon)
        t = time.monotonic()
        rc, out, note = sh.run(DAEMON.format(py=sys.executable) + "; echo after", 60)
        took = time.monotonic() - t
        self.assertLess(took, 15)                                      # 상한(60)까지 묶이지 않는다
        self.assertEqual(rc, 0)
        self.assertIn("after", out)                                    # 뒤 명령은 그대로 돈다
        self.assertIn("파이프 묶임", note)
        self.assertEqual([h["cmds"] for h in sh.pipe_hangs], [["tail"]])
        self.assertTrue(self.kill_daemon())                             # 데몬은 살려 두었다
        rc, out, _ = sh.run("pwd; echo $X", 10)                        # 셸을 다시 띄우지 않았다(cd · 변수 그대로)
        self.assertEqual(out.split(), [str(self.wd / "sub"), "1"])
        self.assertEqual(sh.restarts, 0)

    def test_tool_note_and_event(self):
        env = T.ToolEnv(self.wd)
        self.addCleanup(lambda: T.close_env(env))
        (self.wd / "sub").mkdir()
        self.addCleanup(self.kill_daemon)
        with mock.patch.dict(os.environ, {S.ENV_PIPE_HANG: "1"}):
            ok, res = T.execute(env, "run_shell", {"command": "cd sub && " + DAEMON.format(py=sys.executable), "timeout_s": 60})
        self.assertTrue(res.startswith("[exit "), res[:80])
        self.assertIn("파이프 묶임", res.split("\n", 1)[0])
        ev = [n for n in env.component_notes if n["name"] == "pipe_hang"]
        self.assertEqual([(e["trigger"], e["action"], e["detail"]["first"]) for e in ev], [("silent_pipe", "stop", "tail")])

    def test_knob_off_old_timeout(self):
        sh = self.shell({S.ENV_PIPE_HANG: "0"})
        (self.wd / "sub").mkdir()
        sh.run("cd sub", 10)
        self.addCleanup(self.kill_daemon)
        rc, out, note = sh.run(DAEMON.format(py=sys.executable), 4)
        self.assertIsNone(rc)
        self.assertIn("시간 초과", note)
        self.assertEqual(sh.pipe_hangs, [])

    def test_live_producer_untouched(self):
        sh = self.shell({S.ENV_PIPE_HANG: "1"})
        rc, out, note = sh.run("sleep 6 | cat; echo ok", 30)
        self.assertEqual((rc, out, note), (0, "ok\n", ""))

    def test_busy_filter_untouched(self):   # 쓰는 쪽이 끝난 뒤 CPU 를 쓰며 도는 거르개(정렬 · 셈)는 끝내지 않는다
        sh = self.shell({S.ENV_PIPE_HANG: "1"})
        rc, out, note = sh.run("echo x | awk '{for(i=0;i<200000000;i++)s+=i; print s}'", 120)
        self.assertEqual((rc, note), (0, ""))
        self.assertTrue(out.strip().isdigit())

    def test_background_child_of_earlier_command(self):
        sh = self.shell({S.ENV_PIPE_HANG: "1"})
        (self.wd / "sub").mkdir()
        sh.run("cd sub; sleep 25 >/dev/null 2>&1 &", 10)
        self.addCleanup(self.kill_daemon)
        rc, out, note = sh.run(DAEMON.format(py=sys.executable), 60)
        self.assertIn("파이프 묶임", note)


if __name__ == "__main__":
    unittest.main()
