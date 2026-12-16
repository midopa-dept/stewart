"""SW-55: stewart 를 표준 ACP(Agent Client Protocol) 에이전트로 — `stewart acp`(stdio JSON-RPC 2.0, 한 줄에 메시지 하나).

ACP 클라이언트(에디터 · 에이전트 관리 앱)가 띄운다.

- 받는 요청: initialize · authenticate · session/new · session/prompt · session/close · session/set_model. 알림: session/cancel.
- SW-58: 모델 목록(표준 SessionModelState, 지금은 한 줄)을 session/new 응답 models 와 initialize 응답 _meta.modelState 에 싣는다
  (클라이언트 피커의 목록 찾기).
- SW-64: `--models <toml>` 이면 여러 줄(줄마다 modelId · name · profile · backend, 기본 줄은 toml 의 default).
  session/set_model 은 그 세션의 profile/backend 를 바꾼다 — 첫 prompt 전이면 새 값으로 ChatSession 을 만들고,
  이미 있으면 다음 prompt 때 갈아 끼운다(같은 프로필 = 백엔드만 교체 ChatSession.switch_backend, 다른 프로필 = 이력을 넘겨 다시 만듦).
  대화 이력은 유지한다. --models 가 없으면 SW-58 한 줄 그대로.
  그 밖 요청은 -32601(Method not found), 모르는 알림은 버린다.
- session/new 하나 = ChatSession 하나(작업 폴더 = cwd, 기록은 Recorder 그대로). 차례는 일꾼 스레드에서 돈다(허브 메인 대화와 같은 꼴).
- 흘려보내기(session/update): 본문 조각 → agent_message_chunk, 생각 조각 → agent_thought_chunk, 도구 → tool_call · tool_call_update.
- 권한: chat 의 확인 질문(실행할까 · 작업 폴더 밖 · 설정 폴더 · 단계 더)을 session/request_permission 으로 묻는다.
- 끊기: session/cancel → 받는 중인 응답을 끊고(backend.abort_streams, 세션 범위) 단계 경계에서 차례를 닫는다 → stopReason cancelled.
- stdout 은 프로토콜 전용이다. 엔진 · 라이브러리가 찍는 글은 stderr 로 돌린다.
- 클라이언트에 따라 고정 인자(`--acp` · `acp` 등)를 뒤에 붙이고 `--version` 으로 판을 본다. 모르는 인자는 버리고, `--version` 은 숫자 없는 한 줄
  (점 든 판 번호를 찍으면 그 에이전트 자리의 최소 판과 견주어 막힐 수 있다 — 못 읽으면 unknown 으로 통과).
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import threading
from pathlib import Path

from .chat import UI

PROTOCOL_VERSION = 1
RESULT_MAX = 4000          # tool_call_update 에 싣는 도구 결과 글 상한(전체는 기록에 남는다)
TITLE_MAX = 200
VERSION_LINE = "stewart acp"   # 숫자를 넣지 않는다(위 docstring)

KINDS = {"read_file": "read", "view_image": "read", "list_dir": "search", "glob": "search", "search": "search",
         "doc_search": "search", "web_search": "search", "write_file": "edit", "edit_file": "edit", "multi_edit": "edit",
         "notebook_edit": "edit", "run_shell": "execute", "run_code": "execute", "shell_output": "execute", "shell_kill": "execute",
         "web_fetch": "fetch"}
STOP = {"answered": "end_turn", "asked": "end_turn", "interrupted": "cancelled", "max_steps": "max_turn_requests"}
OPTIONS = [{"optionId": "allow", "name": "허용", "kind": "allow_once"},
           {"optionId": "reject", "name": "거부", "kind": "reject_once"}]

E_PARSE, E_REQUEST, E_METHOD, E_PARAMS, E_INTERNAL = -32700, -32600, -32601, -32602, -32603
E_BUSY = -32000
# SW-58: 클라이언트 피커가 읽는 모델 목록 한 줄의 기본값(stewart acp --model-id · --model-name 으로 바꾼다).
# 비워 두면 실제로 쓰는 프로필 · 모드에서 만든다(stewart-<프로필>, "stewart · <프로필> · <모드>") — 권한을 따로 단정하지 않는다.
MODEL_ID, MODEL_NAME = None, None


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


class Conn:
    """JSON-RPC 한 줄 쓰기(잠금) + 에이전트가 거는 요청의 답 기다리기."""

    def __init__(self, out):
        self.out = out
        self._lock = threading.Lock()
        self._n = 0
        self._wait: dict = {}
        self.closed = threading.Event()

    def send(self, obj: dict) -> None:
        line = json.dumps(obj, ensure_ascii=False)
        with self._lock:
            try:
                self.out.write(line + "\n")
                self.out.flush()
            except (OSError, ValueError):   # 클라이언트가 이미 닫았다
                self.closed.set()

    def notify(self, method: str, params: dict) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def respond(self, rid, result: dict) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "result": result})

    def error(self, rid, code: int, message: str) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})

    def request(self, method: str, params: dict, cancel: threading.Event) -> dict | None:
        """답(result)을 기다린다. 클라이언트가 닫으면 EOFError, 오류 답이면 None. cancel 이 서면 None(부른 쪽이 끊기로 다룬다)."""
        with self._lock:
            self._n += 1
            rid = f"stewart-{self._n}"
            box = {"ev": threading.Event(), "msg": None}
            self._wait[rid] = box
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        try:
            while not box["ev"].wait(0.05):
                if self.closed.is_set():
                    raise EOFError
                if cancel.is_set():   # 클라이언트는 cancel 뒤 이 요청에 cancelled 로 답해야 하지만, 늦어도 기다리지 않는다
                    return None
        finally:
            with self._lock:
                self._wait.pop(rid, None)
        msg = box["msg"] or {}
        return msg.get("result") if isinstance(msg.get("result"), dict) else None

    def on_response(self, msg: dict) -> None:
        with self._lock:
            box = self._wait.get(msg.get("id"))
        if box is not None:
            box["msg"] = msg
            box["ev"].set()


class AcpUI(UI):
    """chat.UI 자리: 화면 대신 session/update 알림으로 흘려보낸다."""
    full_narration = True   # 도구와 함께 온 글도 줄이지 않고 그대로

    def __init__(self, conn: Conn, sid: str, cancel: threading.Event):
        super().__init__(out=io.StringIO(), color=False)
        self.conn, self.sid, self.cancel = conn, sid, cancel
        self._n = 0
        self._cur: dict | None = None
        self._args: dict | None = None
        self._streamed = False

    def _upd(self, update: dict) -> None:
        self.conn.notify("session/update", {"sessionId": self.sid, "update": update})

    def _text(self, kind: str, text: str) -> None:
        self._upd({"sessionUpdate": kind, "content": {"type": "text", "text": text}})

    # 화면 글(dim · info)은 버리고, 경고만 stderr 에 남긴다(stdout 은 프로토콜 전용)
    def say(self, s: str = "") -> None:
        pass

    def warn(self, s: str) -> None:
        print(s, file=sys.stderr, flush=True)
        if self._cur is not None and s.strip():   # 돌리지 않은 호출(거부 · 막힘)의 까닭 — 열린 tool_call 을 닫을 때 싣는다
            self._cur["note"] = s.strip()

    def finish_open(self) -> None:
        """tool_result 없이 지나간 호출(거부 · 막힘 · 끊김)을 failed 로 닫는다 — 클라이언트 카드가 '도는 중'으로 남지 않게."""
        cur, self._cur, self._args = self._cur, None, None
        if cur is not None:
            self._upd({"sessionUpdate": "tool_call_update", "toolCallId": cur["id"], "status": "failed",
                       "content": [{"type": "content", "content": {"type": "text", "text": cur.get("note") or "실행하지 않았다"}}]})

    def assistant(self, s: str) -> None:
        self.finish_open()
        if s:
            self._text("agent_message_chunk", s if s.endswith("\n") else s + "\n")

    def stream_start(self) -> None:
        self.finish_open()
        self._streamed = False

    def stream_piece(self, text: str, think: str) -> None:
        if self.cancel.is_set():
            raise KeyboardInterrupt
        if think:
            self._text("agent_thought_chunk", think)
        if text:
            self._streamed = True
            self._text("agent_message_chunk", text)

    def stream_end(self) -> bool:
        if self._streamed:
            self._text("agent_message_chunk", "\n")
        return self._streamed

    def call_context(self, name: str, args: dict) -> None:
        self._args = dict(args) if isinstance(args, dict) else None

    def tool(self, name: str, summary: str) -> None:
        self.finish_open()
        self._n += 1
        self._cur = {"id": f"{self.sid[:12]}-t{self._n}", "name": name, "diff": None}
        self._upd({"sessionUpdate": "tool_call", "toolCallId": self._cur["id"],
                   "title": f"{name} {summary}".strip()[:TITLE_MAX], "kind": KINDS.get(name, "other"), "status": "in_progress",
                   "rawInput": {"tool": name, "summary": summary}})

    def diff(self, lines: list[str]) -> None:
        if self._cur is not None:
            self._cur["diff"] = list(lines)

    def tool_result(self, tc: dict) -> None:
        cur, self._cur, self._args = self._cur, None, None
        if cur is None:
            return
        body = str(tc.get("result") or "")
        if len(body) > RESULT_MAX:
            body = body[:RESULT_MAX] + f"\n…(전체 {len(body)}자, 기록에 남음)"
        if cur["diff"]:
            body = "```diff\n" + "\n".join(cur["diff"]) + "\n```\n" + body
        self._upd({"sessionUpdate": "tool_call_update", "toolCallId": cur["id"],
                   "status": "completed" if tc.get("ok") else "failed",
                   "content": [{"type": "content", "content": {"type": "text", "text": body}}]})

    def take_interjections(self) -> list[str]:
        if self.cancel.is_set():
            raise KeyboardInterrupt     # 단계 경계에서 끊기(chat.turn 이 interrupted 로 닫는다)
        return []

    def ask(self, prompt: str) -> str:
        """확인 질문 → session/request_permission. allow = "y", reject = "n". 클라이언트 cancelled 는 EOFError(chat 은 거부로 다룬다),
        session/cancel 로 끊긴 것이면 KeyboardInterrupt(차례를 닫는다)."""
        if self.cancel.is_set():
            raise KeyboardInterrupt
        cur = self._cur or {"id": f"{self.sid[:12]}-q{self._n + 1}", "name": ""}
        lines = [l for l in prompt.strip().splitlines() if l.strip()]
        params = {"sessionId": self.sid, "options": OPTIONS,
                  "toolCall": {"toolCallId": cur["id"], "title": (lines[0].strip() if lines else "확인")[:TITLE_MAX],
                               "kind": KINDS.get(cur.get("name") or "", "other"), "status": "pending",
                               "rawInput": self._args or {},
                               "content": [{"type": "content", "content": {"type": "text", "text": prompt.strip()}}]}}
        res = self.conn.request("session/request_permission", params, self.cancel)
        if self.cancel.is_set():
            raise KeyboardInterrupt
        out = (res or {}).get("outcome") or {}
        if out.get("outcome") == "selected":
            return "y" if out.get("optionId") == "allow" else "n"
        raise EOFError


class _Session:
    def __init__(self, sid: str, sess, ui: AcpUI, cancel: threading.Event, profile=None, backend=None, model_id=None, cwd=None):
        self.sid, self.sess, self.ui, self.cancel = sid, sess, ui, cancel
        self.profile, self.backend = profile, backend   # SW-58: ChatSession 은 첫 prompt 때 만든다(sess 가 None 인 동안)
        self.model_id, self.cwd = model_id, cwd          # SW-64: 고른 줄(set_model) — ChatSession 에 실린 줄은 applied
        self.applied = model_id
        self.thread: threading.Thread | None = None
        self.busy = threading.Lock()


def load_models(path: str) -> tuple[list[dict], str]:
    """SW-64: --models toml → (줄 목록, 기본 modelId).

    default = "presto-ro"
    [[models]]
    id = "presto-ro"            # 피커의 modelId
    name = "presto-ro · 예산 1024"
    profile = "ro.toml"         # 이름 또는 경로(상대 경로는 이 toml 의 폴더 기준). 없으면 --profile
    backend = "local-fast"      # backends 표의 이름. 없으면 --backend(그것도 없으면 프로필 · 표 기본)
    """
    import tomllib
    f = Path(path)
    data = tomllib.loads(f.read_text(encoding="utf-8"))
    rows = data.get("models")
    if not isinstance(rows, list) or not rows:
        raise ValueError("[[models]] 줄이 없다")
    out: list[dict] = []
    for i, m in enumerate(rows, 1):
        if not isinstance(m, dict):
            raise ValueError(f"{i}번째 줄이 표가 아니다")
        mid, name = m.get("id"), m.get("name", m.get("id"))
        prof, bk = m.get("profile"), m.get("backend")
        if not isinstance(mid, str) or not mid.strip() or not isinstance(name, str) or not name.strip():
            raise ValueError(f"{i}번째 줄: id · name 은 빈 글이 아니어야 한다")
        if any(x is not None and (not isinstance(x, str) or not x.strip()) for x in (prof, bk)):
            raise ValueError(f"{i}번째 줄({mid}): profile · backend 는 글이다")
        if any(o["modelId"] == mid for o in out):
            raise ValueError(f"id 가 겹친다: {mid}")
        if prof and ("/" in prof or prof.endswith(".toml")) and not os.path.isabs(prof):
            prof = str((f.parent / prof).resolve())
        out.append({"modelId": mid, "name": name, "profile": prof, "backend": bk})
    default = data.get("default", out[0]["modelId"])
    if default not in [o["modelId"] for o in out]:
        raise ValueError(f"default 가 줄에 없다: {default!r}")
    return out, default


def prompt_text(blocks) -> str:
    """ACP ContentBlock 목록 → 한 덩어리 글. 그림 · 소리는 받지 않는다(promptCapabilities 에 알리지 않는다)."""
    if not isinstance(blocks, list):
        raise RpcError(E_PARAMS, "prompt 는 ContentBlock 목록이다")
    parts, said = [], False
    for b in blocks:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "text" and isinstance(b.get("text"), str):
            parts.append(b["text"])
            said = said or bool(b["text"].strip())
        elif t == "resource_link":
            parts.append(f"[{b.get('name') or b.get('uri')}]({b.get('uri')})")
            said = True
        elif t == "resource" and isinstance(b.get("resource"), dict):
            said = True
            r = b["resource"]
            if isinstance(r.get("text"), str):
                parts.append(f"```{r.get('uri') or ''}\n{r['text']}\n```")
            else:
                parts.append(f"[첨부 {r.get('uri') or ''}]")
        elif t in ("image", "audio"):
            parts.append(f"[{t} 첨부는 받지 않았다]")
    text = "\n\n".join(p for p in parts if p)
    if not said:   # 그림 · 소리뿐이면 받을 글이 없다
        raise RpcError(E_PARAMS, "prompt 에 글이 없다")
    return text


class AcpServer:
    def __init__(self, out, profile: str = "chat", backend: str | None = None, mode: str = "edits", runs_dir: str | None = None,
                 stream: bool = True, model_id: str | None = MODEL_ID, model_name: str | None = MODEL_NAME,
                 models: list[dict] | None = None, default_model: str | None = None):
        self.conn = Conn(out)
        self.profile, self.backend, self.mode, self.stream = profile, backend, mode, stream
        self.multi = bool(models)   # SW-64: --models 여러 줄. 없으면 SW-58 한 줄(profile · backend = 명령줄 값)
        pname = Path(profile).stem if profile else "chat"
        model_id = model_id or f"stewart-{pname}"            # 피커 이름은 실제 프로필 · 모드 그대로(권한 단정 없음)
        model_name = model_name or f"stewart · {pname} · {mode}"
        self.lines = list(models) if models else [{"modelId": model_id, "name": model_name, "profile": None, "backend": None}]
        self.model_id = default_model if models else model_id
        if self.model_id not in [m["modelId"] for m in self.lines]:
            raise ValueError(f"기본 모델이 목록에 없다: {self.model_id!r}")
        if runs_dir is None:
            from .config import DEFAULT_RUNS_DIR
            runs_dir = os.environ.get("STEWART_RUNS_DIR") or str(DEFAULT_RUNS_DIR)
        self.runs_dir = runs_dir
        self.sessions: dict[str, _Session] = {}
        self._lock = threading.Lock()

    # ---- 받기 ----
    def serve(self, inp) -> None:
        """한 줄에 메시지 하나. 입력이 닫히면 도는 차례를 끊고 세션을 닫는다."""
        try:
            for raw in inp:
                line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
                if line.strip():
                    self.feed(line)
        finally:
            self.conn.closed.set()
            self.shutdown()

    def feed(self, line: str) -> None:
        try:
            msg = json.loads(line)
        except ValueError:
            self.conn.error(None, E_PARSE, "JSON 이 아니다")
            return
        if not isinstance(msg, dict):
            self.conn.error(None, E_REQUEST, "JSON-RPC 객체가 아니다")
            return
        if "method" not in msg:   # 우리가 건 요청(session/request_permission)의 답
            self.conn.on_response(msg)
            return
        rid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        is_req = "id" in msg
        try:
            if method == "session/cancel":
                self._cancel(params)
                return
            if not is_req:
                return   # 모르는 알림은 버린다
            h = {"initialize": self._initialize, "authenticate": lambda p: {}, "session/new": self._new,
                 "session/close": self._close, "session/set_model": self._set_model}.get(method)
            if method == "session/prompt":
                self._prompt(rid, params)
                return
            if h is None:
                raise RpcError(E_METHOD, f"Method not found: {method}")
            self.conn.respond(rid, h(params))
        except RpcError as e:
            if is_req:
                self.conn.error(rid, e.code, e.message)
        except Exception as e:   # noqa: BLE001 — 한 요청의 오류로 서버가 죽지 않게
            if is_req:
                self.conn.error(rid, E_INTERNAL, f"{type(e).__name__}: {e}")

    # ---- 메서드 ----
    def _initialize(self, p: dict) -> dict:
        from . import __version__
        pv = p.get("protocolVersion")
        if not isinstance(pv, int) or isinstance(pv, bool):
            raise RpcError(E_PARAMS, "protocolVersion 은 정수다")
        return {"protocolVersion": min(pv, PROTOCOL_VERSION),
                "agentCapabilities": {"loadSession": False,
                                      "promptCapabilities": {"image": False, "audio": False, "embeddedContext": True},
                                      "mcpCapabilities": {"http": False, "sse": False},
                                      "sessionCapabilities": {"close": {}}},
                "authMethods": [], "agentInfo": {"name": "stewart", "title": "stewart", "version": __version__},
                "_meta": {"modelState": self.models()}}   # SW-58: initialize 꼴 목록 찾기(grok 자리)가 읽는 곳

    def models(self, current: str | None = None) -> dict:
        """표준 ACP SessionModelState — 피커가 읽는 모델 목록. current 가 없으면 기본 줄."""
        return {"currentModelId": current or self.model_id,
                "availableModels": [{"modelId": m["modelId"], "name": m["name"]} for m in self.lines]}

    def _line(self, mid) -> dict | None:
        return next((m for m in self.lines if m["modelId"] == mid), None)

    def _resolve(self, line: dict, cwd: str):
        from .cli import resolve
        from .config import ConfigError
        try:
            return resolve(line["profile"] or self.profile, line["backend"] or self.backend, cwd)
        except (ConfigError, OSError, ValueError) as e:
            raise RpcError(E_INTERNAL, f"stewart 설정 오류: {e}") from None

    def _set_model(self, p: dict) -> dict:
        s = self._get(p)
        line = self._line(p.get("modelId"))
        if line is None:
            raise RpcError(E_PARAMS, f"목록에 없는 modelId: {p.get('modelId')!r}")
        if not self.multi:
            return {}
        # SW-64: 값만 바꿔 두고 ChatSession 에는 다음 prompt 때 싣는다(차례가 도는 중이어도 그 차례는 옛 값으로 끝난다)
        s.profile, s.backend = self._resolve(line, s.cwd)
        s.model_id = line["modelId"]
        return {"_meta": {"modelState": self.models(s.model_id)}}

    def _new(self, p: dict) -> dict:
        cwd = p.get("cwd")
        if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
            raise RpcError(E_PARAMS, f"cwd 는 있는 폴더의 절대 경로다: {cwd!r}")
        profile, backend = self._resolve(self._line(self.model_id), cwd)
        import uuid
        sid = "stw-" + uuid.uuid4().hex
        cancel = threading.Event()
        ui = AcpUI(self.conn, sid, cancel)
        with self._lock:   # SW-58: 피커의 목록 찾기는 session/new 뒤 버린다 — 기록 폴더를 남기지 않게 ChatSession 은 첫 prompt 때
            self.sessions[sid] = _Session(sid, None, ui, cancel, profile, backend, self.model_id, cwd)
        return {"sessionId": sid, "models": self.models()}

    def _ensure(self, s: _Session) -> None:
        from .chat import ChatSession
        from .record import Recorder
        if s.sess is None:
            rec = Recorder(Path(self.runs_dir), "acp-" + s.profile.name)
            s.sess = ChatSession(s.profile, s.backend, rec, ui=s.ui, stream=self.stream, mode=self.mode, default_mode="edits")
            s.applied = s.model_id
        elif s.applied != s.model_id:   # SW-64: set_model 뒤 첫 prompt
            old = s.sess
            if Path(old.profile.path).resolve() == Path(s.profile.path).resolve():
                old.switch_backend(s.backend, s.model_id)
            else:   # 프로필(도구 · 지시문)이 다르면 이력을 넘겨 다시 만든다 — 기록은 새 폴더(resumed_from = 옛 폴더)
                rec = Recorder(Path(self.runs_dir), "acp-" + s.profile.name)
                s.sess = ChatSession(s.profile, s.backend, rec, ui=s.ui, stream=self.stream, mode=self.mode, default_mode="edits",
                                     history=old.messages, resumed_from=old.rec.dir.name)
                try:
                    old.close()
                except Exception:   # noqa: BLE001
                    pass
            s.applied = s.model_id

    def _get(self, p: dict) -> _Session:
        s = self.sessions.get(p.get("sessionId"))
        if s is None:
            raise RpcError(E_PARAMS, f"모르는 sessionId: {p.get('sessionId')!r}")
        return s

    def _prompt(self, rid, p: dict) -> None:
        s = self._get(p)
        text = prompt_text(p.get("prompt"))
        if not s.busy.acquire(blocking=False):
            raise RpcError(E_BUSY, "이 세션은 이미 차례를 돌고 있다")
        try:
            self._ensure(s)
        except BaseException:
            s.busy.release()
            raise
        s.cancel.clear()
        s.thread = threading.Thread(target=self._run_turn, args=(s, rid, text), daemon=True, name=f"acp-{s.sid[:12]}")
        s.thread.start()

    def _run_turn(self, s: _Session, rid, text: str) -> None:
        from .backend import set_abort_scope
        set_abort_scope(s.sid)   # session/cancel 은 이 세션의 응답만 끊는다
        try:
            try:
                reason = s.sess.turn(text)
            finally:
                s.ui.finish_open()
            stop = "cancelled" if s.cancel.is_set() else STOP.get(reason, "end_turn")
            if stop == "end_turn" and reason not in STOP:
                s.ui._text("agent_message_chunk", f"\n(차례 끝: {reason})\n")
            self.conn.respond(rid, {"stopReason": stop})
        except Exception as e:   # noqa: BLE001
            self.conn.error(rid, E_INTERNAL, f"{type(e).__name__}: {e}")
        finally:
            s.busy.release()

    def _cancel(self, p: dict) -> None:
        s = self.sessions.get(p.get("sessionId"))
        if s is None or not s.busy.locked():
            return
        s.cancel.set()
        from .backend import abort_streams
        try:
            abort_streams(s.sid)
        except Exception:   # noqa: BLE001
            pass

    def _close(self, p: dict) -> dict:
        s = self._get(p)
        self._stop(s)
        with self._lock:
            self.sessions.pop(s.sid, None)
        return {}

    def _stop(self, s: _Session, wait_s: float = 10.0) -> None:
        if s.busy.locked():
            self._cancel({"sessionId": s.sid})
        if s.thread is not None:
            s.thread.join(wait_s)
        try:
            if s.sess is not None:
                s.sess.close()
        except Exception:   # noqa: BLE001
            pass

    def shutdown(self) -> None:
        with self._lock:
            ss = list(self.sessions.values())
            self.sessions.clear()
        for s in ss:
            self._stop(s, wait_s=5.0)


def main(argv: list[str]) -> int:
    if "--version" in argv:
        print(VERSION_LINE)
        return 0
    ap = argparse.ArgumentParser(prog="stewart acp", description="ACP(Agent Client Protocol) 에이전트로 stdio 에서 돈다",
                                 allow_abbrev=False)   # 클라이언트 인자(--model 등)가 줄임말로 우리 손잡이에 붙지 않게
    ap.add_argument("-p", "--profile", default="chat")
    ap.add_argument("--backend")
    ap.add_argument("--mode", choices=["auto", "edits", "ask", "plan"], default="edits")
    ap.add_argument("--runs-dir")
    ap.add_argument("--stream", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--model-id", default=MODEL_ID, help="피커에 보일 모델 id(한 줄, 기본 stewart-<프로필>)")
    ap.add_argument("--model-name", default=MODEL_NAME, help="피커에 보일 모델 이름(기본 'stewart · <프로필> · <모드>')")
    ap.add_argument("--models", help="모델 목록 toml(여러 줄 · 줄마다 profile · backend). 주면 --model-id · --model-name 은 쓰지 않는다")
    a, _rest = ap.parse_known_args(argv)   # 클라이언트가 붙이는 고정 인자(--acp · acp 등)는 버린다
    models, default_model = None, None
    if a.models:   # 시작할 때 틀린 목록은 바로 알린다(피커에 빈 목록이 뜨지 않게)
        try:
            models, default_model = load_models(a.models)
            from .config import load_backends
            names = load_backends()[0]
            miss = [m["backend"] for m in models if m["backend"] and m["backend"] not in names]
            if miss:
                raise ValueError(f"backends 표에 없는 이름: {', '.join(miss)}")
        except Exception as e:   # noqa: BLE001
            print(f"stewart acp --models: {type(e).__name__}: {e}", file=sys.stderr)
            return 2
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)   # 프로토콜 전용 stdout
    os.dup2(2, 1)                 # fd 1(자식 프로세스 · C 확장 출력 포함)은 stderr 로
    sys.stdout = sys.stderr
    srv = AcpServer(proto, profile=a.profile, backend=a.backend, mode=a.mode, runs_dir=a.runs_dir, stream=a.stream,
                    model_id=a.model_id, model_name=a.model_name, models=models, default_model=default_model)
    srv.serve(sys.stdin.buffer)
    return 0
