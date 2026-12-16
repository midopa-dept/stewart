"""판 172: 장기 실행 — 접기 갈아 끼우기 · 큰 도구 출력 줄이기 · 진행 노트 · 상한 앞 알림 · 엔진이 돌리는 시험.

손잡이(환경 변수). 값이 없으면 판 171 과 같다(진행 노트 · 상한 앞 알림 · 시험 돌리기 · 출력 줄이기는 무인 가벼운 꼴 기본 켬).

| 손잡이 | 뜻 |
|---|---|
| STEWART_COMPACT_AT | 접기 시작선(토큰). 48000 · 96000 꼴. off(또는 0)면 자동 접기 · 요약을 끈다(문맥 넘침 때 한 번 접기는 남는다). |
| STEWART_COMPACT_TARGET | 접은 뒤 목표 크기(토큰). 없으면 시작선의 60%. 최근 원문 몫을 이만큼에 맞춘다. |
| STEWART_COMPACT_BACKEND | 접기 · 요약 모델. same(기본, 같은 모델) 또는 backends 표의 이름(옆 장치 작은 모델 · anthropic 꼴 Claude API). |
|  | same 이 아니면 큰 도구 출력을 쌓일 때마다 그 모델로 미리 요약해 두고(본 요청과 따로, 뒤에서), 접을 때 그 요약으로 갈음한다. 늦으면 결정적 줄이기. |
| STEWART_TOOL_OUTPUT_MAX | run_shell · shell_output 결과가 이 글자 수를 넘으면 문맥에 넣기 전에 줄인다(머리 · 꼬리 · 오류 줄). 0 = 끔. 가벼운 꼴 기본 8000. |
| STEWART_TOOL_OUTPUT_MODE | det(기본, 결정적) · model(결정적 줄이기 + 접기 모델 요약 한 단락, 60초 안에 오면). 전체 출력은 실행 폴더 outputs/ 에 남긴다. |
| STEWART_PROGRESS | 진행 노트(계획 · 한 일 · 남은 일 · 확인한 근거). 실행 폴더 progress.md 에 걸음마다 쓰고, 접을 때마다 대화 끝에 [엔진] 노트로 넣는다. 0 = 끔. |
| STEWART_PROGRESS_NOTE | 0 이면 접은 뒤 진행 노트를 대화 끝 [엔진] user 말로 넣지 않는다. progress.md 쓰기 · 요약 접기 안 노트 · 과제 원문 머리는 그대로. 기본 켬. |
| STEWART_LIMIT_NOTE | 걸음 상한 3걸음 전 · 시간 예산 70% 에 "확인한 결과를 지금 파일로 남겨라" 알림 한 번씩. 0 = 끔. |
| STEWART_AUTO_TEST | 끝내기 앞 확인에서 찾은 시험 명령을 엔진이 한 번 돌린다. 통과면 근거로 받고, 실패면 출력 끝을 돌려준다. 0 = 끔. |
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

ENV_AT, ENV_TARGET, ENV_BACKEND = "STEWART_COMPACT_AT", "STEWART_COMPACT_TARGET", "STEWART_COMPACT_BACKEND"
ENV_OUT_MAX, ENV_OUT_MODE = "STEWART_TOOL_OUTPUT_MAX", "STEWART_TOOL_OUTPUT_MODE"
ENV_PROGRESS, ENV_LIMIT, ENV_TEST = "STEWART_PROGRESS", "STEWART_LIMIT_NOTE", "STEWART_AUTO_TEST"
ENV_PROGRESS_NOTE = "STEWART_PROGRESS_NOTE"   # SW-52(12-12): 0 이면 자르기 접기 뒤 진행 노트를 대화 끝 user 말로 넣지 않는다(나머지 그대로)
ENV_LINECUT = "STEWART_OUTPUT_LINECUT"   # 판 179 P1: 긴 줄은 가운데를 자르고 줄은 남긴다 · 생략 구간을 알린다(무인 기본 켬)
# SW-59 ④: 값 whole — 줄을 통째로 남긴다(긴 줄의 가운데를 자르지 않음). 넘치면 머리 · 꼬리 · 오류 꼴 줄을 통줄로 고르고 생략한 줄 범위와
# 다시 보는 명령을 알린다. 이미지 격자 · 표처럼 줄 안의 가운데가 뜻인 출력(dev16 #1)을 위해. 줄 하나가 상한의 45%를 넘을 때만 그 줄을 자른다.
LINECUT_WHOLE = "whole"
WHOLE_LINE_SHARE = 0.45
LINE_MIN = 200           # 판 179: 줄당 상한의 바닥(글자)
OUT_MAX_LEAN = 8000
SIDE_MIN = 2000          # 옆 모델로 미리 요약할 도구 출력의 최소 글자 수
SIDE_CHARS = 700         # 옆 모델 요약 길이 상한(글자)
SIDE_QUEUE = 4           # 판 172.1: 미리 요약 대기 상한(넘치면 오래된 것부터 버림)
SIDE_TIMEOUT = 120.0     # 판 172.1: 미리 요약 요청 하나의 시간 상한(초)
TEST_TIMEOUT = 300
_ERR = re.compile(r"error|fail|traceback|exception|panic|fatal|warning|denied|not found|assert|오류|실패", re.I)


def linecut_mode(env=None) -> str | None:
    """STEWART_OUTPUT_LINECUT → None(끔 · 0) | "cut"(판 179 기본 켬) | "whole"(SW-59 ④)."""
    v = str((os.environ if env is None else env).get(ENV_LINECUT, "")).strip().lower()
    if v in ("0", "off", "false", "no"):
        return None
    return LINECUT_WHOLE if v == LINECUT_WHOLE else "cut"


def _on(name: str, env=None) -> bool:
    v = str((os.environ if env is None else env).get(name, "")).strip().lower()
    return v not in ("0", "off", "false", "no")


def settings(env=None, lean: bool = False) -> dict:
    env = os.environ if env is None else env
    out = {"at": None, "target": None, "off": False, "backend": "same", "out_max": OUT_MAX_LEAN if lean else 0, "out_mode": "det",
           "ignored": []}
    v = str(env.get(ENV_AT, "")).strip().lower()
    if v in ("off", "0"):
        out["off"] = True
    elif v:
        if v.isdigit() and int(v) >= 4096:
            out["at"] = int(v)
        else:
            out["ignored"].append(ENV_AT)
    v = str(env.get(ENV_TARGET, "")).strip()
    if v:
        if v.isdigit() and int(v) >= 2048:
            out["target"] = int(v)
        else:
            out["ignored"].append(ENV_TARGET)
    if out["at"] and not out["target"]:
        out["target"] = int(out["at"] * 0.6)
    if out["at"] and out["target"] and out["target"] >= out["at"]:
        out["target"] = int(out["at"] * 0.6)
        out["ignored"].append(ENV_TARGET)
    v = str(env.get(ENV_BACKEND, "")).strip()
    if v:
        out["backend"] = v
    v = str(env.get(ENV_OUT_MAX, "")).strip()
    if v:
        if v.isdigit():
            out["out_max"] = int(v) if int(v) == 0 or int(v) >= 1000 else 1000
        else:
            out["ignored"].append(ENV_OUT_MAX)
    v = str(env.get(ENV_OUT_MODE, "")).strip().lower()
    if v in ("det", "model"):
        out["out_mode"] = v
    elif v:
        out["ignored"].append(ENV_OUT_MODE)
    return out


def compactor_args(s: dict, window: int) -> dict | None:
    """Compactor 덧인자(ratio · keep_share · re_arm). 손잡이가 없으면 None(지금 그대로)."""
    if s["off"]:
        return {"ratio": 0.0}
    if not s["at"] or window <= 0:
        return None
    ratio = min(0.95, s["at"] / window)
    keep = max(0.05, min(0.9, 0.8 * s["target"] / window))
    return {"ratio": ratio, "keep_share": keep, "re_arm": 0.02}


def side_backend(s: dict, default):
    """접기 · 요약 모델. same 이면 본 백엔드. 이름을 못 찾으면 (본 백엔드, 오류 글)."""
    name = s.get("backend") or "same"
    if name == "same":
        return default, None
    try:
        from .config import load_backends
        bks, _ = load_backends()
        if name not in bks:
            return default, f"{ENV_BACKEND}={name}: backends 표에 없다({', '.join(sorted(bks))}) — 같은 모델로 접는다"[:300]
        return bks[name], None
    except Exception as e:  # noqa: BLE001 — 설정 오류는 알리고 같은 모델로
        return default, f"{ENV_BACKEND}={name}: {type(e).__name__}: {e}"[:300]


# ── 결정적 줄이기 ──
def reduce(text: str, max_chars: int) -> tuple[str, dict] | None:
    """머리 25% · 꼬리 45% · 가운데의 오류 꼴 줄(많아야 25%). 줄일 것이 없으면 None."""
    if not max_chars or len(text) <= max_chars:
        return None
    head_n, tail_n, err_n = int(max_chars * 0.25), int(max_chars * 0.45), int(max_chars * 0.25)
    head, mid, tail = text[:head_n], text[head_n:len(text) - tail_n], text[len(text) - tail_n:]
    if "\n" in head:
        head = head[:head.rfind("\n") + 1]
    if "\n" in tail:
        tail = tail[tail.find("\n") + 1:]
    errs, used = [], 0
    for ln in mid.splitlines():
        if _ERR.search(ln):
            ln = ln[:300]
            if used + len(ln) > err_n:
                break
            errs.append(ln)
            used += len(ln) + 1
    meta = {"chars": len(text), "lines": text.count("\n") + 1, "kept_chars": len(head) + len(tail) + used, "error_lines": len(errs)}
    return head, {**meta, "errs": errs, "tail": tail}


def reduced_text(text: str, max_chars: int, lang: str, saved: str | None, linecut=False) -> tuple[str, dict] | None:
    """linecut: False · None(머리 · 꼬리), True · "cut"(판 179 줄 남김 + 긴 줄 가운데 자름), "whole"(SW-59 ④ 줄 통째로)."""
    if linecut:
        return reduced_lines(text, max_chars, lang, saved, whole=linecut == LINECUT_WHOLE)
    r = reduce(text, max_chars)
    if r is None:
        return None
    head, m = r
    errs, tail = m.pop("errs"), m.pop("tail")
    if lang == "en":
        mark = (f"\n[engine] output was {m['chars']:,} chars / {m['lines']:,} lines — shortened to the head, the tail and "
                f"{len(errs)} error-like lines from the middle" + (f"; full output: {saved}" if saved else "") + "]\n")
        mid = ("[error-like lines from the middle]\n" + "\n".join(errs) + "\n") if errs else ""
        mid_end = "[… tail …]\n"
    else:
        mark = (f"\n[엔진] 출력 {m['chars']:,}자 · {m['lines']:,}줄 — 머리 · 꼬리와 가운데의 오류 꼴 줄 {len(errs)}개만 남김"
                + (f"; 전체 출력: {saved}" if saved else "") + "]\n")
        mid = ("[가운데의 오류 꼴 줄]\n" + "\n".join(errs) + "\n") if errs else ""
        mid_end = "[… 꼬리 …]\n"
    return head + mark + mid + mid_end + tail, m


def _cut_line(ln: str, lim: int) -> tuple[str, bool]:
    if len(ln) <= lim:
        return ln, False
    h = int(lim * 0.7)
    t = lim - h
    return f"{ln[:h]} …[+{len(ln) - h - t}자]… {ln[len(ln) - t:]}", True


def _ranges(nums: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for n in nums:
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return out


def reduce_lines(text: str, max_chars: int, whole: bool = False) -> tuple[list[tuple[int, str]], dict] | None:
    """판 179 P1: (1) 긴 줄은 머리 70% · 꼬리 30% 를 남기고 가운데를 자른다(줄당 상한 = max(LINE_MIN, 0.9 × 상한 ÷ 줄 수)).
    (2) 그래도 넘으면 머리 · 꼬리 · 가운데 오류 꼴 줄을 통줄로 고른다. 남긴 (줄 번호, 글) 목록과 meta(생략 구간 포함). 줄일 것이 없으면 None."""
    if not max_chars or len(text) <= max_chars:
        return None
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    n = len(lines)
    lim = max(LINE_MIN, int(max_chars * 0.9 / max(1, n)))
    if whole:   # SW-59 ④: 줄 안은 자르지 않는다(상한의 45%를 넘는 한 줄만)
        lim = max(LINE_MIN, int(max_chars * WHOLE_LINE_SHARE))
    cut, ncut = [], 0
    for ln in lines:
        c, was = _cut_line(ln, lim)
        cut.append(c)
        ncut += was
    total = sum(len(c) + 1 for c in cut)
    meta = {"chars": len(text), "lines": n, "mode": "whole" if whole else "linecut", "cut_lines": ncut, "line_limit": lim}
    errs = 0
    if total <= max_chars:
        keep = list(range(n))
    else:
        meta["mode"] = "whole-lines" if whole else "lines"
        head_n, tail_n, err_n = int(max_chars * 0.25), int(max_chars * 0.45), int(max_chars * 0.25)
        keep, used = [], 0
        i = 0
        while i < n and used + len(cut[i]) + 1 <= head_n:
            keep.append(i)
            used += len(cut[i]) + 1
            i += 1
        tail, tused, j = [], 0, n - 1
        while j >= i and tused + len(cut[j]) + 1 <= tail_n:
            tail.append(j)
            tused += len(cut[j]) + 1
            j -= 1
        eused = 0
        for k in range(i, j + 1):
            if _ERR.search(cut[k]):
                e = cut[k][:300]
                if eused + len(e) > err_n:
                    break
                cut[k] = e
                keep.append(k)
                eused += len(e) + 1
                errs += 1
        keep = sorted(set(keep) | set(tail))
    kept = set(keep)
    meta["omitted"] = _ranges([k + 1 for k in range(n) if k not in kept])
    meta["kept_chars"] = sum(len(cut[k]) + 1 for k in keep)
    meta["error_lines"] = errs
    return [(k + 1, cut[k]) for k in keep], meta


def reduced_lines(text: str, max_chars: int, lang: str, saved: str | None, whole: bool = False) -> tuple[str, dict] | None:
    r = reduce_lines(text, max_chars, whole=whole)
    if r is None:
        return None
    rows, m = r
    om = m["omitted"]
    span = ", ".join(f"{a}–{b}" if a != b else f"{a}" for a, b in om)
    see = f"sed -n '{om[0][0]},{om[0][1]}p' {saved}" if om and saved else None
    if lang == "en":
        mark = (f"[engine] output was {m['chars']:,} chars / {m['lines']:,} lines — "
                + (f"lines {span} omitted" if om else "all lines kept")
                + (f"; the middle of {m['cut_lines']} long line(s) was cut (…[+N chars]…)" if m["cut_lines"] else "")
                + (f"; full output: {saved}" if saved else "") + (f"; to see omitted lines: {see}" if see else "") + "]")
        gap = "[… lines {a}–{b} omitted …]"
    else:
        mark = (f"[엔진] 출력 {m['chars']:,}자 · {m['lines']:,}줄 — "
                + (f"줄 {span} 생략" if om else "줄은 모두 남김")
                + (f"; 긴 줄 {m['cut_lines']}개는 가운데를 자름(…[+N자]…)" if m["cut_lines"] else "")
                + (f"; 전체 출력: {saved}" if saved else "") + (f"; 생략한 줄 보기: {see}" if see else "") + "]")
        gap = "[… 줄 {a}–{b} 생략 …]"
    out, prev = [], 0
    starts = {a: b for a, b in om}
    for no, ln in rows:
        if no != prev + 1 and (prev + 1) in starts:
            out.append(gap.format(a=prev + 1, b=starts[prev + 1]))
        out.append(ln)
        prev = no
    if prev < m["lines"] and (prev + 1) in starts:
        out.append(gap.format(a=prev + 1, b=starts[prev + 1]))
    return "\n".join(out) + "\n" + mark + "\n", m


# ── 옆 모델 미리 요약(본 요청과 따로) ──
SIDE_SYSTEM = ("You compress tool output for a coding agent. Keep exact file paths, numbers, error messages, test names and "
               "anything the agent will need later; drop repetition and noise. Plain text, at most 600 characters.")


class Side:
    """도구 출력을 뒤에서 접기 모델로 요약해 둔다(내용 해시 → 요약). 접을 때 get · alt 로 꺼낸다(없으면 None).

    판 172.1(메인 09:2x): 옆 장치는 한 칸 서버일 수 있다 —
    - 동시 요청은 백엔드 concurrency(표에 없으면 1)만큼의 일꾼 스레드로만 보낸다.
    - 대기는 최근 SIDE_QUEUE 개만 남기고 넘치면 오래된 것부터 버린다(stats.dropped).
    - 요청마다 시간 상한 SIDE_TIMEOUT 초(백엔드 timeout_s 가 더 짧으면 그것).
    - 이미 접힌(얼린) 결과는 요약하지 않는다: 접기가 요약 없이 지나간 글(alt 가 None 을 돌려준 글)은 얼린 것으로 적고,
      대기에서 빼고(stats.skipped_frozen) 다시 받지 않는다."""

    def __init__(self, backend, chat_fn, rec=None):
        import collections
        import dataclasses
        self.chat_fn, self.rec = chat_fn, rec
        lim = min(float(getattr(backend, "timeout_s", SIDE_TIMEOUT) or SIDE_TIMEOUT), SIDE_TIMEOUT)
        try:
            self.backend = dataclasses.replace(backend, timeout_s=lim)
        except TypeError:   # 시험의 가짜 백엔드 등
            self.backend = backend
        self.workers_n = max(1, int(getattr(backend, "concurrency", 1) or 1))
        self.sem = threading.Semaphore(self.workers_n)   # 출력 줄이기(model)의 바로 요약도 같은 칸 수 안에서
        self.done: dict[str, str] = {}
        self.queue: "collections.deque[tuple[str, str]]" = collections.deque()
        self.busy: set = set()
        self.frozen: set = set()
        self.cv = threading.Condition()
        self.threads: list[threading.Thread] = []
        self.stats = {"submitted": 0, "done": 0, "failed": 0, "used": 0, "dropped": 0, "skipped_frozen": 0, "seconds": 0.0,
                      "workers": self.workers_n, "timeout_s": lim}
        self.closed = False

    @staticmethod
    def key(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]

    def submit(self, text: str) -> None:
        if self.closed or len(text) < SIDE_MIN:
            return
        k = self.key(text)
        with self.cv:
            if k in self.done or k in self.busy or k in self.frozen or any(q[0] == k for q in self.queue):
                return
            self.queue.append((k, text))
            self.stats["submitted"] += 1
            while len(self.queue) > SIDE_QUEUE:   # 오래된 것부터 버린다
                self.queue.popleft()
                self.stats["dropped"] += 1
            if len(self.threads) < self.workers_n:
                t = threading.Thread(target=self._worker, daemon=True)
                self.threads.append(t)
                t.start()
            self.cv.notify()

    def summarize(self, text: str) -> str | None:
        t0 = time.monotonic()
        try:
            with self.sem:
                resp, _ = self.chat_fn(self.backend, [{"role": "system", "content": SIDE_SYSTEM},
                                                      {"role": "user", "content": text[:60000]}], None, max_tokens=400,
                                       thinking=False)
            out = (((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        except Exception:  # noqa: BLE001 — 옆 모델이 죽거나 늦어도 본 일은 간다
            out = ""
        with self.cv:
            self.stats["seconds"] += time.monotonic() - t0
        return out[:SIDE_CHARS] if out else None

    def _worker(self) -> None:
        while True:
            with self.cv:
                while not self.queue and not self.closed:
                    self.cv.wait(timeout=1.0)
                if self.closed:
                    return
                k, text = self.queue.popleft()
                if k in self.frozen:
                    self.stats["skipped_frozen"] += 1
                    continue
                self.busy.add(k)
            out = self.summarize(text)
            with self.cv:
                self.busy.discard(k)
                if out:
                    self.done[k] = out
                    self.stats["done"] += 1
                else:
                    self.stats["failed"] += 1

    def get(self, text: str) -> str | None:
        with self.cv:
            s = self.done.get(self.key(text))
            if s:
                self.stats["used"] += 1
        return s

    def alt(self, content: str) -> str | None:
        """compact.clip_block 의 갈음 글(도구 결과). 요약이 아직 없으면 그 글은 이제 얼린 것 — 대기에서 뺀다."""
        k = self.key(content)
        with self.cv:
            s = self.done.get(k)
            if s:
                self.stats["used"] += 1
            else:
                self.frozen.add(k)
                n = len(self.queue)
                self.queue = type(self.queue)(q for q in self.queue if q[0] != k)
                self.stats["skipped_frozen"] += n - len(self.queue)
        return None if s is None else f"[접음 — 접기 모델 요약, 원래 {len(content):,}자]\n{s}"

    def close(self) -> dict:
        with self.cv:
            self.closed = True
            pending = len(self.queue) + len(self.busy)
            self.queue.clear()
            self.cv.notify_all()
            return {**self.stats, "seconds": round(self.stats["seconds"], 1), "pending": pending}


# ── 진행 노트 ──
_EXIT = re.compile(r"\[exit (-?\d+)\]")


class Progress:
    """계획(todo) · 한 일(바꾼 파일) · 확인한 근거(돌린 명령과 exit) · 남은 일. 실행 폴더 progress.md."""

    def __init__(self, run_dir: Path, task: str):
        self.path = Path(run_dir) / "progress.md"
        self.task = " ".join((task or "").split())[:500]
        self.checks: list[tuple[str, str]] = []   # (명령 머리, exit)
        self.files: list[str] = []
        self.writes = 0

    def see(self, tc: dict, workdir) -> None:
        name = tc.get("name")
        if name == "run_shell" and not tc.get("denied") and not tc.get("parse_error"):
            try:
                cmd = str(json.loads(tc.get("raw_arguments") or "{}").get("command") or "")
            except ValueError:
                cmd = ""
            m = _EXIT.search(str(tc.get("result") or "")[:400])
            self.checks.append((" ".join(cmd.split())[:100], m.group(1) if m else ("ok" if tc.get("ok") else "fail")))
            self.checks = self.checks[-8:]
        elif name in ("write_file", "edit_file", "multi_edit") and tc.get("ok"):
            try:
                p = str(json.loads(tc.get("raw_arguments") or "{}").get("path") or "")
            except ValueError:
                p = ""
            if p and p not in self.files:
                self.files.append(p)
                self.files = self.files[-20:]

    def text(self, todos: list, lang: str, step: int) -> str:
        en = lang == "en"
        todo = [f"- [{t.get('status', '?')}] {str(t.get('content') or '')[:120]}" for t in (todos or [])][:20]
        left = [t for t in (todos or []) if t.get("status") != "done"]
        chk = [f"- `{c}` → exit {e}" for c, e in self.checks]
        if en:
            parts = [f"[engine] Progress note (step {step}; older context was compacted — this note keeps the essentials)",
                     f"Task (start): {self.task}",
                     "Plan:\n" + ("\n".join(todo) if todo else "- (no todo list — write one with todo_write)"),
                     "Files changed: " + (", ".join(self.files) if self.files else "none yet"),
                     "Recent commands (verification evidence):\n" + ("\n".join(chk) if chk else "- none yet"),
                     f"Left: {len(left)} open item(s)." if todo else "Left: see the task."]
        else:
            parts = [f"[엔진] 진행 노트(걸음 {step} — 앞 문맥을 접었다. 요점은 이 노트에 있다)",
                     f"과제(앞부분): {self.task}",
                     "계획:\n" + ("\n".join(todo) if todo else "- (할 일 목록 없음 — todo_write 로 쓴다)"),
                     "바꾼 파일: " + (", ".join(self.files) if self.files else "아직 없음"),
                     "최근 명령(확인 근거):\n" + ("\n".join(chk) if chk else "- 아직 없음"),
                     f"남은 일: 열린 항목 {len(left)}개." if todo else "남은 일: 과제 글을 본다."]
        return "\n\n".join(parts)

    def write(self, todos: list, lang: str, step: int) -> None:
        try:
            self.path.write_text(self.text(todos, lang, step) + "\n", encoding="utf-8")
        except OSError:
            pass


LIMIT_NOTE = {
    "steps": ("[엔진] 걸음 상한까지 {n}걸음 남았다. 새 일을 벌이지 말고, 지금까지 된 것을 완성된 상태로 파일에 남기고, 한 번 돌려 확인한 뒤 "
              "최종 보고를 써라.",
              "[engine] {n} steps left before the step limit. Do not start anything new: leave what works so far in a finished state in "
              "the files, run one check, then write the final report."),
    "time": ("[엔진] 시간 예산의 {pct}% 를 썼다(남은 약 {left}초). 새 일을 벌이지 말고, 지금까지 된 것을 완성된 상태로 파일에 남기고, 한 번 "
             "돌려 확인한 뒤 최종 보고로 가라.",
             "[engine] {pct}% of the time budget is used (about {left} s left). Do not start anything new: leave what works so far in a "
             "finished state in the files, run one check, then go to the final report."),
}


def limit_note(kind: str, lang: str, **kw) -> str:
    ko, en = LIMIT_NOTE[kind]
    return (en if lang == "en" else ko).format(**kw)


def run_test(cmd: str, workdir, timeout: float) -> dict:
    """찾은 시험 명령을 한 번 돌린다. {command, exit, passed, unavailable, output(끝 3000자), seconds}."""
    from .osdep import run_command
    from .shell import tool_env
    t0 = time.monotonic()
    try:
        p = run_command(cmd, cwd=workdir, capture_output=True, timeout=timeout, env=tool_env())
        out, code = (p.stdout or "") + (p.stderr or ""), p.returncode
    except Exception as e:  # noqa: BLE001 — 시간 초과 · 셸 없음
        out, code = f"{type(e).__name__}: {e}", "error"
    unavailable = bool(re.search(r"No module named (pytest|unittest)|command not found|not recognized as|no tests ran|"
                                 r"collected 0 items|Ran 0 tests", out)) or code in (5, 127)
    return {"command": cmd, "exit": code, "passed": code == 0 and not unavailable, "unavailable": unavailable,
            "output": out[-3000:], "seconds": round(time.monotonic() - t0, 1)}
