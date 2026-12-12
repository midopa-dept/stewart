"""셸: 실행(세션)마다 오래 사는 셸 하나(상태 유지) + 백그라운드 작업.

- 어떤 셸인지는 osdep.shell_spec 이 정한다(POSIX 는 /bin/bash, Windows 는 동봉한 busybox-w32 의 sh, 설정으로 바꿈).
  프로세스 묶음·파이프 읽기의 플랫폼 차이도 osdep 에 있다.

- 셸을 띄우는 곳은 spawn() 하나다. 나중에 셸 격리가 이 함수만 감싸면 된다(지금은 없음).
- 상태 유지: 명령을 `{ 명령\n} < /dev/null` 로 감싸 그 셸 안에서 돌린다 → cd·export·변수가 다음 호출에 남는다.
  끝은 무작위 경계 표지(명령마다 번호) 한 줄로 알고, 그 줄에 종료 코드와 PWD 를 싣는다. 끝날 때마다 export -p 를 상태 파일에 남긴다.
- 시간 초과: 그 셸의 프로세스 묶음(그 명령과 자식들)을 SIGKILL 하고, 직전 상태(PWD·export 한 변수)로 새 셸을 띄운다.
  (샌드박스에서 프로세스 목록을 못 봐 명령의 자식만 골라 죽일 수 없다. 내보내지 않은 변수·함수·alias 는 새 셸에서 사라진다.)
- 명령이 exit 하면 셸이 끝난다 → 같은 방식으로 새 셸을 띄운다.
- 문법 오류(닫히지 않은 따옴표 등)는 보내기 전에 bash -n 으로 걸러 셸이 다음 입력을 삼키지 않게 한다.
- 백그라운드: 따로 띄운 bash(spawn)로 돌리고 출력은 기록 파일로. 동시 상한 BG_MAX. 실행 끝에 close() 가 모두 정리한다.
"""

from __future__ import annotations

import atexit
import os
import re
import secrets
import shlex
import subprocess
import tempfile
import threading
import time
import weakref
from pathlib import Path

from . import osdep

UNKNOWN_CWD = "//?/stewart-unknown-cwd"   # Windows 에서 셸 위치를 알 수 없을 때(어느 작업 폴더 안도 아니다 → 묻는다)
BASH = osdep.POSIX_BASH     # 옛 이름(POSIX 기본 셸). 실제로 쓰는 셸은 osdep.shell_spec()


def own_venv() -> str | None:
    """stewart 자신이 도는 가상 환경(uv run·venv 로 띄웠을 때). 시스템 파이썬이면 None."""
    import sys
    return os.path.realpath(sys.prefix) if sys.prefix != getattr(sys, "base_prefix", sys.prefix) else None


HIDDEN_ENV: set = {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
                   "OPENROUTER_API_KEY", "EXAONE_API_KEY", "FRIENDLI_TOKEN", "MISTRAL_API_KEY", "GROQ_API_KEY",
                   "DEEPSEEK_API_KEY", "TOGETHER_API_KEY", "XAI_API_KEY"}   # 모델의 셸에 넘기지 않는 키 변수(판 69 — 백엔드 api_key_env 도 여기에)


def hide_env(name: str | None) -> None:
    """백엔드 키 변수 이름을 모델 셸 환경에서 빼게 적는다(모델이 친 env 로 키를 보지 못하게)."""
    if name:
        HIDDEN_ENV.add(name)


def tool_env(base: dict | None = None) -> dict:
    """모델의 셸·확인 명령에 넘길 환경: stewart 자신의 가상 환경과 stewart 설정이 새지 않게 뺀다.
    - PATH 에서 stewart 가상 환경의 bin 을 뺀다. VIRTUAL_ENV 가 그 가상 환경이면 지운다(사용자가 따로 켠 다른 venv 는 그대로).
    - uv run 이 넣는 UV_RUN_RECURSION_DEPTH, stewart 자신의 설정 변수(STEWART_*: 백엔드 파일·키 이름 등)를 뺀다.
    - 값에 stewart 가상 환경이나 stewart 설치 폴더 경로가 든 변수도 뺀다(모델이 셸에서 stewart 위치를 알지 못하게)."""
    env = dict(os.environ if base is None else base)
    own = own_venv()
    pkg_root = os.path.realpath(str(Path(__file__).resolve().parents[2]))
    hide = [x for x in (own, pkg_root) if x]
    if own:
        bins = {os.path.join(own, "bin"), os.path.join(own, "Scripts")}
        parts = [p for p in env.get("PATH", "").split(os.pathsep) if p and os.path.realpath(p) not in bins]
        env["PATH"] = os.pathsep.join(parts)
        ve = env.get("VIRTUAL_ENV")
        if ve and os.path.realpath(ve) == own:
            env.pop("VIRTUAL_ENV", None)
            env.pop("VIRTUAL_ENV_PROMPT", None)
    env.pop("UV_RUN_RECURSION_DEPTH", None)
    for k in list(env):
        if k == "PATH":
            continue
        if k in HIDDEN_ENV or k.startswith("STEWART_") or any(h and h in env[k] for h in hide):
            env.pop(k)
    if osdep.IS_WIN and not env.get("HOME"):
        # WIN-HOME(VM 11-10): busybox-w32 는 HOME 을 채우지 않아 ~ 가 비었다. 경계 판정(파이썬 expanduser = USERPROFILE)과
        # 같은 자리를 가리키게 C:/… 꼴로 넣는다.
        env["HOME"] = osdep.sh_path(os.path.expanduser("~"))
    return env


HEREDOC_HINT = ("\n→ heredoc 끝 표지 줄이 없다(또는 들여쓰기·공백이 붙었다). 끝 표지는 줄 맨 앞에 그 낱말만 둔다. "
                "긴 코드는 명령에 넣지 말고 write_file 로 파일을 쓴 뒤 실행하라.")
INTERPRETERS = ("python3", "python", "node", "ruby", "perl", "bash", "sh")


_HEREDOC = re.compile(r"(?<![<\\])<<(-?)[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")


def open_heredoc(command: str) -> str | None:
    """끝 표지 줄이 뒤에 없는 heredoc 의 표지 낱말(없으면 None). 따옴표 안의 << 는 대충 거른다(줄에서 앞 따옴표 수가 홀수면 건너뜀)."""
    lines = command.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        pending = []
        for m in _HEREDOC.finditer(line):
            before = line[:m.start()]
            if before.count("'") % 2 or before.count('"') % 2 or "<<<" in line[max(0, m.start() - 1):m.end()]:
                continue
            pending.append((m.group(1) == "-", m.group(3)))
        i += 1
        for dash, word in pending:   # 한 줄에 여럿이면 차례로 본문이 이어진다
            while i < len(lines) and (lines[i].lstrip("\t") if dash else lines[i]) != word:
                i += 1
            if i >= len(lines):
                return word
            i += 1
    return None


def interp_hint(command: str) -> str:
    """`python3` 한 줄 뒤에 코드를 바로 붙인 꼴(대화형 입력을 기대함)이면 고칠 꼴을 알려 준다."""
    first = command.lstrip().split("\n", 1)[0].strip()
    if first in INTERPRETERS and "\n" in command.strip():
        return (f"\n→ `{first}` 한 줄 뒤의 줄은 {first} 가 아니라 셸이 읽는다. 코드는 `{first} - <<'EOF'` … `EOF`(heredoc), "
                f"`{first} -c '…'`, 또는 write_file 로 파일을 쓴 뒤 `{first} 파일` 로 실행하라.")
    return ""


OUT_KEEP = 5_000_000      # 명령 하나의 출력을 메모리에 이만큼까지 모은다(넘으면 가운데를 버린다)
BG_MAX = 4
_LIVE: "weakref.WeakSet[Shell]" = weakref.WeakSet()

# 판 181: 파이프 묶임 — `서버 start 2>&1 | tail -20` 에서 데몬으로 떨어져 나간 자식이 파이프 쓰기 끝을 쥐면 tail 이 EOF 를 못 받아
# 명령이 상한(600초)까지 돌아오지 않았다(개발 과제에서 관찰). 출력 없이 STEWART_PIPE_HANG 초가 지나면 이 명령에서 생긴
# 셸 자식을 본다: 남은 것이 파이프를 읽는 거르개(tail · grep 등)뿐이고(그 사이 셸은 건너뜀) CPU 도 늘지 않으면, 쓰는 쪽은 이미 끝났는데
# 바깥(데몬)이 파이프를 쥔 것이다 — 그 거르개만 끝내 명령을 돌려받고 알림을 붙인다. 데몬은 건드리지 않는다. 0 · off 면 끔(판 180 그대로).
ENV_PIPE_HANG = "STEWART_PIPE_HANG"
PIPE_HANG_DEFAULT = 30.0
HANG_EVERY_S = 2.0      # 의심이 서면 이 간격으로 다시 본다
HANG_CONFIRM_S = 3.0    # 같은 거르개 · 같은 CPU 가 이만큼 이어지면 끝낸다
FILTERS = frozenset(("tail", "head", "grep", "egrep", "fgrep", "rg", "cat", "tac", "sort", "uniq", "wc", "sed", "awk", "gawk", "mawk",
                     "nawk", "tee", "cut", "tr", "less", "more", "column", "jq", "nl", "fold", "rev", "paste", "sponge", "ts",
                     "xargs", "fmt", "expand", "iconv", "strings"))
SHELLS = frozenset(("bash", "sh", "dash", "zsh", "ksh", "mksh", "ash", "busybox"))
PIPE_HANG_NOTE = ("파이프 묶임: 출력 없이 {silent}초 — 남은 것이 파이프를 읽는 {cmds} 뿐이었다. 쓰는 쪽 명령은 끝났는데 데몬으로 떨어져 나간 "
                  "자식이 파이프 쓰기 끝을 쥐고 있어 EOF 가 오지 않는 꼴이다. 그 {cmds} 만 끝냈다(띄운 데몬 · 서버는 그대로 두었다 — "
                  "살았는지는 따로 확인). 거르개가 끝에 내려고 모아 둔 출력은 없다. 서버 · 데몬 시작은 run_shell(background=true) 로 하거나 "
                  "`명령 > 파일 2>&1` 로 출력을 파일에 받은 뒤 그 파일을 읽어라")


def pipe_hang_s(env=None) -> float:
    """판 181: 파이프 묶임을 보기 시작할 무출력 초(0 = 끔). 기본 30, 사람 있는 차례에도 켬."""
    v = str((os.environ if env is None else env).get(ENV_PIPE_HANG, "")).strip().lower()
    if v in ("0", "off", "false", "no"):
        return 0.0
    try:
        x = float(v) if v else PIPE_HANG_DEFAULT
    except ValueError:
        x = PIPE_HANG_DEFAULT
    return max(0.0, x)


ENV_HANDOFF = "STEWART_SHELL_HANDOFF"   # 판 182 ②
HANDOFF_NOTE = ("시간 초과 {t:g}초 — 명령은 끝내지 않고 백그라운드 작업 {bid} 로 넘겼다(계속 돈다). 같은 계산을 다시 띄우지 말고 "
                "이 작업을 기다리거나(shell_output) 끝내라(shell_kill). 새 셸은 cd·export 직전 상태(내보내지 않은 변수·함수는 사라짐)")
HANDOFF_FULL = " (백그라운드 작업이 꽉 차 넘기지 못했다)"


def handoff_on(env=None) -> bool:
    """판 182 ②: 시간 초과 때 셸을 백그라운드 작업으로 넘기나. 기본 켬(사람 있는 차례 포함), 0 · off 면 옛 길(묶음째 끝냄). POSIX 만."""
    if osdep.IS_WIN:
        return False
    v = str((os.environ if env is None else env).get(ENV_HANDOFF, "")).strip().lower()
    return v not in ("0", "off", "false", "no")


def _pump(b: dict, reader, pend: bytes, needle: bytes) -> None:
    """판 182 ②: 넘긴 셸의 출력을 작업 기록 파일로 옮겨 적는다. 끝 표지 줄을 보면 종료 코드를 b["rc"] 에 넣고 그 뒤는 적지 않는다.
    EOF 에서 끝난다(넘길 때 stdin 을 닫아, 명령이 끝나면 셸이 표지를 찍고 스스로 끝난다)."""
    try:
        with open(b["log"], "ab") as f:
            def take(data: bytes) -> bytes:
                i = data.find(needle)
                if i < 0:
                    keep = len(needle) - 1                      # 조각에 걸친 표지를 놓치지 않게 꼬리를 남긴다
                    if len(data) > keep:
                        f.write(data[:len(data) - keep])
                        f.flush()
                        return data[len(data) - keep:]
                    return data
                f.write(data[:i])
                f.flush()
                j = data.find(b"\n", i + len(needle))
                if j < 0:
                    return data[i:]
                rc_s = data[i + len(needle): j].decode("utf-8", "replace").partition(" ")[0]
                b["rc"] = int(rc_s) if rc_s.lstrip("-").isdigit() else None
                b["marker"] = True
                return b""
            pend = take(pend)
            while True:
                chunk = reader.read(5.0)
                if chunk is None:
                    continue
                if not chunk:
                    if pend and not b.get("marker"):
                        f.write(pend)
                    return
                if b.get("marker"):
                    continue
                pend = take(pend + chunk)
    except OSError:
        return


def _base(cmd: str) -> str:
    first = (cmd or "").split(" ", 1)[0]
    return os.path.basename(first).lstrip("-")


def stuck_filters(shell_pid: int, before: set, table: dict | None) -> dict | None:
    """판 181: 이 명령에서 생긴 셸 자식(before 에 없던 것, 부모를 따라 셸에 닿는 것)이 파이프 거르개뿐이면 {pid: 정보}, 아니면 None.
    사이에 낀 셸(서브셸)은 건너뛴다. stdin 이 파이프가 아니라고 확인된 거르개(tail -f 파일 등)가 있으면 None."""
    if not table:
        return None

    def under_shell(pid: int) -> bool:
        seen = set()
        while pid in table and pid not in seen:
            seen.add(pid)
            pp = table[pid]["ppid"]
            if pp == shell_pid:
                return True
            pid = pp
        return False
    live = {p: v for p, v in table.items() if p != shell_pid and p not in before and under_shell(p)}
    filt = {p: v for p, v in live.items() if _base(v["cmd"]) in FILTERS}
    rest = [v for p, v in live.items() if p not in filt]
    if not filt or any(_base(v["cmd"]) not in SHELLS for v in rest):
        return None
    if any(v.get("stdin_pipe") is False for v in filt.values()):
        return None
    return filt


def spawn(argv: list[str], cwd: Path, env: dict | None = None, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
          stderr=subprocess.STDOUT) -> subprocess.Popen:
    """셸 프로세스를 띄우는 유일한 곳. 새 프로세스 묶음으로 띄워 묶음째 끝낼 수 있게 한다
    (POSIX 새 세션, Windows 새 프로세스 그룹 + Job Object — osdep)."""
    p = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=stdin, stdout=stdout, stderr=stderr,
                         **osdep.group_popen_kwargs())
    osdep.attach_group(p)
    SPAWNED.append(p)
    del SPAWNED[:-200]          # 끝난 것은 오래 들고 있지 않는다
    return p


SPAWNED: list = []   # 띄운 셸·백그라운드 작업(강한 참조) — 셸 객체가 버려져도 살아 있는 묶음을 찾을 수 있게(시험 감시, 판 68)


def _killpg(p: subprocess.Popen, hard: bool = True) -> None:
    osdep.kill_group(p, hard)


class Shell:
    def __init__(self, workdir: Path, logdir: Path | None = None):
        self.spec = osdep.shell_spec()     # 못 찾으면 ShellNotFound(임시 파일을 만들기 전에)
        self.workdir = Path(workdir)
        self.cwd = str(self.workdir)
        self.logdir = Path(logdir) if logdir else None
        fd, self.state = tempfile.mkstemp(prefix="stewart-shell-", suffix=".env")   # export -p (작업 폴더 밖, 600)
        os.close(fd)
        self.token = secrets.token_hex(8)
        self.n = 0
        self.proc: subprocess.Popen | None = None
        self.reader: osdep.PipeReader | None = None
        self.restarts = 0
        self.handoffs = 0                  # 판 182 ②: 시간 초과로 백그라운드 작업에 넘긴 수
        self.handed_off: dict | None = None   # 마지막 run 에서 넘긴 작업 {id, log, timeout_s}(도구가 머리 줄로 옮긴다)
        self.bg: dict[str, dict] = {}
        self.bg_n = 0
        self.closed = False
        # 판 177: 무인 차례는 모델이 `nohup … &` 처럼 일부러 띄워 둔 셸 자식을 셸을 끝낼 때 같이 죽이지 않는다.
        # 셸은 새 프로세스 묶음이라 그 자식도 같은 묶음에 든다 — 묶음째 끝내면(옛 길) 서버도 죽었다(kv-store-grpc).
        # 명령이 끝날 때마다 묶음에 남은 셸 아닌 프로세스를 적어 두고(detached), 셸을 끝낼 때는 그것만 빼고 끝낸다.
        self.pipe_hangs: list[dict] = []   # 판 181: 마지막 run 에서 끝낸 파이프 묶임(도구가 사건으로 옮긴다)
        self.keep_detached = False
        self.detached: dict[int, str] = {}
        self.left_running: list[dict] = []
        _LIVE.add(self)

    # ── 오래 사는 셸 ──
    def _start(self) -> None:
        env = tool_env()
        self.proc = spawn([*self.spec.argv, *self.spec.login_args], self.workdir, env=env, stdin=subprocess.PIPE)
        self.reader = osdep.PipeReader(self.proc.stdout)
        q = lambda p: shlex.quote(osdep.sh_path(p))   # noqa: E731
        init = ""
        if os.path.getsize(self.state):
            init += f". {q(self.state)} 2>/dev/null\n"
        init += f"cd {q(self.cwd)} 2>/dev/null || cd {q(self.workdir)}\n"
        self.proc.stdin.write(init.encode())
        self.proc.stdin.flush()

    def _alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _end_shell(self) -> None:
        """셸 묶음을 끝낸다. keep_detached 면 적어 둔 detached 는 빼고(셸 · 지금 명령에서 생긴 것만), 아니면 묶음째."""
        if self.proc is None:
            return
        if self.keep_detached and not osdep.IS_WIN:
            members = osdep.group_members(self.proc.pid)
            if members:
                keep = {pid: cmd for pid, cmd in members.items() if pid in self.detached and pid != self.proc.pid}
                osdep.kill_pids([pid for pid in members if pid not in keep])
                self.left_running = [{"pid": pid, "command": cmd} for pid, cmd in sorted(keep.items())]
                return
        _killpg(self.proc)

    def _note_detached(self) -> None:
        """명령이 끝난 뒤(셸이 쉬는 때) 묶음에 남은 셸 아닌 프로세스 = 모델이 띄워 둔 백그라운드 자식."""
        if not self.keep_detached or self.proc is None or osdep.IS_WIN:
            return
        self.detached = {pid: cmd for pid, cmd in osdep.group_members(self.proc.pid).items() if pid != self.proc.pid}

    def _restart(self) -> None:
        if self.proc is not None:
            self._end_shell()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            try:
                self.proc.stdin.close()      # stdout 은 PipeReader 가 끝에 닿으면 닫는다
            except OSError:
                pass
        self.proc = None
        self.reader = None
        self.restarts += 1

    def syntax_error(self, command: str) -> str | None:
        r = subprocess.run([*self.spec.argv, "-n", "-c", command], capture_output=True, encoding="utf-8",
                           errors="replace", timeout=10, stdin=subprocess.DEVNULL)
        if r.returncode:
            return (r.stderr.strip() or "문법 오류") + interp_hint(command)
        miss = open_heredoc(command)   # 끝 표지 없는 heredoc: bash -n 은 통과(3.2 는 경고도 없음)하지만 오래 사는 셸에선 다음 입력을 삼켜 멈춘다
        if miss:
            return f"heredoc 끝 표지 `{miss}` 줄이 없다" + HEREDOC_HINT
        return None

    def run(self, command: str, timeout_s: float) -> tuple[int | None, str, str]:
        """(종료 코드 | None(시간 초과·셸 끝남), 출력, 알림)"""
        self.pipe_hangs = []
        self.handed_off = None
        if self.closed:   # 닫은 뒤의 run: 새 bash 를 띄우지 않는다(닫힌 상태 파일에서 터지고 bash 가 남던 것, 판 87)
            return None, "", "셸이 이미 닫혔다(세션을 끝내는 중) — 실행하지 않았다"
        if (err := self.syntax_error(command)):
            return 2, err.replace(self.spec.path + ": -c: ", ""), "문법 오류라 보내지 않았다(셸 상태는 그대로)"
        if not self._alive():
            if self.proc is not None:
                self._restart()
            self._start()
        hang_s = pipe_hang_s() if not osdep.IS_WIN else 0.0   # 판 181: 명령을 보내기 전의 묶음(이전 명령이 남긴 자식)을 떠 둔다
        before = None
        if hang_s:
            t0 = osdep.proc_table(self.proc.pid)
            before = set(t0) if t0 is not None else None
        self.n += 1
        mark = f"__STEWART_{self.token}_{self.n}__"
        pwd = '"$(pwd -W 2>/dev/null || pwd)"' if self.spec.kind == "msys" else '"$PWD"'   # msys: C:/… 꼴로
        script = (f"{{ {command}\n}} < /dev/null\n"
                  f"__stw_rc=$?; export -p > {shlex.quote(osdep.sh_path(self.state))} 2>/dev/null; "
                  f"printf '\\n{mark} %d %s\\n' \"$__stw_rc\" {pwd}\n")
        try:
            self.proc.stdin.write(script.encode())
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            self._restart()
            return None, "", "셸에 명령을 보내지 못해 새 셸을 띄웠다. 다시 실행한다."
        reader = self.reader
        buf = bytearray()
        dropped = 0
        deadline = time.monotonic() + timeout_s
        needle = f"\n{mark} ".encode()
        last_out = next_check = time.monotonic()
        suspect: dict | None = None   # {"pids", "cpu", "at"}
        self.pipe_hangs = hangs = []
        while True:
            now = time.monotonic()
            if before is not None and now - last_out >= hang_s and now >= next_check:
                next_check = now + HANG_EVERY_S
                hit = stuck_filters(self.proc.pid, before, osdep.proc_table(self.proc.pid))
                cpu = {p: v.get("cpu") for p, v in (hit or {}).items()}
                if not hit:
                    suspect = None
                elif suspect is None or suspect["cpu"] != cpu:
                    suspect = {"cpu": cpu, "at": now}
                elif now - suspect["at"] >= HANG_CONFIRM_S:
                    osdep.kill_pids(list(hit))
                    hangs.append({"cmds": sorted({_base(v["cmd"]) for v in hit.values()}), "silent_s": round(now - last_out)})
                    suspect = None
            left = deadline - time.monotonic()
            if left <= 0:
                full = ""
                if handoff_on():   # 판 182 ②: 죽이지 않고 백그라운드 작업으로 넘긴다
                    bid = self._handoff(command, bytes(buf), needle, reader, timeout_s)
                    if bid:
                        return None, self._text(buf, dropped), HANDOFF_NOTE.format(t=timeout_s, bid=bid)
                    full = HANDOFF_FULL
                self._restart()
                return None, self._text(buf, dropped), (f"시간 초과 {timeout_s:g}초 — 그 명령과 셸을 끝내고 새 셸을 띄움"
                                                        f"(cd·export 는 직전 상태로, 내보내지 않은 변수·함수는 사라짐)" + full)
            chunk = reader.read(min(left, 0.5))
            if chunk is None:
                continue
            if not chunk:                                   # 셸이 끝남(exit 등)
                rc = self.proc.wait()
                self._restart()
                return rc, self._text(buf, dropped), f"셸이 끝났다(exit {rc}) — 새 셸을 띄움(cd·export 는 직전 상태로)"
            buf += chunk
            last_out = time.monotonic()
            suspect = None
            i = buf.find(needle)
            if i >= 0:
                j = buf.find(b"\n", i + len(needle))
                while j < 0:                                # 표지 줄이 아직 덜 왔다
                    more = reader.read(max(1.0, deadline - time.monotonic()))
                    if not more:
                        break
                    buf += more
                    j = buf.find(b"\n", i + len(needle))
                tail = buf[i + len(needle): j if j >= 0 else len(buf)].decode("utf-8", "replace")
                rc_s, _, pwd = tail.partition(" ")
                if pwd:
                    # WIN-PWD 전제(osdep): busybox-w32 의 $PWD 는 C:/… 꼴. 아니면 위치를 "모름"으로 두어 판정이 묻는 쪽으로 간다
                    self.cwd = pwd if not osdep.IS_WIN or re.match(r"^[A-Za-z]:[/\\]", pwd) else UNKNOWN_CWD
                out = self._text(buf[:i], dropped)
                self._note_detached()
                note = "; ".join(PIPE_HANG_NOTE.format(silent=h["silent_s"], cmds=" · ".join(h["cmds"])) for h in hangs)
                return (int(rc_s) if rc_s.lstrip("-").isdigit() else None), out, note
            if len(buf) > OUT_KEEP:                          # 가운데를 버린다(앞 1MB 는 남김)
                cut = len(buf) - OUT_KEEP
                del buf[1_000_000: 1_000_000 + cut]
                dropped += cut

    @staticmethod
    def _text(b: bytes, dropped: int) -> str:
        s = bytes(b).decode("utf-8", "replace")
        if dropped:
            s = s[:1_000_000] + f"\n…(출력이 너무 커 가운데 {dropped} 바이트를 버림)…\n" + s[1_000_000:]
        return s

    def _handoff(self, command: str, buf: bytes, needle: bytes, reader, timeout_s: float) -> str | None:
        """판 182 ②: 시간 초과한 셸(그 명령 · 자식 묶음)을 백그라운드 작업으로 올린다. 작업 표가 꽉 찼으면 None."""
        running = [k for k, v in self.bg.items() if v["proc"].poll() is None]
        if len(running) >= BG_MAX or self.proc is None:
            return None
        self.bg_n += 1
        bid = f"bg{self.bg_n}"
        d = self.logdir or Path(tempfile.gettempdir())
        d.mkdir(parents=True, exist_ok=True)
        log = d / f"shell-{bid}.log"
        log.write_bytes(b"")
        b = {"proc": self.proc, "command": command, "log": log, "started": time.time(), "cwd": self.cwd, "killed": False,
             "handoff": True, "rc": None, "marker": False, "timeout_s": timeout_s,
             # 무인(keep_detached)이면 앞 명령이 띄워 둔 서버는 닫을 때도 살린다(판 177 과 같이) — 그 밖 묶음 남은 것은 끝낸다
             "keep": dict(self.detached) if self.keep_detached else {}}
        self.bg[bid] = b
        try:
            self.proc.stdin.close()   # 명령 · 표지는 이미 들어갔다 — 명령이 끝나면 셸이 표지를 찍고 스스로 끝난다
        except OSError:
            pass
        threading.Thread(target=_pump, args=(b, reader, buf, needle), name=f"stewart-{bid}", daemon=True).start()
        self.proc = None
        self.reader = None
        self.detached = {}
        self.handoffs += 1
        self.handed_off = {"id": bid, "log": str(log), "timeout_s": timeout_s}
        return bid

    # ── 백그라운드 ──
    def bg_start(self, command: str) -> tuple[str | None, str]:
        running = [k for k, v in self.bg.items() if v["proc"].poll() is None]
        if len(running) >= BG_MAX:
            return None, f"백그라운드 작업은 동시에 {BG_MAX}개까지(돌고 있는 것: {', '.join(running)}). shell_kill 로 끝내거나 기다린다."
        if (err := self.syntax_error(command)):
            return None, f"문법 오류: {err}"
        self.bg_n += 1
        bid = f"bg{self.bg_n}"
        d = self.logdir or Path(tempfile.gettempdir())
        d.mkdir(parents=True, exist_ok=True)
        log = d / f"shell-{bid}.log"
        f = open(log, "wb")
        pre = f". {shlex.quote(osdep.sh_path(self.state))} 2>/dev/null; " if os.path.getsize(self.state) else ""
        p = spawn(self.spec.run_argv(pre + command), Path(self.cwd) if Path(self.cwd).is_dir() else self.workdir,
                  env=tool_env(), stdout=f)
        f.close()
        self.bg[bid] = {"proc": p, "command": command, "log": log, "started": time.time(), "cwd": self.cwd, "killed": False}
        return bid, str(log)

    def bg_status(self, bid: str) -> dict | None:
        b = self.bg.get(bid)
        if not b:
            return None
        rc = b["proc"].poll()
        if b.get("handoff"):   # 판 182 ②: 넘긴 셸은 표지 줄의 종료 코드(셸 자체의 코드가 아니라)
            running = rc is None and not b.get("marker")
            ex = b["rc"] if b.get("marker") else rc
        else:
            running, ex = rc is None, rc
        return {"id": bid, "command": b["command"], "running": running, "exit": ex, "killed": b["killed"],
                "elapsed_s": round(time.time() - b["started"], 1), "log": str(b["log"]),
                **({"handoff": True} if b.get("handoff") else {})}

    def bg_kill(self, bid: str) -> bool:
        b = self.bg.get(bid)
        if not b or b["proc"].poll() is not None:
            return False
        _killpg(b["proc"], hard=False)
        try:
            b["proc"].wait(timeout=2)
        except subprocess.TimeoutExpired:
            _killpg(b["proc"])
            b["proc"].wait(timeout=5)
        b["killed"] = True
        return True

    def close(self) -> list[dict]:
        """남은 백그라운드 작업과 셸을 모두 끝낸다. 백그라운드 작업 기록(정리 전 상태 포함)을 돌려준다."""
        if self.closed:
            return []
        self.closed = True
        out = []
        for bid in list(self.bg):
            b = self.bg[bid]
            was_running = b["proc"].poll() is None
            if b.get("handoff") and not osdep.IS_WIN:   # 판 182 ②: 넘긴 셸 묶음째(셸이 먼저 끝나 자식만 남은 꼴 포함)
                members = osdep.group_members(b["proc"].pid) or {}
                left = [pid for pid in members if pid not in b["keep"]]
                was_running = was_running or bool(left)
                osdep.kill_pids(left)
                self.left_running += [{"pid": pid, "command": cmd} for pid, cmd in sorted(members.items()) if pid in b["keep"]]
                if b["proc"].poll() is None:
                    try:
                        b["proc"].wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                b["killed"] = b["killed"] or was_running
            elif was_running:
                self.bg_kill(bid)
            st = self.bg_status(bid)
            st["cleaned_up"] = was_running
            out.append(st)
        if self.proc is not None:
            self._end_shell()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        try:
            os.unlink(self.state)                      # 우리가 만든 임시 상태 파일(작업 폴더 밖)
        except OSError:
            pass
        return out


@atexit.register
def _close_all() -> None:                              # 엔진이 close 를 못 불렀을 때의 안전망
    for s in list(_LIVE):
        try:
            s.close()
        except Exception:
            pass
