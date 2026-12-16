"""생각 켬 차례의 손잡이: 단계당 생성 상한(max_tokens)과 샘플링 묶음.

- 프로필 think_max_tokens(정수) · think_sampling(묶음 이름). 환경 변수가 이긴다:
  STEWART_THINK_MAX_TOKENS = 정수(256 이상) 또는 0(끔), STEWART_THINK_SAMPLING = 묶음 이름 또는 none(끔).
  잘못된 값은 무시하고 기록한다. 둘 다 없으면 지금과 같다(백엔드 params 그대로).
- 생각 켬 판단: 그 요청의 thinking 인자가 있으면 그것, 없으면 백엔드 params 의 chat_template_kwargs.enable_thinking.
  생각 끔으로 다시 보내는 요청(빈 잘림 재시도 등)에는 쓰지 않는다.
- 상한은 문맥에 맞춘다: 서버 문맥(max_context) − 프롬프트 어림 − 여유 256 보다 크면 줄여 보낸다(1,024 아래로는 줄이지 않는다 —
  그래도 넘치면 문맥 넘침 재시도가 받는다).
- 샘플링 묶음은 백엔드 params 위에 덮어쓴다. 서버가 어떤 칸을 모른다고 400 으로 거절하면 그 칸을 빼고 한 번 다시 보내고,
  그 백엔드에서는 이후에도 뺀다(backend.dropped_params).
- 판 132: 등급 기본 생각 깊이(spawn.TIER_DEFAULT_EFFORT, moderato = medium)는 spawn.tier_raw 가 생각 칸에 싣는다(출처 default).
  등급 칸 reasoning_effort = "none"(또는 "off"·빈 글)은 노력 값을 보내지 않는다(서버 기본). 환경 STEWART_REASONING_EFFORT 가 늘 이긴다.
- 판 123: thinking_token_budget(서버 생각 예산, 생각 켬 요청만) — 등급 think 칸 또는 STEWART_THINKING_TOKEN_BUDGET(0 = 끔).
  노력(effort)을 template 자리에 실었는데 틀이 그 낱말을 모른다고 400 이면 chat_template_kwargs 의 reasoning_effort 를 빼고 다시 보낸다.
  백엔드 effort_values(그 틀이 받는 낱말)를 적으면 밖의 값은 시작할 때 알리고 보내지 않는다(check_effort). 적지 않으면 그대로 보내는데,
  틀이 모르는 값은 오류 없이 다른 수준(예: 기본)으로 처리될 수 있다 — 400 이 아니라 위의 빼고 다시 보내기도 걸리지 않는다.
- 판 159: presto 기본 생각 깊이는 low(대화 틀 자리, spawn.TIER_DEFAULT_EFFORT_AT).
- 판 159: 생각 되풀이 끊개(기본 끔) — 등급 칸 think_repeat_cut = N 또는 STEWART_THINK_REPEAT_CUT=N(환경이 이긴다, 0 = 끔).
  스트리밍으로 받는 생각에서 같은 문단(공백을 접고 소문자로 맞춘 문단의 해시)이 N번 나오면 그 걸음을 끊고 생각 끔으로 한 번 다시 묻는다.
  짧은 문단(REPEAT_MIN_CHARS 자 미만)은 세지 않는다. 스트리밍이 아닌 요청에는 걸리지 않는다.
- 판 169: 가까운 되풀이(rule = near) — 조금씩 바뀌며 도는 되풀이도 같은 끊개로 끊는다(STEWART_THINK_REPEAT_NEAR=0 이면 같은 문단만).
  문단을 더 접고(소문자 · 숫자는 0 하나로 · 문장부호 지움 · 공백 접기) 글자 4-gram 묶음의 자카드 비슷함이 NEAR_SIM 이상이면 같은 무리로 본다.
  최근 NEAR_WINDOW 문단 안에서 한 무리가 N번이면 끊는다. 짧은 문단(NEAR_MIN_CHARS 미만)은 세지 않는다(짧은 확인 말은 흔히 되풀이된다).
  새 파일 이름 · 식별자(점 · 빗금 · 밑줄이 든 낱말)를 들고 온 문단은 진전으로 보고 세지 않는다(a.py → b.py → c.py 를 차례로 보는 생각).
  빈 줄 없이 이어지는 긴 생각은 LONG_UNIT 자를 넘으면 문장 끝에서 잘라 한 문단으로 센다.
  끊은 정보의 rule 칸: exact(같은 문단 — 전과 같음) | near.
- 판 169: 끊은 뒤 되묻기는 단계로 — (1) 같은 걸음을 생각 켠 채 다시(끊은 생각은 맥락에 넣지 않는다, 알림 글도 없다 —
  presence_penalty 를 think_repeat_penalty 만큼 올리고 seed 를 바꾼다), 이것을 think_repeat_retry 번(기본 1)까지,
  (2) 그래도 끊기면 생각 끔 + 알림으로(판 159 의 길). 등급 칸 think_repeat_retry(0 = 바로 생각 끔) · think_repeat_penalty(0–2, 기본 0.3),
  환경 STEWART_THINK_REPEAT_RETRY · STEWART_THINK_REPEAT_PENALTY 가 이긴다. 끊을 때마다 think_repeat_cut 사건(stage · next),
  걸음이 끝나면 think_repeat_done(cuts · ended = think_on | think_off).
- 판 183: STEWART_THINK_TEMPERATURE = 0 < t ≤ 2 — 생각 켬 요청의 temperature 만 바꾼다(묶음의 다른 칸 · 생각 끔 요청은 그대로).
  P-* 표의 묶음은 0.6, 모델 카드(생각 켬)는 1.0. 잘못된 값은 무시하고 기록한다.
"""

from __future__ import annotations

import os

ENV_MAX, ENV_SAMPLING = "STEWART_THINK_MAX_TOKENS", "STEWART_THINK_SAMPLING"
# 판 116(실험 손잡이, 기본 없음 = 지금과 같다): 차례 첫 걸음의 생각 상한, 노력 수준(reasoning_effort)과 싣는 자리
ENV_MAX_FIRST, ENV_EFFORT, ENV_EFFORT_AT = "STEWART_THINK_MAX_TOKENS_FIRST", "STEWART_REASONING_EFFORT", "STEWART_REASONING_EFFORT_AT"
# 판 123(실험 손잡이, 기본 없음): 서버의 생각 예산 칸(vLLM 요청 thinking_token_budget — 예산에 닿으면 서버가 생각을 닫는다).
# 생각 켬 요청에만 싣는다. 서버가 모른다고 400 이면 빼고 다시 보낸다(backend.dropped_params).
ENV_BUDGET = "STEWART_THINKING_TOKEN_BUDGET"
# SW-59 ⑤(기본 vllm = 지금과 같다): 서버 생각 예산을 싣는 키 이름. strata = reasoning_budget_tokens 를 받는 서버(닿으면 서버가 짧은 맺음 줄과
# </think> 로 생각을 닫고 같은 응답에서 답한다 — 엔진 user 말이 끼지 않아 사고를 잃지 않는다), llamacpp = thinking_budget_tokens, all = 셋 다.
ENV_BUDGET_KEY = "STEWART_THINKING_BUDGET_KEY"
BUDGET_KEYS = {"vllm": ("thinking_token_budget",), "strata": ("reasoning_budget_tokens",), "llamacpp": ("thinking_budget_tokens",),
               "all": ("thinking_token_budget", "reasoning_budget_tokens", "thinking_budget_tokens")}
BUDGET_SLACK, BUDGET_SLACK_MIN = 1.25, 64   # 서버가 예산을 지켰나 어림하는 여유(생각 글자 / 2.65 토큰)
ENV_REPEAT = "STEWART_THINK_REPEAT_CUT"   # 판 159: 생각 되풀이 끊개 문턱(기본 끔)
ENV_TEMP = "STEWART_THINK_TEMPERATURE"   # 판 183: 생각 켬 요청의 temperature 만(없음 = 묶음 값 그대로, 0 < t ≤ 2)
REPEAT_MIN_CHARS = 24                     # 이보다 짧은 문단은 세지 않는다("잠깐." 같은 짧은 말은 흔히 되풀이된다)
ENV_REPEAT_NEAR = "STEWART_THINK_REPEAT_NEAR"   # 판 169: 0 이면 가까운 되풀이는 세지 않는다(같은 문단만)
NEAR_MIN_CHARS, NEAR_SIM, NEAR_WINDOW, NEAR_GRAM, LONG_UNIT = 60, 0.6, 40, 4, 1500
ENV_REPEAT_RETRY, ENV_REPEAT_PENALTY = "STEWART_THINK_REPEAT_RETRY", "STEWART_THINK_REPEAT_PENALTY"   # 판 169: 단계 되묻기
REPEAT_RETRY, REPEAT_PENALTY, PENALTY_MAX = 1, 0.3, 2.0
EFFORT_RX = r"^[a-z]{2,12}$"
PRESETS: dict[str, dict] = {
    # Qwen3 계열 모델 카드의 생각 모드 권장값 + 되풀이를 줄이는 presence_penalty
    "qwen": {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "presence_penalty": 1.0},
    "qwen-nopp": {"temperature": 0.6, "top_p": 0.95, "top_k": 20},
    "qwen-pp15": {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "presence_penalty": 1.5},
}
SAMPLING_KEYS = ("temperature", "top_p", "top_k", "min_p", "presence_penalty", "frequency_penalty", "repetition_penalty")
FLOOR, MARGIN = 1024, 256


def settings(profile, env=None) -> dict:
    """우선순위: 환경 변수 > 등급(프로필 raw["tier"]["think"], 판 116) > 프로필. 아무것도 없으면 지금과 같다."""
    import re
    env = os.environ if env is None else env
    mx, samp, src, bad = getattr(profile, "think_max_tokens", None), getattr(profile, "think_sampling", None), {}, []
    src["max_tokens"] = "profile" if mx else None
    src["sampling"] = "profile" if samp else None
    tt = ((getattr(profile, "raw", None) or {}).get("tier") or {}).get("think") or {}
    first, effort, at, params = None, None, "body", None
    if isinstance(tt.get("think_max_tokens"), int) and tt["think_max_tokens"] >= 256:
        mx, src["max_tokens"] = tt["think_max_tokens"], "tier"
    if isinstance(tt.get("think_max_tokens_first"), int) and tt["think_max_tokens_first"] >= 256:
        first, src["max_first"] = tt["think_max_tokens_first"], "tier"
    te = tt.get("reasoning_effort")
    if isinstance(te, str) and te.strip().lower() in ("", "none", "off"):   # 판 132: 등급 칸에 "none" = 보내지 않음(서버 기본)
        effort, src["effort"] = None, "tier:off"
    elif isinstance(te, str) and re.match(EFFORT_RX, te):
        effort, src["effort"] = te, "default" if tt.get("effort_default") else "tier"   # 판 132: 등급 기본값에서 온 값
    if tt.get("reasoning_effort_at") in ("body", "template"):
        at = tt["reasoning_effort_at"]
    budget = None
    if isinstance(tt.get("thinking_token_budget"), int) and tt["thinking_token_budget"] >= 1:
        budget, src["budget"] = tt["thinking_token_budget"], "tier"
    repeat = None
    tr = tt.get("think_repeat_cut")
    if isinstance(tr, int) and not isinstance(tr, bool) and tr >= 2:
        repeat, src["repeat_cut"] = tr, "tier"
    elif tr is not None:
        bad.append("think_repeat_cut")
    ts = tt.get("think_sampling")
    if isinstance(ts, str) and ts in PRESETS:
        samp, src["sampling"] = ts, "tier"
    elif isinstance(ts, dict):
        params, src["sampling"] = {k: v for k, v in ts.items() if k in SAMPLING_KEYS}, "tier"
    v = env.get(ENV_MAX)
    if v is not None:
        if v.strip() == "0":
            mx, src["max_tokens"] = None, "env:off"
        elif v.strip().isdigit() and int(v) >= 256:
            mx, src["max_tokens"] = int(v), "env"
        else:
            bad.append(ENV_MAX)
    v = env.get(ENV_SAMPLING)
    if v is not None:
        if v.strip().lower() == "none":
            samp, params, src["sampling"] = None, None, "env:off"
        elif v.strip() in PRESETS:
            samp, params, src["sampling"] = v.strip(), None, "env"
        else:
            bad.append(ENV_SAMPLING)
    v = env.get(ENV_MAX_FIRST)
    if v is not None:
        if v.strip() == "0":
            first, src["max_first"] = None, "env:off"
        elif v.strip().isdigit() and int(v) >= 256:
            first, src["max_first"] = int(v), "env"
        else:
            bad.append(ENV_MAX_FIRST)
    v = env.get(ENV_EFFORT)
    if v is not None:
        if v.strip().lower() in ("", "none", "off"):
            effort, src["effort"] = None, "env:off"
        elif re.match(EFFORT_RX, v.strip().lower()):
            effort, src["effort"] = v.strip().lower(), "env"
        else:
            bad.append(ENV_EFFORT)
    v = env.get(ENV_BUDGET)
    if v is not None:
        if v.strip() in ("", "0"):
            budget, src["budget"] = None, "env:off"
        elif v.strip().isdigit():
            budget, src["budget"] = int(v), "env"
        else:
            bad.append(ENV_BUDGET)
    bkey = None
    v = env.get(ENV_BUDGET_KEY)
    if v is not None and v.strip():
        if v.strip().lower() in BUDGET_KEYS:
            bkey = v.strip().lower()
        else:
            bad.append(ENV_BUDGET_KEY)
    v = env.get(ENV_REPEAT)
    if v is not None:
        if v.strip() in ("", "0"):
            repeat, src["repeat_cut"] = None, "env:off"
        elif v.strip().isdigit() and int(v) >= 2:
            repeat, src["repeat_cut"] = int(v), "env"
        else:
            bad.append(ENV_REPEAT)
    retry, penalty = REPEAT_RETRY, REPEAT_PENALTY
    tv = tt.get("think_repeat_retry")
    if isinstance(tv, int) and not isinstance(tv, bool) and 0 <= tv <= 5:
        retry, src["repeat_retry"] = tv, "tier"
    elif tv is not None:
        bad.append("think_repeat_retry")
    tv = tt.get("think_repeat_penalty")
    if isinstance(tv, (int, float)) and not isinstance(tv, bool) and 0 <= tv <= PENALTY_MAX:
        penalty, src["repeat_penalty"] = float(tv), "tier"
    elif tv is not None:
        bad.append("think_repeat_penalty")
    v = env.get(ENV_REPEAT_RETRY)
    if v is not None:
        if v.strip().isdigit() and int(v) <= 5:
            retry, src["repeat_retry"] = int(v), "env"
        else:
            bad.append(ENV_REPEAT_RETRY)
    v = env.get(ENV_REPEAT_PENALTY)
    if v is not None:
        try:
            f = float(v)
            if not 0 <= f <= PENALTY_MAX:
                raise ValueError
            penalty, src["repeat_penalty"] = f, "env"
        except ValueError:
            bad.append(ENV_REPEAT_PENALTY)
    near = True
    v = env.get(ENV_REPEAT_NEAR)
    if v is not None:
        if v.strip() in ("0", "1"):
            near = v.strip() == "1"
        else:
            bad.append(ENV_REPEAT_NEAR)
    v = env.get(ENV_EFFORT_AT)
    if v is not None:
        if v.strip() in ("body", "template"):
            at = v.strip()
        else:
            bad.append(ENV_EFFORT_AT)
    out = {"max_tokens": mx, "sampling": samp, "params": dict(params) if params is not None else (dict(PRESETS[samp]) if samp else {}),
           "source": src, "ignored": bad}
    v = env.get(ENV_TEMP)
    if v is not None and v.strip():   # 판 183: top_p · top_k · presence 등 다른 칸은 그대로
        try:
            t = float(v)
            if not 0 < t <= 2:
                raise ValueError
            out["params"]["temperature"], src["temperature"] = t, "env"
        except ValueError:
            bad.append(ENV_TEMP)
    skipped = ((getattr(profile, "raw", None) or {}).get("tier") or {}).get("effort_default_skipped")
    if skipped and src.get("effort") is None:   # 판 132: 등급 기본 생각 깊이를 싣지 못한 까닭(환경 값이 있으면 뜻 없다)
        out["effort_note"] = skipped
    if first:
        out["max_first"] = first
    if effort:
        out["effort"], out["effort_at"] = effort, at
    if budget:
        out["budget"] = budget
        if bkey and bkey != "vllm":
            out["budget_keys"] = list(BUDGET_KEYS[bkey])
    if repeat:
        out["repeat_cut"] = repeat
        if not near:
            out["repeat_near"] = False
        out["repeat_retry"], out["repeat_penalty"] = retry, penalty
    return out


def repeat_retry_overrides(s: dict, backend, kw: dict, attempt: int) -> dict:
    """판 169: 되풀이로 끊은 뒤 생각 켠 채 다시 물을 때 덧씌울 샘플링 — 방금 보낸 요청(kw, 앞 단계 덧씌움 포함)의 presence_penalty 에
    벌점을 한 번 더하고(단계마다 쌓인다: 1단계 +벌점, 2단계 +2×벌점) seed 를 바꾼다. attempt 는 기록용."""
    import random
    base = (kw.get("overrides") or {}).get("presence_penalty", (getattr(backend, "params", None) or {}).get("presence_penalty", 0)) or 0
    p = min(PENALTY_MAX, float(base) + s.get("repeat_penalty", REPEAT_PENALTY))
    return {"presence_penalty": round(p, 3), "seed": random.randrange(1, 2 ** 31)}


class ThinkRepeat(Exception):
    """판 159: 생각 스트림이 같은 문단을 되풀이했다 — 그 걸음을 끊는다(info = RepeatWatch.feed 가 돌려준 것)."""

    def __init__(self, info: dict):
        super().__init__(f"생각 되풀이 {info.get('count')}회")
        self.info = info


def norm_para(p: str) -> str:
    return " ".join(p.split()).lower()


def near_norm(p: str) -> str:
    """판 169: 가까운 되풀이용으로 더 접은 문단 — 소문자, 숫자는 0 하나로, 문장부호 지움, 공백 접기."""
    import re
    p = re.sub(r"\d+", "0", p.lower())
    p = re.sub(r"[^\w\s]|_", " ", p)
    return " ".join(p.split())


def shingles(n: str, k: int = NEAR_GRAM) -> frozenset:
    s = n.replace(" ", "")
    return frozenset(s[i:i + k] for i in range(max(1, len(s) - k + 1)))


def jaccard(a, b) -> float:
    return len(a & b) / len(a | b) if (a or b) else 0.0


def idents(p: str) -> set:
    """파일 이름 · 식별자 꼴 낱말(글자가 있고 점 · 빗금 · 밑줄이 든 것) — 숫자는 접는다(번호만 바뀐 것은 새 것이 아니다)."""
    import re
    words = (w.strip("./-") for w in re.findall(r"[\w./-]*[A-Za-z가-힣][\w./-]*", p))   # 문장 끝 마침표는 떼고
    return {re.sub(r"\d+", "0", w.lower()) for w in words if re.search(r"[./_]", w) and len(w) >= 3}


class RepeatWatch:
    """판 159: 생각 조각을 받아 끝난 문단(빈 줄로 닫힌)마다 정규화 해시를 센다. 한 문단이 at 번째로 나오면 그 정보를 돌려준다.
    판 169: near = True 면 가까운 되풀이(조금씩 바뀌는 문단의 무리)도 센다(rule = near)."""

    def __init__(self, at: int, min_chars: int = REPEAT_MIN_CHARS, near: bool = True):
        self.at, self.min_chars, self.near = at, min_chars, near
        self.buf, self.counts, self.chars, self.paras = "", {}, 0, 0
        self.groups: list[dict] = []   # 가까운 무리: rep(4-gram 묶음) · n · last(마지막 문단 번호) · ids · text · hash

    def cut(self, text: str, think: str) -> None:
        """chat_stream 의 on_delta 꼴. 되풀이에 닿으면 ThinkRepeat 를 던진다(연결은 chat_stream 이 닫는다)."""
        if think:
            hit = self.feed(think)
            if hit:
                raise ThinkRepeat(hit)

    def cut_after(self, show):
        """화면에 먼저 보이고(show) 되풀이를 센다."""
        def on_delta(text: str, think: str) -> None:
            show(text, think)
            self.cut(text, think)
        return on_delta

    def _split_long(self) -> list[str]:
        """빈 줄 없이 LONG_UNIT 자를 넘은 꼬리를 문장 끝(또는 줄 끝)에서 잘라 닫는다."""
        import re
        out = []
        while len(self.buf) > LONG_UNIT:
            ends = [m.end() for m in re.finditer(r"[.?!。]\s|\n", self.buf[:LONG_UNIT]) if m.end() >= LONG_UNIT // 2]
            k = ends[-1] if ends else LONG_UNIT
            out.append(self.buf[:k])
            self.buf = self.buf[k:]
        return out

    def feed(self, piece: str) -> dict | None:
        import re
        self.chars += len(piece)
        self.buf += piece
        if "\n" not in piece and len(self.buf) <= LONG_UNIT:   # 새로 닫히는 문단은 새 조각 안의 줄바꿈으로 끝난다
            return None
        parts = re.split(r"\n[ \t]*\n", self.buf)
        self.buf = parts.pop()   # 아직 닫히지 않은 꼬리
        parts += self._split_long()
        for p in parts:
            hit = self._one(p)
            if hit:
                return hit
        return None

    def _one(self, p: str) -> dict | None:
        import hashlib
        n = norm_para(p)
        if len(n) < self.min_chars:
            return None
        self.paras += 1
        h = hashlib.sha256(n.encode("utf-8", "replace")).hexdigest()[:12]
        c = self.counts[h] = self.counts.get(h, 0) + 1
        if c >= self.at:
            return {"rule": "exact", "count": c, "at": self.at, "para_hash": h, "paragraph": n[:400], "think_chars": self.chars,
                    "paragraphs": self.paras, "distinct": len(self.counts)}
        return self._near(p, h) if self.near else None

    def _near(self, p: str, h: str) -> dict | None:
        nn = near_norm(p)
        if len(nn) < NEAR_MIN_CHARS:
            return None
        sh, ids = shingles(nn), idents(p)
        live = [g for g in self.groups if self.paras - g["last"] < NEAR_WINDOW]
        best, sim = None, 0.0
        for g in live:
            s = jaccard(sh, g["rep"])
            if s > sim:
                best, sim = g, s
        if best is None or sim < NEAR_SIM:
            self.groups = live + [{"rep": sh, "n": 1, "last": self.paras, "ids": set(ids), "text": nn, "hash": h}]
            return None
        self.groups = live
        best["last"] = self.paras
        new = ids - best["ids"]
        if new:   # 새 파일 이름 · 식별자를 들고 왔다 — 진전으로 보고 세지 않는다
            best["ids"] |= new
            return None
        best["n"] += 1
        if best["n"] >= self.at:
            return {"rule": "near", "count": best["n"], "at": self.at, "para_hash": best["hash"], "paragraph": best["text"][:400],
                    "similarity": round(sim, 3), "think_chars": self.chars, "paragraphs": self.paras, "distinct": len(self.counts)}
        return None


def pinned_off(backend) -> bool:
    """판 169: 백엔드 params 가 생각을 박아 껐나(chat_template_kwargs.enable_thinking = false). 생각이 고정인 API(thinking_control = none)는 아니다."""
    if getattr(backend, "thinking_control", "chat_template") == "none":
        return False
    return ((getattr(backend, "params", None) or {}).get("chat_template_kwargs") or {}).get("enable_thinking") is False


def pinned_off_note(backend, s: dict, thinking=None) -> tuple[str, list[str]]:
    """판 169: 백엔드가 생각을 박아 껐는데 생각 손잡이(등급 · 프로필 · 환경)가 생각을 바라면 경고 한 줄과 무시되는 칸.
    등급 think = true/false(또는 /think · --think)로 켬끔을 정했으면 그것이 이기므로 경고하지 않는다. 문제가 없으면 ("", [])."""
    if thinking is not None or not pinned_off(backend):
        return "", []
    src = s.get("source") or {}
    keys = []
    for k, name in (("max_tokens", "think_max_tokens"), ("max_first", "think_max_tokens_first"), ("budget", "thinking_token_budget"),
                    ("repeat_cut", "think_repeat_cut")):
        if s.get(k):
            keys.append(f"{name}({src.get(k) or src.get('max_tokens') or '?'})")
    if s.get("params"):
        keys.append(f"think_sampling({src.get('sampling') or '?'})")
    if s.get("effort"):
        keys.append(f"reasoning_effort {s['effort']}({src.get('effort') or '?'})")
    if not keys:
        return "", []
    name = getattr(backend, "name", "?")
    return (f"백엔드 {name} 가 생각을 끔(params chat_template_kwargs.enable_thinking = false) — 등급 생각 칸 무시됨"
            f"({', '.join(keys)}). 등급에 think = true 를 적거나 백엔드 params 에서 enable_thinking 을 뺀다"), keys


def is_on(backend, thinking) -> bool:
    if thinking is not None:
        return bool(thinking)
    return bool((backend.params.get("chat_template_kwargs") or {}).get("enable_thinking"))


def fit(want: int, max_context: int, est_prompt: int) -> int:
    room = max_context - est_prompt - MARGIN
    return max(min(want, room), min(want, FLOOR))


def check_effort(s: dict, backend) -> str | None:
    """판 123: 백엔드에 effort_values(그 틀이 받는 낱말)가 있는데 노력 값이 그 밖이면 노력을 빼고(보내지 않는다) 알릴 글을 돌려준다.
    목록이 없으면 그대로 둔다 — 틀이 모르는 값은 오류 없이 다른 수준으로 처리될 수 있다(서버 틀에 따라)."""
    allowed = getattr(backend, "effort_values", None)
    v = s.get("effort")
    if not v or not allowed or v in allowed:
        return None
    s.pop("effort", None)
    s.pop("effort_at", None)
    s.setdefault("ignored", []).append(f"effort:{v}")
    s["effort_rejected"] = {"value": v, "allowed": list(allowed), "backend": getattr(backend, "name", "")}
    return (f"노력 수준 '{v}' 는 백엔드 {getattr(backend, 'name', '')} 가 받는 낱말({'·'.join(allowed)})이 아니라 보내지 않는다 "
            f"— 기본 수준으로 돈다. 등급의 reasoning_effort 나 STEWART_REASONING_EFFORT 를 고친다.")


def call_kwargs(backend, s: dict, thinking, est_prompt: int, first: bool = False) -> dict:
    """이 요청에 더할 인자({max_tokens, overrides}). 손잡이가 없으면 {}.
    상한·샘플링은 생각 켬 요청에만. first(차례 첫 걸음)면 max_first 가 있을 때 그것(판 116).
    노력(effort)은 생각을 끄지 않은 요청에 싣는다 — body 면 본문 맨 위 reasoning_effort, template 이면 chat_template_kwargs 안(판 116)."""
    out: dict = {}
    if s.get("effort") and thinking is not False:
        if s.get("effort_at") == "template":
            ctk = dict(backend.params.get("chat_template_kwargs") or {})
            if thinking is not None:
                ctk["enable_thinking"] = bool(thinking)
            ctk["reasoning_effort"] = s["effort"]
            out["overrides"] = {"chat_template_kwargs": ctk}
        else:
            out["overrides"] = {"reasoning_effort": s["effort"]}
    if not is_on(backend, thinking):
        return out
    mx = s.get("max_first") if (first and s.get("max_first")) else s["max_tokens"]
    if mx:
        out["max_tokens"] = fit(mx, backend.max_context, est_prompt)
    if s["params"]:
        out["overrides"] = {**out.get("overrides", {}), **dict(s["params"])}
    if s.get("budget"):
        out["overrides"] = {**out.get("overrides", {}), **{k: s["budget"] for k in (s.get("budget_keys") or ("thinking_token_budget",))}}
    return out


def budget_check(s: dict, think: str | None) -> dict | None:
    """SW-59 ⑤: 서버 생각 예산을 실은 걸음에서 받은 생각이 예산을 지켰나 어림한다(생각 글자 / 2.65). 예산이 없으면 None.
    서버가 키를 모르고 조용히 무시하면 honored = False 가 쌓인다 — GPU 대조에서 키 이름이 듣는지 가리는 자리."""
    b = s.get("budget")
    if not b:
        return None
    est = int(len(think or "") / 2.65)
    return {"budget": b, "keys": list(s.get("budget_keys") or ("thinking_token_budget",)), "est_tokens": est,
            "honored": est <= b * BUDGET_SLACK + BUDGET_SLACK_MIN}
