"""판 169 가5: 영어판 지시문·도구 설명 — 전역 prompt_lang = ko(기본) | en.

키 일치 시험: 두 판의 도구 이름·인자·enum·필수 칸이 같고, 설명만 다르다. 고정 지시문 줄·도구 설명이 빠짐없이 옮겨졌다.
옮긴 글이 영문 식별자(도구·인자 이름, 값)와 기계가 읽는 한국어 낱말을 그대로 지닌다(뜻을 바꾸지 않았는지 보는 기계 쪽 문).
"""

import dataclasses
import io
import json
import os
import re
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from stewart import chat as C, promptlang as PL, prompt_en as EN
from stewart.config import REPO_ROOT, Backend, load_profile, top_choice
from stewart.record import Recorder

PROFILES = sorted(p.stem for p in (REPO_ROOT / "profiles").glob("*.toml"))
KEEP = ["판정: 통과", "판정: 실패", "사용자 할 일:", "남은 검색", "검색 한도 도달", "미확정:", "'미확인'", "아직 아님", "kind=긴급", "대체",
        "확인 못 함", "열린 사용자 할 일", "사람 손:", "외부 질문 카드", "[복사]", "[엔진]"]
ASCII = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
HANG = re.compile(r"[가-힣]")
COMMON = {"e", "g", "id", "a", "I"}   # 영어 글에서만 생기는 짧은 낱말은 원문 대조에서 뺀다


def clean_env():
    """빈 HOME · 빈 XDG_* — 사용자 설정(hub.toml·backends·프로필·기억)을 읽지 않게."""
    h = tempfile.mkdtemp()
    return {"HOME": h, "XDG_CONFIG_HOME": f"{h}/c", "XDG_STATE_HOME": f"{h}/s", "XDG_DATA_HOME": f"{h}/d", "XDG_CACHE_HOME": f"{h}/k",
            "STEWART_MEMORY_DIR": tempfile.mkdtemp(), "STEWART_SKILLS_DIR": tempfile.mkdtemp(), "STEWART_HUB_CONFIG": "",
            "STEWART_BACKENDS": f"{h}/none.toml", "STEWART_PROFILES_DIR": f"{h}/profiles"}


def session(name, hub=False, lang="ko", raw=None, keep=False):
    from stewart import hubtools as HT
    tmp = Path(tempfile.mkdtemp())
    with mock.patch.dict(os.environ, {**clean_env(), PL.ENV: lang}):
        p = dataclasses.replace(load_profile(name), workdir=tmp)
        if raw:
            p = dataclasses.replace(p, raw={**(p.raw or {}), **raw})
        s = C.ChatSession(p, Backend("x", "http://127.0.0.1:9/v1", "m", "-", 100000, vision=True), Recorder(tmp / "r", "x"),
                          C.UI(out=io.StringIO(), color=False), stream=False, mode="auto",
                          extra_tools=(HT.DEFINITIONS, None) if hub else None)
    if not keep:
        s.rec._ev.close()
    return s


def blank(o):
    if isinstance(o, dict):
        return {k: ("" if k == "description" else blank(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [blank(x) for x in o]
    return o


def _descs(o):
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "description" and isinstance(v, str):
                yield v
            else:
                yield from _descs(v)
    elif isinstance(o, list):
        for x in o:
            yield from _descs(x)


def tokens(s):
    return {t for t in ASCII.findall(s) if t not in COMMON}


class TPairs(unittest.TestCase):
    """표 자체: 원문의 영문 식별자·지킬 낱말이 영어판에도 있다, 영어판에 한글이 거의 없다."""

    def check_pair(self, ko, en):
        miss = tokens(ko) - tokens(en)
        self.assertFalse(miss, f"영문 식별자가 빠짐 {miss}: {ko[:60]}")
        for k in KEEP:
            if k in ko:
                self.assertIn(k, en, f"지킬 낱말 {k!r} 이 빠짐: {ko[:60]}")
        for ph in re.findall(r"\{[a-z_]+\}", ko):
            self.assertIn(ph, en)

    def test_descs(self):
        for ko, en in EN.DESCS.items():
            self.check_pair(ko, en)

    def test_lines(self):
        for ko, en in {**EN.LINES, **PL.EXTRA_LINES}.items():
            self.check_pair(ko, en)
            self.assertEqual(len(ko) - len(ko.lstrip(" ")), len(en) - len(en.lstrip(" ")), f"들여쓰기: {ko[:40]}")

    def test_mostly_english(self):
        ko = sum(len(HANG.findall(k)) for k in EN.DESCS) + sum(len(HANG.findall(k)) for k in EN.LINES)
        en = sum(len(HANG.findall(v)) for v in EN.DESCS.values()) + sum(len(HANG.findall(v)) for v in EN.LINES.values())
        self.assertLess(en, ko * 0.08, (en, ko))   # 남는 한글은 지킬 낱말·사람이 할 말의 예뿐


class TCoverage(unittest.TestCase):
    def test_fixed_sources_all_lines(self):
        from stewart import board as BD, delegate as DG, hubmain as HM, slim as SL
        texts = {f"profile:{n}": tomllib.loads((REPO_ROOT / "profiles" / f"{n}.toml").read_text(encoding="utf-8")).get("system", "")
                 for n in PROFILES}
        texts.update({"HUB_MAIN_NOTE": HM.HUB_MAIN_NOTE, "board.NOTE": BD.NOTE, "board.WORKER_NOTE": BD.WORKER_NOTE,
                      "delegate.WORKER_NOTE": DG.WORKER_NOTE, "slim.SYSTEM": SL.SYSTEM})
        for where, t in texts.items():
            self.assertEqual(PL.missing(t)["lines"], [], where)

    def test_defs_same_but_descriptions(self):
        for name in PROFILES:
            for hub in (False, True):
                ko, en = session(name, hub, "ko"), session(name, hub, "en")
                self.assertEqual(PL.missing(tool_defs=ko._all_defs)["descs"], [], f"{name} hub={hub}")
                self.assertEqual(blank(ko._all_defs), blank(en._all_defs), f"{name} hub={hub}")   # 이름·인자·enum·필수 칸 같음
                self.assertEqual(ko.tool_names, en.tool_names)
                en_vals = set(EN.DESCS.values())
                for d in _descs(en._all_defs):
                    self.assertTrue(d in en_vals or not HANG.search(d), d[:60])   # 영어판 설명은 모두 표의 영어 값
                if ko._all_defs:
                    self.assertNotEqual(json.dumps(ko._all_defs, ensure_ascii=False), json.dumps(en._all_defs, ensure_ascii=False))

    def test_system_ends_with_korean_reply_line(self):
        for name in ("chat", "talk", "code"):
            ko, en = session(name, False, "ko"), session(name, False, "en")
            self.assertTrue(ko.system.rstrip().endswith("사람에게 하는 말은 한국어로 쓴다. 코드·파일 이름·명령은 원문 그대로 둔다."), name)
            self.assertTrue(en.system.rstrip().endswith("Write everything you say to the person in Korean. "
                                                        "Keep code, file names and commands as they are."), name)
            self.assertEqual(en.messages[0]["content"], en.system)
            self.assertEqual(en.meta.get("prompt_lang"), "en")
            self.assertNotIn("prompt_lang", ko.meta)
            left = PL.missing(en.system)["lines"]
            fixed = [ln for ln in left if ln in EN.LINES or ln in PL.EXTRA_LINES]
            self.assertEqual(fixed, [], name)

    def test_off_tools_line_template(self):
        en = session("talk", True, "en")
        off = [ln for ln in en.system.split("\n") if ln.startswith("Tools that are off")]
        self.assertEqual(len(off), 1)
        self.assertIn("session_spawn", off[0])
        self.assertNotIn("꺼져 있는 도구", en.system)

    def test_strip_core_then_translate(self):
        from stewart import promptparts as PP
        en = session("chat", False, "en", raw={"tier": {"prompt": {"engine_core": False}}})
        ko = session("chat", False, "ko", raw={"tier": {"prompt": {"engine_core": False}}})
        for pre in PP.CORE_PREFIXES:
            self.assertFalse(any(ln.startswith(pre) for ln in ko.system.split("\n")))
            self.assertNotIn(pre, en.system)
            self.assertNotIn(PL.line(pre), en.system)   # 뺀 절은 영어판에도 없다
        self.assertEqual(len(ko.system.split("\n")), len(en.system.split("\n")))   # 줄 단위 1:1

    def test_toggle_keeps_prefix_in_en(self):
        en = session("talk", True, "en", keep=True)
        self.addCleanup(en.rec._ev.close)
        sys0, defs0 = en.messages[0]["content"], json.dumps(en.tool_defs, ensure_ascii=False)
        for i in range(4):
            en.set_tool("session_spawn", i % 2 == 0)
        self.assertEqual((en.messages[0]["content"], json.dumps(en.tool_defs, ensure_ascii=False)), (sys0, defs0))


class TSetting(unittest.TestCase):
    def test_top_choice(self):
        d = Path(tempfile.mkdtemp())
        f = d / "backends.toml"
        f.write_text('prompt_lang = "en"\n[backends.a]\nbase_url = "http://x/v1"\nmodel = "m"\n', encoding="utf-8")
        self.assertEqual(PL.lang(f, env={}), "en")
        self.assertEqual(PL.lang(f, env={PL.ENV: "ko"}), "ko")
        self.assertEqual(PL.lang(d / "none.toml", env={}), "ko")
        f.write_text('prompt_lang = "fr"\n', encoding="utf-8")
        self.assertEqual(PL.lang(f, env={}), "ko")
        self.assertEqual(top_choice("hanja_guard", ("off", "auto", "on"), "off", None, path=f, env={}), "off")


if __name__ == "__main__":
    unittest.main()
