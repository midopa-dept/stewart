"""SW-59 ③ 단발 무도구 길(사실 추출 · 요약 일꾼). 프로필에 oneshot = true 가 있을 때만(기본 없음 = 지금과 같다).

근거: 외부 검토 두 건("단일 파일 요약도 list_dir → read_file → 답 세 번 왕복", "추출은 낮은 온도 · 사고 끔 또는 작은 예산").
- 작업 폴더 안의 파일(oneshot_files glob, 작업 폴더 밖 · 비밀 꼴 · 이진은 넣지 않는다)을 줄 번호를 붙여 첫 user 말에 넣고,
  도구 없이 한 번 묻는다. 끝 확인 · 한국어 검사 · 재촉 같은 엔진 개입이 끼어들 자리가 없다.
- 본문 온도 oneshot_temperature(기본 0.2). 사고 oneshot_thinking: false(기본, 사고 끔) | true(켬). oneshot_max_tokens(기본 4096)는 이 요청의
  생성 상한이다 — 사고를 켜면 이 값이 사고 + 답의 상한(작은 예산)이 된다.
- oneshot_max_chars(기본 200,000): 넣는 파일 글자 합 상한. 넘는 파일은 앞에서 자르고 meta 에 truncated 를 남긴다.
"""
from __future__ import annotations

import fnmatch
import time
from pathlib import Path

DEFAULTS = {"oneshot_files": ["*"], "oneshot_temperature": 0.2, "oneshot_thinking": False, "oneshot_max_tokens": 4096,
            "oneshot_max_chars": 200_000}


def on(profile) -> bool:
    return bool((getattr(profile, "raw", None) or {}).get("oneshot"))


def settings(profile) -> dict:
    raw = getattr(profile, "raw", None) or {}
    s = {k: raw.get(k, v) for k, v in DEFAULTS.items()}
    if isinstance(s["oneshot_files"], str):
        s["oneshot_files"] = [s["oneshot_files"]]
    return s


def collect(workdir: Path, globs: list[str], max_chars: int) -> tuple[str, list[dict]]:
    """작업 폴더 안의 파일을 줄 번호를 붙여 이어 붙인 글과 meta. 작업 폴더 밖(.. · 링크로 나감) · 비밀 꼴 · 이진은 뺀다."""
    from .fswalk import is_secret
    root = Path(workdir).resolve()
    seen, parts, meta, used = set(), [], [], 0
    for g in globs:
        for p in sorted(root.glob(g)):
            try:
                rp = p.resolve()
            except OSError:
                continue
            if rp in seen or not rp.is_file() or root not in rp.parents:
                continue
            seen.add(rp)
            rel = str(rp.relative_to(root))
            if is_secret(rp.name) or any(fnmatch.fnmatch(part, ".*") for part in Path(rel).parts[:-1]):
                meta.append({"path": rel, "skipped": "secret_or_hidden"})
                continue
            data = rp.read_bytes()
            if b"\0" in data[:4096]:
                meta.append({"path": rel, "skipped": "binary"})
                continue
            text = data.decode("utf-8", "replace")
            room = max_chars - used
            if room <= 0:
                meta.append({"path": rel, "skipped": "max_chars"})
                continue
            cut = len(text) > room
            if cut:
                text = text[:room]
            lines = text.split("\n")
            if lines and lines[-1] == "":
                lines.pop()
            body = "\n".join(f"{i:>5}\t{ln}" for i, ln in enumerate(lines, 1))
            parts.append(f"[파일 {rel} — 줄 번호를 붙였다{' · 앞부분만' if cut else ''}]\n```\n{body}\n```")
            used += len(text)
            meta.append({"path": rel, "chars": len(text), "lines": len(lines), "truncated": cut})
    return "\n\n".join(parts), meta


def run(profile, backend, task: str, rec, chat_fn) -> dict:
    """한 번 요청하고 engine.run 과 같은 꼴의 summary 를 돌려준다. chat_fn = backend.chat(시험이 바꿔 끼운다)."""
    t0 = time.monotonic()
    s = settings(profile)
    files, fmeta = collect(profile.workdir, list(s["oneshot_files"]), int(s["oneshot_max_chars"]))
    user = task + ("\n\n" + files if files else "")
    messages = [{"role": "system", "content": profile.system or ""}, {"role": "user", "content": user}]
    thinking = bool(s["oneshot_thinking"])
    meta = {"engine": "stewart", "mode": "oneshot", "profile": profile.name, "backend": backend.public(),
            "workdir": str(profile.workdir), "tools": [], "oneshot": s, "files": fmeta}
    rec.event("run_start", meta=meta)
    rec.md(f"# oneshot — {profile.name}\n\n## 과제\n\n```\n{task[:4000]}\n```\n")
    stop, content, usage, dt, err = "completed", "", {}, 0.0, None
    try:
        resp, dt = chat_fn(backend, messages, None, max_tokens=int(s["oneshot_max_tokens"]), thinking=thinking,
                           overrides={"temperature": float(s["oneshot_temperature"])})
        choice = (resp.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = msg.get("content") or ""
        usage = resp.get("usage") or {}
        if choice.get("finish_reason") == "length":
            stop = "max_tokens"
        rec.event("step", step=1, new_messages=[{"role": "assistant", "content": content}],
                  response={"elapsed_s": dt, "content": content, "usage": usage, "finish_reason": choice.get("finish_reason"),
                            "timings": resp.get("timings"), "tool_calls": [],
                            **({"reasoning_content": msg.get("reasoning_content")} if msg.get("reasoning_content") else {})})
    except Exception as e:   # noqa: BLE001 — 백엔드 오류도 summary 로
        stop, err = "backend_error", f"{type(e).__name__}: {e}"
        rec.event("step", step=1, error=err[:2000])
    summary = {"stop_reason": stop, "success": stop == "completed", "steps": 1, "elapsed_s": time.monotonic() - t0,
               "model_time_s": dt, "tool_calls": 0, "tool_errors": 0, "parse_failures": 0, "format_failures": 0,
               "repeat_nudges": 0, "language_retries": 0, "completion_tokens": usage.get("completion_tokens") or 0,
               "prompt_tokens_total": usage.get("prompt_tokens") or 0, "last_prompt_tokens": usage.get("prompt_tokens") or 0,
               "gen_tok_per_s": None, "prompt_tok_per_s": None, "e2e_tok_per_s": None, "hanja_leak": 0, "verify": None,
               "output_format": profile.output_format, "mode": "oneshot", "oneshot_files": fmeta, "run_dir": str(rec.dir),
               **({"error": err} if err else {})}
    rec.event("run_end", summary=summary)
    rec.close(summary, content if stop != "backend_error" else None)
    return summary
