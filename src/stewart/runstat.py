"""판 169: 측정 칸 — 입력 토큰·프롬프트 처리 시간·캐시 재사용 합, 작업자에서 돌아온 첫 걸음의 prompt_n, 최종 답의 한자 글자 수.

- 엔진(run)·대화(chat) 길은 걸음마다 Acc 로 모아 summary 에 싣는다.
- from_events 는 이미 있는 기록(events.jsonl)을 다시 읽어 같은 칸을 셈한다 — 판 169 전 기록도 읽힌다.
  두 셈이 같은지는 시험이 본다(엔진이 센 값 = 기록을 다시 읽은 값).
- 한자: CJK 통합 한자(U+4E00–U+9FFF)와 확장 A(U+3400–U+4DBF). 코드 블록·`인라인 코드` 안은 세지 않는다(hangul_ratio 와 같은 꼴).
- 판 169(고침): 서버에 보낸 요청은 모두 센다 — 걸음(step) · 버리고 다시 보낸 요청(retry: length_retry · empty_retry ·
  think_repeat_cut) · 도구 없이 한 번 더 묻기(side: reflect · final_answer). prompt_tokens_total 은 그 합이다(engine · chat 같은 뜻).
  버린 몫은 retry_* 칸에 따로: retry_n · retry_prompt_tokens · retry_completion_tokens · retry_prompt_ms.
  timings 가 없는 다시 보냄(옛 기록, timings 를 안 주는 서버)은 retry_untimed 로 세고 retry_prompt_ms 는 null(0 으로 메우지 않는다).
  도중에 끊어 usage 가 없는 요청(think_repeat_cut)은 retry_unmeasured 로 센다(토큰도 모른다).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

WORKER_TOOLS = ("delegate", "workers")   # delegate.NAME · spawn.NAME — 차례 안에서 작업자를 기다리는 도구
_HANJA = re.compile(r"[㐀-䶿一-鿿]")


def _plain(text: str) -> str:
    t = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    return re.sub(r"`[^`]*`", " ", t)


def hanja_count(text: str | None) -> int:
    """코드 밖 한자 글자 수."""
    return len(_HANJA.findall(_plain(text or "")))


class Acc:
    """걸음마다 응답 하나씩 넣는다(add), 도구 호출 이름은 calls 로."""

    def __init__(self) -> None:
        self.prompt_tokens = 0
        self.prompt_ms = 0.0
        self.cache_n = 0
        self.after_worker: list = []   # 작업자 도구 결과를 받은 뒤 첫 걸음의 prompt_n(timings 가 없으면 None)
        self._pending = False
        self.retry = {"n": 0, "prompt_tokens": 0, "completion_tokens": 0, "prompt_ms": 0.0, "untimed": 0, "unmeasured": 0}

    def add(self, usage: dict | None, timings: dict | None, kind: str = "step") -> None:
        """kind: step(걸음) · retry(버리고 다시 보낸 요청) · side(되짚기 · 마지막 답처럼 도구 없이 한 번 더)."""
        usage, tim = usage or {}, timings or {}
        self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
        self.prompt_ms += float(tim.get("prompt_ms") or 0)
        self.cache_n += int(tim.get("cache_n") or 0)
        if kind == "retry":
            r = self.retry
            r["n"] += 1
            if not usage:
                r["unmeasured"] += 1
            r["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
            r["completion_tokens"] += int(usage.get("completion_tokens") or 0)
            if "prompt_ms" in tim:
                r["prompt_ms"] += float(tim.get("prompt_ms") or 0)
            elif usage:
                r["untimed"] += 1
            return
        if kind == "step" and self._pending:
            self.after_worker.append(tim.get("prompt_n") if tim else None)
            self._pending = False

    def cut(self) -> None:
        """도중에 끊은 요청(usage 없음 — 생각 되풀이 끊개)."""
        self.add(None, None, "retry")

    def calls(self, names) -> None:
        if any(n in WORKER_TOOLS for n in names or ()):
            self._pending = True

    def fields(self) -> dict:
        r = self.retry
        return {"prompt_ms_total": round(self.prompt_ms, 1), "cache_n_total": self.cache_n,
                "after_worker_prompt_n": list(self.after_worker),
                "retry_n": r["n"], "retry_prompt_tokens": r["prompt_tokens"], "retry_completion_tokens": r["completion_tokens"],
                "retry_prompt_ms": round(r["prompt_ms"], 1) if not (r["untimed"] or r["unmeasured"]) else None,
                **({"retry_untimed": r["untimed"]} if r["untimed"] else {}),
                **({"retry_unmeasured": r["unmeasured"]} if r["unmeasured"] else {})}


def _names(resp: dict) -> list:
    out = []
    for tc in (resp or {}).get("tool_calls") or []:
        n = tc.get("name") or (tc.get("function") or {}).get("name")
        if n:
            out.append(n)
    return out


def from_events(run_dir) -> dict:
    """기록 폴더(events.jsonl)를 다시 읽어 측정 칸을 셈한다. 최종 답은 run_end 의 출력 파일, 없으면 마지막 도구 없는 걸음의 글.
    대화 기록은 차례마다 마지막 답의 한자를 더한다(hanja_leak = 합, hanja_by_turn = 차례별)."""
    d = Path(run_dir)
    acc, last_text, by_turn, cur = Acc(), "", [], None
    with open(d / "events.jsonl", encoding="utf-8") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            k = e.get("kind")
            if k in ("length_retry", "empty_retry"):   # 판 169: 버리고 다시 보낸 요청(옛 기록은 timings 없음 → retry_untimed)
                acc.add(e.get("usage"), e.get("timings"), "retry")
            elif k == "think_repeat_cut":
                acc.cut()
            elif k in ("reflect", "final_answer"):
                acc.add(e.get("usage"), e.get("timings"), "side")
            elif k == "step" and isinstance(e.get("response"), dict):
                r = e["response"]
                acc.add(r.get("usage"), r.get("timings"))
                names = _names(r)
                acc.calls(names)
                if not names and str(r.get("content") or "").strip():
                    cur = r.get("content") or ""
                    last_text = cur
            elif k == "turn_end":
                by_turn.append(hanja_count(cur))
                cur = None
    out = {"prompt_tokens_total": acc.prompt_tokens, **acc.fields()}
    final = None
    for name in ("output.md", "output.json"):
        p = d / name
        if p.is_file():
            final = p.read_text(encoding="utf-8")
            break
    if by_turn:
        out.update(hanja_leak=sum(by_turn), hanja_by_turn=by_turn)
    else:
        out["hanja_leak"] = hanja_count(final if final is not None else last_text)
    return out


def main(argv=None) -> int:
    """`python -m stewart.runstat <기록 폴더>…` — 폴더마다 측정 칸을 JSON 한 줄로(기록을 고치지 않는다)."""
    import sys
    dirs = list(sys.argv[1:] if argv is None else argv)
    if not dirs:
        print("사용: python -m stewart.runstat <기록 폴더>…", file=sys.stderr)
        return 64
    rc = 0
    for d in dirs:
        try:
            print(json.dumps({"dir": str(d), **from_events(d)}, ensure_ascii=False))
        except OSError as e:
            print(json.dumps({"dir": str(d), "error": str(e)}, ensure_ascii=False))
            rc = 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
