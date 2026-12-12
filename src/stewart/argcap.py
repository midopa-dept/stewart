"""판 177 C: 큰 인자 상한(STEWART_ARG_CAP, 글자 수, 기본 0 = 끔).

E2 에서 2,000자 넘는 인자가 도구 걸음 생성의 약 22% 였고(P-D0 10%), 같은 경로 통째 다시 쓰기가 30번 있었다(P-D0 0번).
- run_shell 명령이 상한을 넘으면 돌리지 않고 "파일에 두고 실행, 고칠 때는 edit_file" 알림을 돌려준다.
  같은 명령(해시)이 다시 오면 돌린다(pass). 되돌림은 차례당 TURN_MAX 번까지(넘으면 pass).
- write_file 이 이 실행에서 이미 쓴(쓰기 · 고치기) 경로를 줄 SIM 넘게 같은 내용으로 통째 다시 쓰면, 쓰기는 하고
  결과 끝에 "다음에는 edit_file 로 바뀐 곳만"을 붙인다(차례당 경로마다 한 번).
chat · engine.run 두 길이 같은 객체를 쓴다. 끔이면 아무것도 하지 않는다(사건도 없음).
"""

from __future__ import annotations

import difflib
import hashlib
import os
from pathlib import Path

ENV = "STEWART_ARG_CAP"
TURN_MAX = 2
SIM = 0.7
READ_MAX = 1_000_000   # 앞 내용 비교는 이만큼까지만 읽는다
WRITES = ("write_file", "edit_file", "multi_edit")

NOTE = {
    "ko": ("[엔진] 명령이 {n}자로 길어 돌리지 않았다(상한 {cap}자). 이 스크립트를 write_file 로 파일에 두고 실행하라. "
           "고칠 때는 edit_file 로 바뀐 곳만 고친다. 꼭 이대로 돌려야 하면 같은 명령을 한 번 더 보내라."),
    "en": ("[engine] The command was not run: it is {n} characters long (cap {cap}). Put this script in a file with write_file "
           "and run the file. To change it later, use edit_file on the changed lines only. If it must run as is, send the same "
           "command again."),
}
HINT = {
    "ko": "\n[엔진] 이미 쓴 파일을 거의 같은 내용으로 통째 다시 썼다(같은 줄 {pct}%). 다음에는 edit_file 로 바뀐 곳만 고쳐라.",
    "en": "\n[engine] You rewrote a file you already wrote with mostly the same content ({pct}% same lines). "
          "Next time use edit_file on the changed lines only.",
}


def cap_from_env(env=None) -> int:
    v = str((os.environ if env is None else env).get(ENV, "")).strip()
    return int(v) if v.isdigit() else 0


def same_lines(old: str, new: str) -> float:
    a, b = old.splitlines(), new.splitlines()
    if not a or not b:
        return 0.0
    m = sum(x.size for x in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return m / max(len(a), len(b))


class ArgCap:
    def __init__(self, cap: int, workdir, lang: str = "ko"):
        self.cap = max(0, int(cap or 0))
        self.wd = Path(workdir)
        self.lang = "en" if lang == "en" else "ko"
        self.seen: set[str] = set()
        self.written: set[str] = set()
        self.hinted: set[str] = set()
        self.turn_n = 0
        self.counts = {"return": 0, "pass": 0, "hint": 0}

    @property
    def on(self) -> bool:
        return self.cap > 0

    def new_turn(self) -> None:
        self.turn_n = 0
        self.hinted = set()

    def _path(self, p) -> str | None:
        if not isinstance(p, str) or not p:
            return None
        q = Path(p).expanduser()
        return str((q if q.is_absolute() else self.wd / q).resolve())

    def shell(self, command: str) -> tuple[str | None, dict | None]:
        """돌리지 않고 돌려줄 알림(없으면 None)과 사건 내용."""
        if not self.on or not isinstance(command, str) or len(command) <= self.cap:
            return None, None
        h = hashlib.sha256(command.encode("utf-8", "replace")).hexdigest()
        info = {"tool": "run_shell", "chars": len(command), "cap": self.cap}
        if h in self.seen or self.turn_n >= TURN_MAX:
            self.counts["pass"] += 1
            return None, {**info, "action": "pass", "why": "repeat" if h in self.seen else "turn_max"}
        self.seen.add(h)
        self.turn_n += 1
        self.counts["return"] += 1
        return NOTE[self.lang].format(n=len(command), cap=self.cap), {**info, "action": "return"}

    def before(self, name: str, args: dict) -> str | None:
        """write_file 이 이미 쓴 경로를 다시 쓰기 직전의 내용(비교용). 아니면 None."""
        if not self.on or name != "write_file":
            return None
        p = self._path(args.get("path"))
        if p is None or p not in self.written or p in self.hinted:
            return None
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                return fh.read(READ_MAX)
        except OSError:
            return None

    def after(self, name: str, args: dict, ok: bool, old: str | None) -> tuple[str | None, dict | None]:
        """쓰기 뒤: 쓴 경로를 적고, 통째 다시 쓰기면 결과에 붙일 알림과 사건 내용."""
        if not self.on or not ok or name not in WRITES:
            return None, None
        p = self._path(args.get("path"))
        if p is None:
            return None, None
        self.written.add(p)
        if name != "write_file" or old is None:
            return None, None
        new = args.get("content")
        r = same_lines(old, new if isinstance(new, str) else "")
        if r < SIM:
            return None, None
        self.hinted.add(p)
        self.counts["hint"] += 1
        pct = int(r * 100)
        return HINT[self.lang].format(pct=pct), {"tool": "write_file", "chars": len(new or ""), "cap": self.cap,
                                                 "action": "hint", "same_pct": pct}

    def summary(self) -> dict | None:
        return dict(self.counts, cap=self.cap) if self.on else None
