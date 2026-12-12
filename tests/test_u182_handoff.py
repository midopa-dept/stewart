"""판 182 ②: 셸 시간 초과 때 명령과 셸을 죽이지 않고 백그라운드 작업으로 넘긴다(STEWART_SHELL_HANDOFF, 기본 켬, POSIX).

P-E11 과제 15(crack-7z-hash): 모델이 `john … | tail -20` 에 timeout_s 300 을 주었고 셸이 300초에 john 을 죽였다. E9 는 600 을 주어 458초에
답을 냈다. 넘기면 계산은 이어 돈다. 결과 첫 줄은 완료로 오해할 수 없게 "[아직 끝나지 않음 — bgN …" 으로 시작한다
(내부 설계 덧붙임).
"""

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from stewart import osdep, shell as S, tools as T
from tests.u179_harness import kinds, run, tc


def wait(pred, secs=10.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.1)
    return False


@unittest.skipIf(osdep.IS_WIN, "POSIX 만")
class TShell(unittest.TestCase):
    def setUp(self):
        self.wd = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.wd, ignore_errors=True))
        p = mock.patch.dict(os.environ, {S.ENV_PIPE_HANG: "0"})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop(S.ENV_HANDOFF, None)
        self.sh = S.Shell(self.wd, logdir=self.wd / "logs")
        self.addCleanup(self.sh.close)

    def test_handoff_keeps_running_and_exit_code(self):
        (self.wd / "sub").mkdir()
        self.sh.run("cd sub; export X=1", 10)
        t = time.monotonic()
        rc, out, note = self.sh.run("echo start; sleep 2; echo done; exit 7", 1)
        self.assertLess(time.monotonic() - t, 2.5)
        self.assertIsNone(rc)
        self.assertEqual(out, "start\n")
        self.assertIn("백그라운드 작업 bg1 로 넘겼다", note)
        self.assertEqual(self.sh.handed_off["id"], "bg1")
        self.assertTrue(self.sh.bg_status("bg1")["running"])
        rc, out, _ = self.sh.run("pwd; echo $X", 10)                       # 새 셸 · 직전 cd · export
        self.assertEqual((rc, out.split()), (0, [str(self.wd / "sub"), "1"]))
        self.assertEqual((self.sh.handoffs, self.sh.restarts), (1, 0))
        self.assertIsNone(self.sh.handed_off)
        self.assertTrue(wait(lambda: not self.sh.bg_status("bg1")["running"]))
        st = self.sh.bg_status("bg1")
        self.assertEqual((st["exit"], st["handoff"]), (7, True))
        self.assertEqual(Path(st["log"]).read_text(), "start\ndone\n")   # 표지 줄은 적지 않는다

    def test_streaming_output_grows(self):
        self.sh.run("for i in 1 2 3 4; do echo line$i; sleep 0.5; done", 0.7)
        log = Path(self.sh.bg_status("bg1")["log"])
        self.assertTrue(wait(lambda: "line4" in log.read_text()))
        self.assertEqual(log.read_text().split(), ["line1", "line2", "line3", "line4"])

    def test_kill_and_close(self):
        self.sh.run(f"echo $$ > {self.wd}/pid; sleep 30", 0.5)
        self.assertTrue(self.sh.bg_kill("bg1"))
        pid = int((self.wd / "pid").read_text())
        self.assertTrue(wait(lambda: not osdep.pid_alive(pid)))
        self.sh.run("sleep 30", 0.5)
        jobs = self.sh.close()
        self.assertEqual([j["id"] for j in jobs if j.get("cleaned_up")], ["bg2"])

    def test_close_kills_children_left_after_shell_ended(self):   # 넘긴 셸이 먼저 끝나 그 명령의 자식만 남아도 닫을 때 끝낸다
        self.sh.run(f"(sleep 30 & echo $! > {self.wd}/child); sleep 1", 0.4)
        self.assertTrue(wait(lambda: not self.sh.bg_status("bg1")["running"]))   # 셸 · 명령은 끝났다
        pid = int((self.wd / "child").read_text())
        self.assertTrue(osdep.pid_alive(pid))
        jobs = self.sh.close()
        self.assertTrue(wait(lambda: not osdep.pid_alive(pid)))
        self.assertTrue(jobs[0]["cleaned_up"])

    def test_unattended_keeps_earlier_server(self):   # 무인(keep_detached): 앞 명령이 띄운 서버는 넘긴 뒤 닫을 때도 산다(판 177 과 같이)
        from tests.test_u177_keep_background import free_port, server_cmd, up
        self.sh.keep_detached = True
        port = free_port()
        self.sh.run(server_cmd(port), 30)
        self.assertTrue(up(port))
        srv = list(self.sh.detached)
        self.addCleanup(lambda: osdep.kill_pids(srv))
        self.sh.run(f"sleep 30 & echo $! > {self.wd}/child; sleep 30", 0.5)
        self.assertTrue(up(port, 2))
        child = int((self.wd / "child").read_text())
        self.sh.close()
        self.assertTrue(wait(lambda: not osdep.pid_alive(child)))       # 그 명령이 띄운 것은 끝냄
        self.assertTrue(up(port, 2), "앞서 띄운 서버는 산다")
        self.assertEqual(sorted(x["pid"] for x in self.sh.left_running), sorted(srv))

    def test_table_full_falls_back(self):
        for _ in range(S.BG_MAX):
            self.sh.bg_start("sleep 30")
        rc, out, note = self.sh.run("sleep 30", 0.5)
        self.assertIsNone(rc)
        self.assertTrue(note.startswith("시간 초과 0.5초 — 그 명령과 셸을 끝내고"))
        self.assertTrue(note.endswith(S.HANDOFF_FULL))
        self.assertEqual((self.sh.handoffs, self.sh.restarts), (0, 1))

    def test_knob_off_old_note(self):
        with mock.patch.dict(os.environ, {S.ENV_HANDOFF: "0"}):
            rc, out, note = self.sh.run("sleep 30", 0.5)
        self.assertEqual(note, "시간 초과 0.5초 — 그 명령과 셸을 끝내고 새 셸을 띄움(cd·export 는 직전 상태로, 내보내지 않은 변수·함수는 사라짐)")
        self.assertEqual(self.sh.bg, {})

    def test_tool_head_first_line(self):
        env = T.ToolEnv(self.wd)
        self.addCleanup(lambda: T.close_env(env))
        with mock.patch.dict(os.environ, {S.ENV_PIPE_HANG: "0"}):
            ok, res = T.execute(env, "run_shell", {"command": "echo partial; sleep 30", "timeout_s": 1})
        first = res.split("\n", 1)[0]
        self.assertTrue(ok)
        self.assertTrue(first.startswith("[아직 끝나지 않음 — bg1 에서 계속 돈다]"), first)
        self.assertIn("shell_output(id='bg1')", first)
        self.assertIn("shell_kill(id='bg1')", first)
        self.assertIn("partial", res)
        self.assertNotIn("[exit", first)
        ev = [n for n in env.component_notes if n["name"] == "shell_handoff"]
        self.assertEqual([(e["trigger"], e["action"]) for e in ev], [("timeout", "return_to_model")])
        ok, res = T.execute(env, "shell_output", {"id": "bg1"})
        self.assertIn("[bg1 도는 중", res)


LONG = "echo cracking; sleep 4; echo FOUND 1998"


@unittest.skipIf(osdep.IS_WIN, "POSIX 만")
class TChat(unittest.TestCase):
    ENV = {"STEWART_AUTO_GATE": "0", S.ENV_PIPE_HANG: "0"}

    def test_model_moves_on_without_waiting(self):   # 메인 조건: 다음 걸음에 기다리지 않고 끝내는 꼴 — 첫 줄이 완료로 읽히면 안 된다
        s = [{"role": "assistant", "content": None, "tool_calls": [tc(1, "run_shell", {"command": LONG + " > found.txt", "timeout_s": 1})]},
             {"role": "assistant", "content": "Done."}, {"role": "assistant", "content": "Done."}]
        t = time.monotonic()
        r = run(s, "Crack it.", env=self.ENV)
        res = [m["content"] for m in r["messages"] if m.get("role") == "tool"][0]
        self.assertTrue(res.startswith("[아직 끝나지 않음 — bg1 에서 계속 돈다]"), res[:80])
        self.assertFalse(res.startswith("[exit"))
        self.assertLess(time.monotonic() - t, 4)                 # 차례가 넘긴 작업을 기다리지 않았다
        self.assertNotIn("FOUND", r["wd"].get("found.txt", ""))  # 끝날 때 아직 돌고 있었다(실행 끝에 정리됨)

    def test_waits_with_shell_output(self):   # 15 꼴: 넘긴 작업을 기다려 답을 읽는다 — 연속 오류 · reflect 를 타지 않는다
        s = [{"role": "assistant", "content": None, "tool_calls": [tc(1, "run_shell", {"command": LONG, "timeout_s": 1})]},
             {"role": "assistant", "content": None, "tool_calls": [tc(2, "run_shell", {"command": "sleep 5", "timeout_s": 20})]},
             {"role": "assistant", "content": None, "tool_calls": [tc(3, "shell_output", {"id": "bg1"})]},
             {"role": "assistant", "content": "The password is 1998."}, {"role": "assistant", "content": "Done."}]
        r = run(s, "Crack it.", env=self.ENV)
        tools = [m["content"] for m in r["messages"] if m.get("role") == "tool"]
        self.assertIn("끝남 exit 0", tools[2])
        self.assertIn("FOUND 1998", tools[2])
        self.assertEqual(kinds(r, "reflect_start"), [])


if __name__ == "__main__":
    unittest.main()
