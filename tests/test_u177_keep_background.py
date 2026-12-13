"""판 177 D: 무인 차례는 셸을 거둘 때 모델이 `nohup … &`(또는 `… &`)로 띄워 둔 셸 자식(서버 등)을 같이 죽이지 않는다.

kv-store-grpc(천장 CL-st 10 · E5): `nohup python3 server.py > server.log 2>&1 &` 뒤 확인은 통과했지만, 끝난 뒤 포트가 닫혀 있었다.
오래 사는 셸이 새 프로세스 묶음이라 그 자식도 같은 묶음에 들고, 끝 정리(close) · 시간 초과 다시 띄우기(_restart)가 묶음째 SIGKILL 했다.
- 무인(env.unattended): 명령이 끝날 때 묶음에 남은 셸 아닌 프로세스를 적어 두고, 셸을 끝낼 때 그것은 살려 둔다(left_running 에 남김).
  시간 초과로 다시 띄울 때도 앞서 띄워 둔 것은 살리고, 멈춘 그 명령(과 그 명령에서 생긴 것)만 끝낸다.
- 사람 있는 차례 · STEWART_KEEP_BACKGROUND=0: 옛 길(묶음째 끝냄).
시험 서버는 스스로 30초 뒤 끝나고, 시험이 끝날 때 pid 로도 끈다.
"""

import json
import os
import shutil
import signal
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from stewart import chat as C, engine, osdep, tools as T
from stewart.config import Backend, Profile
from stewart.record import Recorder
from stewart.shell import Shell
from tests.test_cloud import FakeUI
from tests.test_u170_unattended import r

POSIX = not osdep.IS_WIN


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def server_cmd(port: int) -> str:   # 30초 뒤 스스로 끝나는 작은 TCP 서버(상한)
    # 순수 socket bind · listen · accept 되풀이. http.server 는 server_bind 에서 socket.getfqdn(역 이름 풀이)을 부르는데, 셸이 띄운
    # 별도 python3 에는 tests/__init__.py 의 _bind_no_fqdn 패치가 닿지 않는다(CI macOS 러너에서 5초 안에 못 뜸, 공개 CI 12-13).
    py = ("import socket,threading,os;threading.Timer(30,lambda:os._exit(0)).start();"
          "s=socket.socket();s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);"
          f"s.bind(('127.0.0.1',{port}));s.listen(16);print('listening',{port},flush=True);"
          "[c.close() for c in iter(lambda:s.accept()[0],None)]")
    # nohup 은 SIGHUP 만 막아 묶음은 같다. macOS 샌드박스의 nohup 은 "can't detach from console" 로 실패해서 시험은 & 만 쓴다.
    return f"python3 -c \"{py}\" > srv.log 2>&1 &"


def srv_log(d: Path) -> str:   # up() 이 실패하면 시험 서버가 남긴 글(어디서 멈췄는지)을 실패 글에 싣는다
    try:
        return "srv.log: " + ((Path(d) / "srv.log").read_text(encoding="utf-8", errors="replace")[-2000:] or "(비었음)")
    except OSError as e:
        return f"srv.log 없음: {e}"


def up(port: int, wait: float = 10.0) -> bool:
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def down(port: int, wait: float = 3.0) -> bool:
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                time.sleep(0.1)
        except OSError:
            return True
    return False


@unittest.skipUnless(POSIX, "POSIX 프로세스 묶음")
class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.pids: list[int] = []
        self.addCleanup(self._kill)

    def _kill(self):   # 남긴 서버는 시험이 끝날 때 끈다(30초 상한과 별개로)
        for pid in self.pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def shell(self, keep: bool) -> Shell:
        sh = Shell(self.tmp)
        sh.keep_detached = keep
        self.addCleanup(sh.close)
        return sh


class TShell(Base):
    def test_close_keeps_nohup_server(self):
        port = free_port()
        sh = self.shell(True)
        rc, out, note = sh.run(server_cmd(port), 30)
        self.assertEqual(rc, 0, (out, note))
        self.assertTrue(up(port), srv_log(self.tmp))
        self.assertTrue(sh.detached, "띄워 둔 자식을 적어 둠")
        sh.close()
        self.pids += [x["pid"] for x in sh.left_running]
        self.assertTrue(sh.left_running)
        self.assertIn("python", " ".join(x["command"] for x in sh.left_running).lower())
        time.sleep(0.3)
        self.assertTrue(up(port, 2), "셸을 닫은 뒤에도 서버가 산다")

    def test_old_path_kills_group(self):
        port = free_port()
        sh = self.shell(False)
        sh.run(server_cmd(port), 30)
        self.assertTrue(up(port), srv_log(self.tmp))
        pids = list(osdep.group_members(sh.proc.pid))
        self.pids += pids
        sh.close()
        self.assertEqual(sh.left_running, [])
        self.assertTrue(down(port), "옛 길: 묶음째 끝내 서버도 죽는다")

    def test_timeout_restart_keeps_earlier_server_kills_hung(self):   # 옛 시간 초과 길(판 182 ② 끔) — 넘김 꼴은 test_u182_handoff
        p = mock.patch.dict(os.environ, {"STEWART_SHELL_HANDOFF": "0"})
        p.start()
        self.addCleanup(p.stop)
        port = free_port()
        sh = self.shell(True)
        sh.run(server_cmd(port), 30)
        self.assertTrue(up(port), srv_log(self.tmp))
        self.pids += list(sh.detached)
        rc, out, note = sh.run("sleep 30", 1)
        self.assertIsNone(rc)
        self.assertIn("시간 초과", note)
        self.assertTrue(up(port, 2), "시간 초과로 셸을 다시 띄워도 앞서 띄운 서버는 산다")
        self.assertFalse(any("sleep 30" in c for c in osdep.group_members(next(iter(sh.detached))).values()
                             if sh.detached), "멈춘 명령은 끝냈다")
        rc, out, _ = sh.run("echo again", 10)   # 새 셸로 이어 간다
        self.assertEqual((rc, out.strip()), (0, "again"))


class TSession(Base):
    def sess(self, unattended: bool, env: dict):
        e = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0", "STEWART_AUTO_GATE": "0", **env})
        e.start()
        self.addCleanup(e.stop)
        p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["run_shell"], workdir=self.tmp, max_steps=6)
        b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0)
        s = C.ChatSession(p, b, Recorder(self.tmp / "runs", "c"), FakeUI(), stream=False, mode="auto", unattended=unattended)
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        done: list = []

        def close_once():   # 시험이 중간에 실패해도 셸(과 그 묶음)을 닫는다 — 전에는 실패하면 셸이 새어 다음 시험까지 번졌다
            if not done:
                done.append(1)
                s.close()
        self.close_sess = close_once
        self.addCleanup(close_once)
        return s

    def go(self, unattended: bool, env: dict | None = None):
        port = free_port()
        s = self.sess(unattended, env or {})
        with mock.patch.object(C, "chat", side_effect=[r(calls=[("run_shell", {"command": server_cmd(port)})]), r("끝")]):
            s.turn("서버를 띄워 두어라")
        self.assertTrue(up(port), srv_log(self.tmp))
        self.pids += list(getattr(s.env.shell, "detached", {}) or {})
        self.pids += list(osdep.group_members(s.env.shell.proc.pid)) if s.env.shell.proc else []
        self.close_sess()
        ev = [json.loads(x) for x in (s.rec.dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        sc = [e for e in ev if e["kind"] == "shell_cleanup"]
        return port, sc[0] if sc else {}

    def test_unattended_keeps_and_records(self):
        port, sc = self.go(True)
        self.assertTrue(up(port, 2), "무인 차례가 끝난 뒤에도 서버가 산다")
        self.assertIs(sc.get("kept_detached"), True)
        self.assertEqual(len(sc["left_running"]), 1)
        self.assertIn("python", sc["left_running"][0]["command"].lower())

    def test_attended_cleans(self):
        port, sc = self.go(False)
        self.assertTrue(down(port), "사람 있는 chat 은 옛 길(정리)")
        self.assertNotIn("left_running", sc)

    def test_knob_off_old_path(self):
        port, sc = self.go(True, {T.ENV_KEEP_BG: "0"})
        self.assertTrue(down(port), "STEWART_KEEP_BACKGROUND=0 이면 무인도 옛 길")
        self.assertNotIn("left_running", sc)


class TRun(Base):
    def go(self, unattended: bool):
        port = free_port()
        e = mock.patch.dict(os.environ, {"STEWART_REFLECT": "0", "STEWART_ENV_BLOCK": "0"})
        e.start()
        self.addCleanup(e.stop)
        p = Profile(name="t", path=self.tmp / "p.toml", system="s", tools=["run_shell"], workdir=self.tmp, max_steps=6)
        b = Backend("f", "http://127.0.0.1:9/v1", "m", "q", 100000, retries=0)
        rec = Recorder(self.tmp / "runs", "r")
        seen = []

        def f(*a, **k):   # 둘째 요청 때 서버가 떠 있는지 보고, 그 pid 를 정리 목록에 넣는다
            if seen:
                return r("끝")
            seen.append(1)
            return r(calls=[("run_shell", {"command": server_cmd(port)})])
        with mock.patch.object(engine, "chat", side_effect=f), mock.patch.object(engine, "chat_stream", side_effect=f):
            engine.run(p, b, "서버를 띄워 두어라", rec, unattended=unattended)
        ev = [json.loads(x) for x in (rec.dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        sc = [x for x in ev if x["kind"] == "shell_cleanup"][0]
        self.pids += [x["pid"] for x in sc.get("left_running", [])]
        return port, sc

    def test_run_unattended_keeps(self):
        port, sc = self.go(True)
        self.assertTrue(up(port, 2), "run 무인 길도 끝난 뒤 서버가 산다 " + srv_log(self.tmp))
        self.assertEqual(len(sc["left_running"]), 1)

    def test_run_attended_cleans(self):
        port, sc = self.go(False)
        self.assertTrue(down(port), "사람 있는 run 은 옛 길")
        self.assertNotIn("left_running", sc)


if __name__ == "__main__":
    unittest.main()
