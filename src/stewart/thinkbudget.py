"""판 174: 걸음당 생각 예산(분석 내부 기록, 메인 10:3x 결정).

시간 상한 과제를 가른 것은 "한 걸음에 생성 상한 근처까지 가는 긴 생각"과 "버린 생각"이었다. 걸음마다 생각 토큰에 예산을 두고,
닿으면 판 171 생각 잇기 길로 끊는다: 그때까지의 생각을 [엔진] 알림으로 넣고 바로 다음 행동(도구 호출 · 최종 답)으로 넘긴다.

- STEWART_THINK_BUDGET(토큰, 0 = 끔, 기본 0): 걸음당 예산. 차례 첫 걸음(계획)은 × 2.
- STEWART_THINK_BUDGET_TIME(1 = 켬, 기본 0): 시간 예산을 50% 쓰면 × 0.75, 75% 쓰면 × 0.5(2,000 → 1,500 → 1,000).
  시간 예산이 없는 차례(사람 있는 대화)에는 줄이지 않는다.
- 같은 걸음에서 예산은 한 번만 쓴다: 끊은 뒤 이어 묻는 요청은 남은 몫(예산의 1/4, 최소 256)만 생각할 수 있고,
  거기서도 넘으면 생각을 끄고 묻는다. 그 뒤 빈 답이면 판 130 · 171 의 빈 답 길(생각 끈 채 한 번 더), 깨진 도구 호출이면 보통 길.
- 스트리밍 요청에서만 건다(조각을 세어 끊는다). 생각 토큰은 조각 수와 글자/2.65 가운데 큰 값으로 어림한다(서버가 생각 토큰을 따로 주지 않음).

판 179 P2(설계 내부 설계 2절, 결정 12-05):
- STEWART_THINK_BUDGET_SECS(초, 기본 0 = 끔): 걸음 예산 = min(토큰 예산, SECS × 서버가 잰 생성 속도) 뒤에 첫 걸음 × 2 · t50 · t75 를 곱한다.
  속도는 직전 응답들의 timings.predicted_per_second(predicted_n >= SPEED_MIN_N)이고, 아직 모르면 토큰 예산만 쓴다.
  E9 세 회의 최저 속도 37.3 tok/s 에서는 SECS 60 이 한 걸음도 바꾸지 않는다(문턱 2,000/60 = 33.3).
- STEWART_THINK_CUT_MODE(residual | continue): continue 는 끊은 뒤 생각을 끄지 않고, 끊긴 생각을 assistant content 앞채움
  ("<think>\\n…\\n</think>\\n\\n", 생각을 닫은 꼴)으로 붙여 같은 앞머리로 이어 답만 받는다. Q4E9b 과제 14 의 생각 끔 답 요청은 캐시 0(9,858 · 13,092 토큰을
  처음부터 다시 읽음)이었다 — 채팅 틀이 system 첫 줄에 effort 를 그려 생각 끔이면 앞머리가 바뀐다(실제 서버 연기).
  무인 기본 continue(결정 12-05), 사람 있는 차례 residual. 안전 길: 앞채움 요청이 오류를 내거나 생각만 내고 답 · 도구가 비면
  그 끊김은 한 번 residual(판 174 알림 + 남은 몫)로 떨어진다(사건 think_budget_prefill ok=false · fallback). 4xx 면 그 세션은 residual.
판 184(메인 18:4x 결정, 내부 설계): "앞채움 뒤로는 답만 나온다"는 전제가
  생각을 다시 여는 서빙 모델에서 틀렸다 — 닫은 생각을 앞채움해도 모델이 생각을 다시 열어, P-E11 끊김 37번 뒤 새 생각이 33만 자(약 12만 5천 토큰)였다.
  STEWART_CONT_THINK_CAP: continue 앞채움 요청에도 예산 감시를 건다. 값이 없으면 남은 몫(residual: 예산 × 0.25, 최소 256 —
  예산 2000 이면 500), 64 이상 정수면 그 토큰 수, 0 · off 면 끔(판 183 과 같은 요청). 넘으면 그 걸음은 2단계(판 180 A1 앞채움
  또는 생각 끔 + 판 174 알림)로 가고, 앞채움에는 처음 끊긴 생각과 다시 연 생각을 잇는다. 사건 think_cont_cap.
"""
from __future__ import annotations

import os

ENV_BUDGET = "STEWART_THINK_BUDGET"
ENV_TIME = "STEWART_THINK_BUDGET_TIME"
ENV_SECS = "STEWART_THINK_BUDGET_SECS"
ENV_CUT_MODE = "STEWART_THINK_CUT_MODE"
UNATTENDED_SECS = 0              # 판 179: 결정 — 무인 기본 끔(손잡이 · 시험만), 시간 상한은 따로 A/B
UNATTENDED_CUT_MODE = "continue"  # 판 179: 실제 서버 연기 시험 통과 뒤 결정 — 사람 있는 차례는 residual
CUT_MODES = ("residual", "continue")
ENV_CONT_CAP = "STEWART_CONT_THINK_CAP"   # 판 184
CONT_CAP_MIN = 64
SPEED_MIN_N = 32
CH_PER_TOK = 2.65       # TB 칸들에서 잰 글자/토큰 중앙값(분석 1절)
FIRST_MUL = 2.0
T50, T75 = (0.5, 0.75), (0.75, 0.5)   # (시간 몫, 예산 배수)
RESIDUAL_SHARE, RESIDUAL_MIN = 0.25, 256
MIN_BUDGET = 128


def settings(env=None) -> dict:
    e = env if env is not None else os.environ
    out = {"budget": 0, "time": False, "ignored": []}
    v = str(e.get(ENV_BUDGET, "") or "").strip()
    if v:
        try:
            n = int(v)
            out["budget"] = n if n >= MIN_BUDGET else 0
            if 0 < n < MIN_BUDGET:
                out["ignored"].append(ENV_BUDGET)
        except ValueError:
            out["ignored"].append(ENV_BUDGET)
    out["time"] = str(e.get(ENV_TIME, "0")).strip().lower() in ("1", "on", "true", "yes")
    return out


def secs_cut(env=None, unattended: bool = False) -> tuple[int, str]:
    """판 179: (SECS, 끊김 꼴). 값이 없으면 무인 UNATTENDED_* · 사람 있는 차례 0 · residual. 틀린 값은 끔 · residual."""
    e = env if env is not None else os.environ
    v = str(e.get(ENV_SECS, "") or "").strip()
    secs = (int(v) if v.isdigit() else 0) if v else (UNATTENDED_SECS if unattended else 0)
    m = str(e.get(ENV_CUT_MODE, "") or "").strip().lower()
    mode = m if m in CUT_MODES else (UNATTENDED_CUT_MODE if unattended else "residual")
    return secs, mode


class Speed:
    """판 179: 서버가 잰 생성 속도(직전 응답의 timings.predicted_per_second)."""

    def __init__(self):
        self.value: float | None = None

    def update(self, resp: dict | None) -> None:
        tm = (resp or {}).get("timings") or {}
        try:
            if (tm.get("predicted_n") or 0) >= SPEED_MIN_N and float(tm.get("predicted_per_second") or 0) > 0:
                self.value = float(tm["predicted_per_second"])
        except (TypeError, ValueError):
            pass


def step_budget(base: int, first: bool, used_frac: float | None, secs: int = 0, speed: float | None = None) -> dict:
    """판 179: 이 걸음의 {budget, phase[, secs_cap, speed]}. secs · speed 가 있으면 토큰 예산을 SECS × 속도로 먼저 줄인다."""
    cap = int(secs * speed) if secs and speed else None
    b0 = min(base, max(MIN_BUDGET, cap)) if cap is not None else base
    b, ph = phase_budget(b0, first, used_frac)
    out = {"budget": b, "phase": ph}
    if cap is not None:
        out.update(secs_cap=cap, speed=round(speed, 2))
    return out


ENV_THINKOFF = "STEWART_THINKOFF_PREFILL"
THINKOFF_MODES = ("off", "last", "first")


def thinkoff_mode(env=None, unattended: bool = False) -> str:
    """판 180 A(설계 내부 설계, 결정 12-08): 엔진이 생각을 끄던 마지막 길을 꼴 B 앞채움으로 바꾸나.
    last(무인 기본) = 마지막 길 다섯(예산 2단 · 되풀이 마지막 단 · 끊은 뒤 빈 답 · 이음 뒤 빈 멈춤 · 이음 뒤 빈 잘림)만,
    first = 판 171 이음(빈 답이면 받은 생각을 알림으로 넣고 생각 켠 채 다시)보다 앞채움을 먼저, off = 판 179 그대로.
    사람 있는 차례는 off. 값: 0 · off · 1 · on · last · first."""
    if not unattended:
        return "off"
    v = str((os.environ if env is None else env).get(ENV_THINKOFF, "")).strip().lower()
    if v in ("0", "off", "false", "no"):
        return "off"
    return "first" if v == "first" else "last"


def prefill(think: str) -> dict:
    """판 179 continue: 끊긴 생각을 닫은 꼴로 assistant content 앞채움에 싣는다(서버가 마지막 assistant 를 이어 쓴다). 보낸 뒤 대화에서 뺀다.

    꼴은 실제 서버에서 한 연기 시험 결과를 따른다:
    content = "<think>\\n" + 생각 + "\\n</think>\\n\\n" 이면 캐시가 앞 요청과 맞고(7222/7222) 생각 없이 도구 호출로 답했다.
    reasoning_content 칸에 넣으면 틀이 <think> 를 닫지 않아 모델이 생각을 이어 썼다(2,048 토큰 · 158초)."""
    return {"role": "assistant", "content": PREFILL_OPEN + think + PREFILL_CLOSE}


PREFILL_OPEN, PREFILL_CLOSE = "<think>\n", "\n</think>\n\n"


def prefill_think(msg: dict) -> str:
    pre = (msg or {}).get("content") or ""
    return pre[len(PREFILL_OPEN):len(pre) - len(PREFILL_CLOSE)] if pre.startswith(PREFILL_OPEN) and pre.endswith(PREFILL_CLOSE) else pre


def strip_prefill(content: str | None, pre: str) -> str | None:
    """돌아온 content 앞에 붙어 오는 앞채움 글을 뗀다. 그대로 붙어 왔으면 그 길이만큼, 아니면 마지막 </think> 뒤만(틀이 빈 생각을
    먼저 닫아 <think></think><think>… 로 겹쳐 그린 꼴 포함). </think> 가 없으면 그대로 둔다(서버가 이미 떼어 준 꼴)."""
    if not isinstance(content, str):
        return content
    if content.startswith(pre):
        return content[len(pre):]
    k = content.rfind("</think>")
    if k >= 0:
        return content[k + len("</think>"):].lstrip("\n")
    return content


def merge_prefill(resp: dict, msg: dict) -> None:
    """앞채움으로 받은 응답: content 에서 앞채움 글을 떼고, 끊긴 생각을 reasoning_content 앞에 붙인다(대화 기록 · 사건이 한 걸음의 생각 전체를 보게)."""
    try:
        m = resp["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return
    pre = msg.get("content") or ""
    think = prefill_think(msg)
    m["content"] = strip_prefill(m.get("content"), pre)
    rest = m.get("reasoning_content") or m.get("reasoning") or ""
    m["reasoning_content"] = think + rest


def phase_budget(base: int, first: bool, used_frac: float | None) -> tuple[int, str]:
    """이 걸음의 예산과 단계(first | normal | t50 | t75). used_frac = 시간 예산 쓴 몫(없으면 None — 줄이지 않음)."""
    if first:
        return int(base * FIRST_MUL), "first"
    if used_frac is not None and used_frac >= T75[0]:
        return max(MIN_BUDGET, int(base * T75[1])), "t75"
    if used_frac is not None and used_frac >= T50[0]:
        return max(MIN_BUDGET, int(base * T50[1])), "t50"
    return base, "normal"


def residual(budget: int) -> int:
    return max(RESIDUAL_MIN, int(budget * RESIDUAL_SHARE))


def cont_cap(budget: int, env=None) -> int | None:
    """판 184: continue 앞채움 요청의 생각 상한(토큰). None = 감시 끔(판 183). 값이 틀리면 기본(남은 몫)."""
    e = env if env is not None else os.environ
    v = str(e.get(ENV_CONT_CAP, "") or "").strip().lower()
    if v in ("0", "off", "false"):
        return None
    if v.isdigit() and int(v) >= CONT_CAP_MIN:
        return int(v)
    return residual(budget)


def est(chars: int, pieces: int = 0) -> int:
    return int(max(pieces, chars / CH_PER_TOK))


class ThinkBudget(Exception):
    """이 걸음의 생각이 예산에 닿았다 — 걸음을 끊는다(chat_stream 이 받은 데까지를 e.partial 에 붙인다)."""

    def __init__(self, info: dict):
        super().__init__(f"생각 예산 {info.get('limit')} 토큰")
        self.info = info


class BudgetWatch:
    def __init__(self, limit: int):
        self.limit, self.chars, self.pieces = int(limit), 0, 0

    def used(self) -> int:
        return est(self.chars, self.pieces)

    def feed(self, think: str) -> None:
        if not think:
            return
        self.chars += len(think)
        self.pieces += 1
        if self.used() >= self.limit:
            raise ThinkBudget({"limit": self.limit, "used": self.used(), "think_chars": self.chars, "pieces": self.pieces})

    def wrap(self, inner):
        """chat_stream 의 on_delta 꼴. 안쪽(화면 · 되풀이 끊개)을 먼저 부르고 생각 조각을 센다."""
        def on_delta(text: str, think: str) -> None:
            inner(text, think)
            self.feed(think)
        return on_delta


NOTE = (
    "[엔진] 이 걸음의 생각이 예산({budget} 토큰)에 닿아 거기서 끊었다. 아래는 그때까지의 생각이다. 더 길게 생각하지 말고 "
    "이 생각으로 정해 바로 다음 행동(도구 호출 또는 최종 답)으로 가라. 모자란 것은 도구로 확인하며 다음 걸음에서 이어 간다.\n"
    "<앞 생각>\n{kept}\n</앞 생각>",
    "[engine] This step's thinking reached its budget ({budget} tokens) and was cut there. Below is your thinking so far. Do not "
    "think at length again: decide from it and go straight to the next action (a tool call or the final answer). Check anything "
    "missing with tools and continue in the next step.\n<previous thinking>\n{kept}\n</previous thinking>",
)


def note(lang: str, budget: int, kept: str) -> str:
    return NOTE[1 if lang == "en" else 0].format(budget=budget, kept=kept)
