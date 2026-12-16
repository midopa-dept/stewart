"""판 175: run 길(engine.run) · 허브 작업자(engine.run 을 작업자로)에 판 171–174 기능을 chat --once 와 같은 손잡이 · 같은 기본으로.

- 끝내기 앞 확인(판 171 autonomy, STEWART_AUTO_GATE, 무인 기본 켬) + 엔진 시험(판 172 STEWART_AUTO_TEST).
- 2단계(판 172 longrun): 접기 시작선 · 목표(STEWART_COMPACT_AT · TARGET), 큰 셸 출력 줄이기(STEWART_TOOL_OUTPUT_MAX — run 길은
  가벼운 꼴이 아니라 기본 0 = 끔, chat 의 가벼운 꼴만 기본 8000), 진행 노트(STEWART_PROGRESS, 무인), 상한 앞 알림(STEWART_LIMIT_NOTE, 무인 —
  run 길은 시간 예산이 없어 걸음 상한만, 엔진의 "남은 단계 5" 알림과 겹치지 않을 때).
- 요구 고리(판 173 reqloop, 손잡이 다섯 기본 끔).
- 걸음당 생각 예산(판 174 thinkbudget, 기본 끔): run 길은 예산을 켜면 스트리밍으로 물어 건다. 도구 없는 마무리 · 형식 강제 요청처럼
  스트리밍이 아닌 요청에는 걸 수 없어 사건 `think_budget` 에 applied = false · why = no_stream 으로 남긴다. run 길에는 시간 예산이 없어
  TIME 줄임은 걸리지 않는다(phase 는 first · normal).
- STEWART_RUN_AUTONOMY=0 이면 run 길의 무인 덧기능을 한 번에 끈다(판 170 꼴). 시험 묶음(tests/__init__.py)은 이것을 끄고, 판 175 시험이 직접 켠다.
- 접기 모델(STEWART_COMPACT_BACKEND)의 미리 요약은 run 길에 넣지 않았다(측정 칸 기본 same, 작업자는 부모 백엔드를 쓴다).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from . import autonomy as AU
from . import longrun as LR
from . import reqloop as RQ
from . import thinkbudget as TBG

WRITE_TOOLS = ("write_file", "edit_file", "multi_edit", "notebook_edit")
OFF_RQ = {"plan": False, "evidence": False, "strict": False, "check_dir": None, "hints": False, "any": False, "kinds": False}
ENV_RUN = "STEWART_RUN_AUTONOMY"   # run 길 무인 덧기능(확인 · 엔진 시험 · 진행 노트 · 상한 알림 · 요구 고리)을 한 번에 끄는 손잡이, 기본 켬
STEPS_LEFT_NUDGE = 5   # guard.STEPS_LEFT_NUDGE(엔진의 "남은 단계" 알림)와 같은 걸음이면 상한 앞 알림을 따로 넣지 않는다


def _drop(messages: list, msg: dict) -> None:
    for i in range(len(messages) - 1, -1, -1):
        if messages[i] is msg:
            del messages[i]
            return


class RunExtras:
    def __init__(self, profile, backend, rec, env, task: str, un: bool, plang: str, max_steps: int, comps):
        self.profile, self.backend, self.rec, self.env, self.task = profile, backend, rec, env, task or ""
        self.un, self.plang, self.max_steps, self.comps = un, plang, max_steps, comps
        self.run_on = AU.on(ENV_RUN)
        ux = un and self.run_on
        self.gate_on = ux and AU.on(AU.ENV_GATE)
        self.lr = LR.settings(lean=False)
        self.rq = RQ.settings() if ux else dict(OFF_RQ)
        self.tbg = TBG.settings()
        self.tbg["secs"], self.tbg["cut_mode"] = TBG.secs_cut(unattended=ux)   # 판 179 P2(RUN_AUTONOMY 아래)
        self.speed = TBG.Speed()
        self.prefill_broken = False
        self.to_mode = TBG.thinkoff_mode(unattended=ux)   # 판 180 A: 생각 끔 길을 앞채움으로(RUN_AUTONOMY 아래, 무인 기본 last)
        self.progress = LR.Progress(rec.dir, self.task) if (ux and LR._on(LR.ENV_PROGRESS)) else None
        self.limit_on = ux and LR._on(LR.ENV_LIMIT)
        self.autotest_on = ux and LR._on(LR.ENV_TEST)
        self.st: dict = {}
        self.tool_names: list[str] | None = None   # patch() 에서 채운다(끝 확인은 run_shell 이 있을 때만)
        self.gate = {"n": 0, "asked": False, "verified": False, "tested": False}
        self.req = {"plan_n": 0, "planned": False, "ev_n": 0}
        self._last_note = None
        self._no_stream_said = False
        if self.rq["kinds"]:
            env.todo_kinds = True

    # ---- 준비 ----
    def patch(self, tool_defs: list, messages: list) -> list:
        self.tool_names = [d["function"]["name"] for d in tool_defs]
        if self.rq["kinds"]:
            tool_defs = [RQ.todo_def(d, self.plang) if d["function"]["name"] == "todo_write" else d for d in tool_defs]
            if messages and messages[0].get("role") == "system":
                messages[0] = {**messages[0], "content": messages[0]["content"] + "\n\n" + RQ.SYSTEM_LINE[self._k()]}
        return tool_defs

    def _k(self) -> str:
        return "en" if self.plang == "en" else "ko"

    def bump(self, k: str, n: int = 1) -> None:
        self.st[k] = self.st.get(k, 0) + n

    # ---- 생각 예산 ----
    def budget(self, step: int) -> dict | None:
        if not self.tbg["budget"]:
            return None
        return TBG.step_budget(self.tbg["budget"], step == 1, None, self.tbg.get("secs", 0), self.speed.value)   # run 길에는 시간 예산이 없다

    def cont_on(self) -> bool:
        """판 179 P2: 끊은 뒤 앞채움으로 잇나(continue 꼴, 서버가 거부한 적 없음)."""
        return self.tbg.get("cut_mode") == "continue" and not self.prefill_broken

    def no_stream(self, step: int, bud: dict | None, why: str) -> None:
        if bud is None:
            return
        self.rec.event("think_budget", step=step, budget=bud["budget"], phase=bud["phase"], applied=False, why=why)

    def budget_cut(self, step: int, bud: dict, info: dict, dt: float, partial, stage: int, messages: list,
                   prefill: bool = False, off_prefill: bool = False) -> dict | None:
        """끊김 기록 + 다음 요청 준비(판 180 off_prefill: 2단 생각 끔 대신 앞채움 — 사건 next = prefill). prefill(판 179 continue)이면 끊긴 생각 전체를 assistant 앞채움으로 붙이고 그 메시지를 돌려준다."""
        self.bump("think_cuts")
        think = (partial or {}).get("reasoning_content") or ""
        kept, dropped = AU.kept_thought(think)
        self.rec.event("think_budget_cut", step=step, elapsed_s=round(dt, 3), budget=bud["budget"], phase=bud["phase"],
                       limit=info["limit"], used=info["used"], stage=stage,
                       next="continue" if prefill else ("prefill" if off_prefill else "think_off") if stage >= 2 else "residual",
                       kept_chars=len(think if prefill else kept), dropped_chars=0 if prefill else dropped, reasoning_content=think)
        self.comps.fire("think_budget", step, bud["phase"], "retry", budget=bud["budget"], used=info["used"], stage=stage)
        if prefill:
            self.rec.md(f"> 생각이 예산 {info['limit']} 토큰에 닿음 → 그때까지의 생각을 앞채움으로 붙여 답으로 잇는다\n")
            msg = TBG.prefill(think)
            messages.append(msg)
            return msg
        if off_prefill:   # 판 180 A1: 알림 없이 — 부르는 쪽이 남은 몫 생각을 앞채움으로 붙인다
            self.rec.md(f"> 생각이 남은 몫 {info['limit']} 토큰도 넘음 → 그때까지의 생각을 앞채움으로 붙여 답으로 잇는다\n")
            return None
        self.rec.md(f"> 생각이 예산 {info['limit']} 토큰에 닿음 → 그때까지의 생각 {len(kept)}자를 넣고 다음 행동으로\n")
        messages.append({"role": "user", "content": TBG.note(self.plang, bud["budget"], kept or "(없음)")})
        return None

    def prefill_fallback(self, step: int, bud: dict, msg: dict, messages: list, why: str, status=None) -> None:
        """판 179 안전 길: 앞채움(continue)이 오류 · 빈 답 — 그 끊김을 판 174 알림 꼴로 바꿔 남은 몫으로 한 번 더 묻는다.
        4xx 오류면 서버가 앞채움 꼴을 받지 않는 것으로 보고 이 실행은 residual 로 간다."""
        _drop(messages, msg)
        if isinstance(status, int) and 400 <= status < 500:
            self.prefill_broken = True
        kept, _ = AU.kept_thought(TBG.prefill_think(msg))
        self.bump("prefill_fallbacks")
        self.rec.event("think_budget_prefill", step=step, ok=False, why=why, fallback="residual",
                       **({"status": status} if status is not None else {}), session_residual=self.prefill_broken)
        messages.append({"role": "user", "content": TBG.note(self.plang, bud["budget"], kept or "(없음)")})

    def thinkoff_fallback(self, step: int, pre: dict, src: dict, messages: list, why: str, plang: str, mt_limit, status=None) -> dict:
        """판 180 안전 길: 생각 끔 앞채움이 오류 · 빈 답 — 그 걸음은 옛 길로. 돌려줌 = {"cont": 판 171 이음 수에 더할 값, "extra": 다음 요청 덧값}.
        이음 자리(first)에서 온 앞채움이면 판 171 이음(받은 생각을 알림으로, 생각 켬), 아니면 생각 끔 + 그 길의 알림."""
        _drop(messages, pre)
        if isinstance(status, int) and 400 <= status < 500:
            self.prefill_broken = True
        self.bump("think_off_fallbacks")
        path = src.get("path")
        cont = path in ("cont_empty", "cont_length")
        self.rec.event("think_off_prefill", step=step, path=path, ok=False, why=why, fallback="continue" if cont else "think_off",
                       **({"status": status} if status is not None else {}), session_off=self.prefill_broken)
        if cont:
            kept, _ = AU.kept_thought(src.get("think") or TBG.prefill_think(pre))
            messages.append({"role": "user", "content": AU.note(plang, path, kept=kept, mt=mt_limit)})
            return {"cont": 1, "extra": {}}
        if src.get("note"):
            messages.append({"role": "user", "content": src["note"]})
        return {"cont": 0, "extra": {"thinking": False}}

    def budget_event(self, step: int, bud: dict, bstage: int, bused, resp: dict) -> None:
        self.speed.update(resp)
        m0 = ((resp.get("choices") or [{}])[0].get("message") or {})
        th = m0.get("reasoning_content") or m0.get("reasoning") or ""
        u0 = resp.get("usage") or {}
        self.rec.event("think_budget", step=step, budget=bud["budget"], phase=bud["phase"], applied=True, cut=bool(bstage),
                       cuts=bstage, used=bused if bused is not None else TBG.est(len(th)), answer_tokens=u0.get("completion_tokens"),
                       answer_think_est=TBG.est(len(th)) if bstage else None, thinking=bool(th),
                       tool_calls=len(m0.get("tool_calls") or []),
                       **{k: bud[k] for k in ("secs_cap", "speed") if k in bud})

    # ---- 도구 ----
    def steps_left(self, step: int) -> int:
        return self.max_steps - step

    def plan_hold(self, name: str, args: dict, step: int, changes: bool) -> str | None:
        """첫 쓰기 · 셸 바꿈 앞 요구 목록 문(판 173). 돌리지 않을 알림 | None."""
        if not self.rq["plan"] or self.req["planned"] or not changes:
            return None
        items = RQ.reqs(self.env.todos)
        why = "pass" if items else ("cap" if self.req["plan_n"] >= RQ.PLAN_MAX else
                                    ("steps" if self.steps_left(step) <= RQ.OPEN_STEPS else None))
        if why is not None:
            self.req["planned"] = True
            self.rec.event("req_plan", step=step, gate=why, items=len(items), tool=name)
            return None
        self.req["plan_n"] += 1
        self.bump("req_returns")
        self.rec.event("req_plan", step=step, gate="hold", items=0, tool=name, n=self.req["plan_n"])
        self.comps.fire("auto_gate", step, "first_change", "return_to_model", decision="req_plan")
        return RQ.plan_note(self.rq, self.plang, self.task)

    def reduce(self, name: str, result: str, step: int, call_id: str) -> str:
        mx = self.lr["out_max"]
        if not (mx and name in ("run_shell", "shell_output") and isinstance(result, str) and len(result) > mx):
            return result
        d = Path(self.rec.dir) / "outputs"
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"step{step:03d}-{call_id}.txt"
        p.write_text(result, encoding="utf-8")
        text, meta = LR.reduced_text(result, mx, self.plang, str(p))
        self.bump("outputs_reduced")
        self.rec.event("output_reduced", step=step, saved=str(p), **meta)
        return text

    def on_call(self, tc: dict, step: int) -> None:
        if (self.rq["evidence"] or self.rq["strict"]) and tc.get("name") == "run_shell" \
                and not tc.get("denied") and not tc.get("parse_error"):
            c = RQ.call_cmd(tc)
            self.rec.event("evidence_judge", step=step, judge=RQ.judge(c), cmd80=" ".join(c.split())[:80])
        if self.progress is not None:
            self.progress.see(tc, self.profile.workdir)

    def limit_note(self, step: int) -> str | None:
        left = self.steps_left(step)
        if (self.limit_on and self.max_steps >= 10 and left == 3 and left != STEPS_LEFT_NUDGE
                and not self.st.get("_limit_said")):
            self.st["_limit_said"] = 1
            self.rec.event("limit_note", limit="steps", left=left)
            return LR.limit_note("steps", self.plang, n=left)
        return None

    # ---- 끝내기 앞 ----
    def final_gate(self, content: str, step: int, calls: list) -> tuple[str, str] | None:
        """판 171 끝내기 앞 확인 + 판 172 엔진 시험 + 판 173 요구별 근거. 되돌릴 것이면 (종류, 알림)."""
        if not self.gate_on:
            return None
        if self.rq["evidence"]:
            asking = not self.gate["asked"] and self.gate["n"] < AU.GATE_MAX and AU.asks_person(content)
            if not asking and RQ.reqs(self.env.todos):
                return self._req_gate(step, calls)
        if self.gate["n"] >= AU.GATE_MAX:
            self.rec.event("auto_gate", step=step, gate="pass", n=self.gate["n"], why="cap", evidence_cmd=AU.evidence_cmd(calls))
            return None
        kind = note = None
        if not self.gate["asked"] and AU.asks_person(content):
            self.gate["asked"], kind, note = True, "ask", AU.note(self.plang, "gate_ask")
        elif (not self.gate["verified"] and AU.on(AU.ENV_GATE_VERIFY)
              and (self.tool_names is None or "run_shell" in self.tool_names)):
            # 할 수 없는 확인은 요구하지 않는다 — run_shell 이 없는 프로필은 확인 전체를 건너뛴다(대화 길 chat._auto_gate 와 같게)
            why = AU.evidence(calls, self.tool_names)
            if why:
                self.gate["verified"] = True
                cmds = AU.find_tests(self.profile.workdir)
                t = self._auto_test(cmds, step) if (why == "why_changed" or cmds) else None
                if t is not None and t["passed"]:
                    self.rec.event("auto_gate", step=step, gate="pass", n=self.gate["n"], evidence_cmd=t["command"][:80], by="auto_test")
                    return None
                if t is not None and not t["unavailable"]:
                    from . import hooks as HK
                    self.gate["n"] += 1
                    self.bump("gate_returns")
                    self.rec.event("auto_gate", step=step, gate="test_fail", n=self.gate["n"], command=t["command"][:80])
                    self.comps.fire("auto_gate", step, "final_answer", "return_to_model", decision="test_fail")
                    return "test", HK.feedback({"command": t["command"], "exit": t["exit"], "output": t["output"]})
                tests = AU.note(self.plang, "tests", cmds=", ".join(f"`{c}`" for c in cmds)) if cmds else ""
                kind, note = "verify", AU.note(self.plang, "gate_verify", why=AU.note(self.plang, why), tests=tests)
                self.rec.event("auto_gate_tests", step=step, found=cmds)
        if kind is None:
            self.rec.event("auto_gate", step=step, gate="pass", n=self.gate["n"], evidence_cmd=AU.evidence_cmd(calls))
            return None
        self.gate["n"] += 1
        self.bump("gate_returns")
        self.rec.event("auto_gate", step=step, gate=kind, n=self.gate["n"])
        self.comps.fire("auto_gate", step, "final_answer", "return_to_model", decision=kind)
        return kind, note

    def _auto_test(self, cmds: list, step: int) -> dict | None:
        if not (self.autotest_on and cmds) or self.gate["tested"]:
            return None
        self.gate["tested"] = True
        t = LR.run_test(cmds[0], self.profile.workdir, LR.TEST_TIMEOUT)   # run 길에는 시간 예산이 없다
        self.bump("auto_tests")
        self.rec.event("auto_test", step=step, **{k: t[k] for k in ("command", "exit", "passed", "unavailable", "seconds")},
                       output=t["output"][-1500:])
        return t

    def _req_gate(self, step: int, calls: list) -> tuple[str, str] | None:
        stt = RQ.status(self.env.todos, calls, self.rq["strict"])
        base = dict(total=stt["total"], open=stt["open"], missing=stt["without"], n=self.req["ev_n"])
        if not stt["without"]:
            self.rec.event("req_evidence", step=step, gate="pass", **base)
            self.rec.event("auto_gate", step=step, gate="pass", n=self.gate["n"], evidence_cmd=AU.evidence_cmd(calls), by="req")
            return None
        why = "cap" if self.req["ev_n"] >= RQ.EVIDENCE_MAX else ("steps" if self.steps_left(step) <= RQ.OPEN_STEPS else None)
        if why is not None:
            self.rec.event("req_evidence", step=step, gate=why, **base)
            self.rec.event("auto_gate", step=step, gate="pass", n=self.gate["n"], why=why, evidence_cmd=AU.evidence_cmd(calls))
            return None
        self.req["ev_n"] += 1
        self.bump("req_returns")
        self.rec.event("req_evidence", step=step, gate="return", **{**base, "n": self.req["ev_n"]})
        self.comps.fire("auto_gate", step, "final_answer", "return_to_model", decision="req_evidence")
        return "req", RQ.evidence_note(self.rq, self.plang, stt["missing"], self.task, with_extra=self.req["ev_n"] == 1)

    # ---- 접기 ----
    def compactor_extra(self, window: int) -> dict:
        return LR.compactor_args(self.lr, window) or {}

    def after_compact(self, messages: list, step: int) -> None:
        if self.progress is None:
            return
        todos = list(self.env.todos or [])
        self.progress.write(todos, self.plang, step)
        if not LR._on(LR.ENV_PROGRESS_NOTE):   # SW-52: 노트를 user 말로 넣지 않는다
            self.rec.event("progress_note", step=step, why="compact", skipped="flag")
            return
        body = self.progress.text(todos, self.plang, 0)
        if body == self._last_note:
            return
        self._last_note = body
        from . import reflect as RF
        RF.append_user(messages, self.progress.text(todos, self.plang, step))
        self.bump("progress_notes")
        self.rec.event("progress_note", step=step, why="compact", todos=len(todos), checks=len(self.progress.checks))

    # ---- 끝 ----
    def close(self, steps: int, calls: list) -> dict:
        if self.progress is not None:
            self.progress.write(list(self.env.todos or []), self.plang, steps)
        if self.rq["check_dir"]:
            self.rec.event("check_dir", path=self.rq["check_dir"], files=RQ.check_files(self.rq["check_dir"]))
        out = {k: v for k, v in self.st.items() if not k.startswith("_") and v}
        if self.tbg["budget"]:
            out["think_cuts"] = self.st.get("think_cuts", 0)
        if self.rq["kinds"]:
            stt = RQ.status(self.env.todos, calls, self.rq["strict"])
            out["reqs"] = {"total": stt["total"], "with_evidence": stt["with_evidence"], "without": stt["without"]}
        if self.un:
            out["autonomy"] = {"run": self.run_on, "gate": self.gate_on, "lang": self.plang, "compact_at": self.lr["at"], "compact_off": self.lr["off"],
                               "out_max": self.lr["out_max"], "progress": self.progress is not None,
                               **({"reqloop": {k: v for k, v in self.rq.items() if k not in ("any", "kinds")}} if self.rq["any"] else {}),
                               **({"think_budget": {"budget": self.tbg["budget"], "time": self.tbg["time"]}} if self.tbg["budget"] else {})}
        return out
