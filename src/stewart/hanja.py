"""판 169 가4: 한자 지킴이 — 한국어 답에 섞이는 한자 토큰을 요청의 logit_bias 로 막는다.

- 전역 한 칸(프로필·등급과 무관): backends 표 맨 위 `hanja_guard = "off" | "auto" | "on"`. 기본 off. 환경 변수 STEWART_HANJA_GUARD 가 이긴다.
  - on: 늘 막는다.
  - auto: 이번 차례 문맥(사람 말·도구 결과 — 읽은 파일 포함)에 한자가 AUTO_MIN 자 이상이면 그 차례는 끄고, 없으면 켠다.
    문맥에 없는 한자가 답에 나오면 거의 섞임 사고고, 문맥에 있으면 정당하게 옮겨 적는 것일 수 있다.
    한 번 끈 차례는 끝까지 끈다(걸음마다 바뀌면 한 차례 안에서 결과가 흔들린다). 샘플링 값이라 접두 캐시는 안 깨진다.
- 금지 목록은 모델 어휘마다 다르다: 백엔드 칸 `hanja_ban_file`(토큰 번호 JSON 목록, backends 표 기준 상대 경로 가능).
  목록이 없으면 켜져 있어도 아무것도 싣지 않는다(이유를 state 에 적는다).
  - 목록 만들기(build_ban): 풀어 쓴 글에 CJK 통합 한자(확장 A 포함)가 든 토큰 + 첫 바이트가 E4–E9 인 바이트 조각 토큰.
    한글(EA–ED)·가나(E3)는 건드리지 않는다. 실제 목록은 모델 서버의 /detokenize 로 어휘를 풀어 만든다.
- 요청 몸에는 OpenAI 꼴 logit_bias({"<번호>": -100})로 싣는다(llama.cpp·vLLM 모두 받는 꼴). 백엔드 params 의 logit_bias 와 합친다.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

MODES = ("off", "auto", "on")
ENV = "STEWART_HANJA_GUARD"
AUTO_MIN = 3
BIAS = -100
_HANJA = re.compile(r"[㐀-䶿一-鿿]")
BODY_KEY = "_ban_tokens"   # backend._body 가 꺼내 logit_bias 로 합치는 칸(서버로는 이 이름이 나가지 않는다)


def count(text) -> int:
    return len(_HANJA.findall(text if isinstance(text, str) else json.dumps(text, ensure_ascii=False) if text else ""))


def banned_piece(piece) -> bool:
    """토큰 하나(풀어 쓴 바이트 또는 글)를 막을까."""
    b = piece.encode("utf-8") if isinstance(piece, str) else bytes(piece or b"")
    if not b:
        return False
    if _HANJA.search(b.decode("utf-8", errors="ignore")):
        return True
    try:
        b.decode("utf-8")
        return False
    except UnicodeDecodeError:
        return 0xE4 <= b[0] <= 0xE9   # 한자 세 바이트 꼴의 머리로 시작하는 조각(뒤 바이트는 다음 토큰)


def build_ban(vocab) -> list[int]:
    """vocab: {토큰 번호: 바이트 또는 글} → 막을 번호(오름차순)."""
    return sorted(int(i) for i, p in dict(vocab).items() if banned_piece(p))


def setting(path=None, env=None) -> str:
    from .config import top_choice
    return top_choice("hanja_guard", MODES, "off", ENV, path=path, env=env)   # 표가 없으면(코드로 준 Backend) off


def load_ban(backend, base_dir=None) -> tuple[list[int], str]:
    """백엔드의 금지 목록과 출처(없으면 [] 와 까닭)."""
    f = str(getattr(backend, "hanja_ban_file", "") or "")
    if not f:
        return [], "이 백엔드에 hanja_ban_file 이 없다"
    p = Path(os.path.expanduser(f))
    if not p.is_absolute():
        if base_dir is None:
            from .config import ConfigError, backends_path
            try:
                base_dir = Path(backends_path()).parent
            except ConfigError:
                return [], "backends 표가 없어 상대 경로를 풀 수 없다"
        p = Path(base_dir) / p
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], f"파일 없음: {p.name}"
    except PermissionError:
        return [], f"읽기 거부(PermissionError): {p.name}"
    except (OSError, ValueError) as e:
        return [], f"읽지 못함({type(e).__name__}): {p.name}"
    ids = data.get("ids") if isinstance(data, dict) else data
    if not isinstance(ids, list) or not all(isinstance(x, int) for x in ids):
        return [], f"꼴이 아님(토큰 번호 목록이어야 한다): {p.name}"
    if not ids:
        return [], f"빈 목록: {p.name}"
    return sorted(set(ids)), str(p.name)


class Guard:
    """세션(또는 실행) 하나에 하나. 차례 시작에 start_turn, 요청마다 fields(이번 차례 메시지)."""

    def __init__(self, mode: str, ban: list[int], why: str = "", kind: str = "openai"):
        self.mode = mode if mode in MODES else "off"
        self.ban = list(ban)
        self.why = why
        self.kind = kind
        self.warning = ""
        self.off_turn = False
        self.turn_hanja = 0
        self.turns_on = self.turns_off = 0
        self._counted = False

    @classmethod
    def for_backend(cls, backend, path=None, env=None) -> "Guard":
        """판 169(고침): 켜져 있는데 목록을 쓸 수 없으면 조용히 비우지 않는다 — on 은 시작 거부(ConfigError), auto 는 warning + 상태 칸."""
        m = setting(path, env)
        ban, why = load_ban(backend, Path(path).parent if path else None) if m != "off" else ([], "")
        g = cls(m, ban, why, getattr(backend, "kind", "openai"))
        if m != "off" and not ban:
            if m == "on":
                from .config import ConfigError
                raise ConfigError(f"hanja_guard = on 인데 한자 금지 목록을 쓸 수 없다 — {why}. "
                                  "백엔드 칸 hanja_ban_file 을 고치거나 hanja_guard 를 auto·off 로")
            g.warning = f"한자 지킴이(auto): 금지 목록 없음({why}) — 이번에는 막지 않는다"
        return g

    @property
    def status(self) -> str:
        """기록·bench 칸에 찍을 한 줄."""
        if self.mode == "off":
            return "off"
        if not self.ban:
            return f"목록 없음({self.why})"
        if self.kind != "openai":
            return f"싣지 않음({self.kind} 백엔드)"
        return "ok"

    def turn_status(self) -> str:
        """이번 차례 한 줄: 켬 · 끔(문맥 한자 N) · 목록 없음(이유)."""
        s = self.status
        if s != "ok":
            return s
        return f"끔(문맥 한자 {self.turn_hanja})" if self.off_turn else "켬"

    def start_turn(self) -> None:
        self.off_turn, self.turn_hanja, self._counted = False, 0, False

    def _context_hanja(self, turn_msgs) -> int:
        n = 0
        for m in turn_msgs or []:
            if m.get("role") in ("user", "tool"):
                n += count(m.get("content"))
        return n

    def fields(self, turn_msgs) -> dict:
        """이 요청 몸에 더할 칸(BODY_KEY) — 막지 않으면 {}."""
        if self.mode == "off" or not self.ban or self.kind != "openai":
            return {}
        if self.mode == "auto" and not self.off_turn:
            self.turn_hanja = self._context_hanja(turn_msgs)
            if self.turn_hanja >= AUTO_MIN:
                self.off_turn = True
        if not self._counted:
            self._counted = True
            if self.off_turn:
                self.turns_off += 1
            else:
                self.turns_on += 1
        if self.off_turn:
            return {}
        return {BODY_KEY: self.ban}

    def state(self) -> dict:
        return {"mode": self.mode, "status": self.status, "ban_n": len(self.ban),
                **({"why_empty": self.why} if not self.ban and self.mode != "off" else {}),
                "turns_on": self.turns_on, "turns_off": self.turns_off}


def into_kwargs(kw: dict, fields: dict) -> dict:
    """fields(Guard.fields 의 값)를 backend.chat 의 overrides 칸에 얹은 새 kw. 비었으면 kw 그대로."""
    if not fields:
        return kw
    return {**kw, "overrides": {**(kw.get("overrides") or {}), **fields}}


def merge_bias(body: dict, ban: list[int]) -> None:
    """요청 몸의 logit_bias 에 금지 목록을 합친다(이미 있는 값이 이긴다 — 사람이 적은 bias 를 덮지 않는다)."""
    if not ban:
        return
    cur = body.get("logit_bias")
    if isinstance(cur, list):   # llama.cpp 꼴 [[번호, bias|false], …]
        have = {int(x[0]) for x in cur if isinstance(x, (list, tuple)) and x and isinstance(x[0], int)}
        body["logit_bias"] = list(cur) + [[i, False] for i in ban if i not in have]
        return
    out = {str(i): BIAS for i in ban}
    if isinstance(cur, dict):
        out.update({str(k): v for k, v in cur.items()})
    body["logit_bias"] = out
