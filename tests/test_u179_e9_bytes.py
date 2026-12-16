"""판 179: E9 env + 판 179 손잡이 넷을 끄면 ac28715(판 177, E9 휠)과 같은 요청을 보낸다.

test_u177_d2b_bytes 의 가짜 모델 길(one)을 그대로 쓴다. 대본 셋:
  S1 · S2: D2b 대본(출력 줄이기 · 끝 문 · 이음).
  S3: 조건 있는 과제 글 → 읽기만 7걸음 → 긴 생각(예산 끊김) 걸음 → 쓰기 → 끝 답(판 179 넷이 모두 닿는 자리).
금 해시는 ac28715 트리에서 같은 대본 · 같은 환경으로 두 번 돌려 얻은 값이다(12-05).
이 시험이 깨지면 판 179 가 "넷을 끄면 E9" 를 어긴 것이다.
"""

import os
import shutil
import tempfile
# SW-59: S4(공개 키 읽기를 끈 변형)의 금은 비밀 꼴 파일 알림을 영어표(entr.py)에 넣어 바뀌었다 — 옛 금 6f9f8e03…(한국어 알림이 그대로 나감).
import unittest
from pathlib import Path
from unittest import mock

from tests import test_u177_d2b_bytes as D
from tests.test_u177_d2b_bytes import tc

GOLD = {"S1": (4, "0c5c29f6daf8549cba34f9f308f7f20783c4c290f260189a30f55120ad9746cb"),
        "S2": (3, "ffa444118ae7dab31063b63e99ac06e8511c15f2008c217790f87314aeb65a23"),
        "S3": (13, "89c89120be6ab249383695a6cabc5ec643f26accd75d80c84a00d08fe98c0208"),
        "S4": (6, "08d8eea66b8f5342181ede437fee083a8929f686ab8cb60979adb87eba99db42")}
E9 = {"STEWART_CHECK_ON_STOP": "0", "STEWART_THINK_BUDGET": "2000", "STEWART_THINK_BUDGET_TIME": "1", "STEWART_ARG_CAP": "1500"}
OFF179 = {"STEWART_OUTPUT_LINECUT": "0", "STEWART_THINK_BUDGET_SECS": "0", "STEWART_THINK_CUT_MODE": "residual",
          "STEWART_ACCEPT_CHECK": "0", "STEWART_ACT_NUDGE": "0"}
OFF180 = {"STEWART_THINKOFF_PREFILL": "0", "STEWART_PUBKEY_READ": "0"}   # 판 180: 생각 끔 앞채움 · 공개 키 읽기
OFF181 = {"STEWART_PIPE_HANG": "0"}   # 판 181: 파이프 묶임(run_shell background 설명 덧줄 포함)
OFF182 = {"STEWART_ACCEPT_WHOLE": "0", "STEWART_SHELL_HANDOFF": "0", "STEWART_REWRITE_CHECK": "0"}   # 판 182 ① · ② · ③
OFF183 = {"STEWART_PASSBACK_AUTO": "0"}   # 판 183 ①: 생각 되돌려 넣기(요청을 바꾸는 것은 이것 하나)
OFF184 = {"STEWART_CONT_THINK_CAP": "0"}   # 판 184: continue 앞채움 뒤 다시 연 생각 상한
CLEAR = D.CLEAR + ("STEWART_CHECK_ON_STOP", "STEWART_OUTPUT_LINECUT", "STEWART_THINK_BUDGET_SECS", "STEWART_THINK_CUT_MODE",
                   "STEWART_ACCEPT_CHECK", "STEWART_ACT_NUDGE", "STEWART_THINKOFF_PREFILL", "STEWART_PUBKEY_READ",
                   "STEWART_PIPE_HANG", "STEWART_ACCEPT_WHOLE", "STEWART_SHELL_HANDOFF", "STEWART_REWRITE_CHECK",
                   "STEWART_PASSBACK_AUTO", "STEWART_ZERO_THINK_WATCH", "STEWART_THINK_TEMPERATURE", "STEWART_CONT_THINK_CAP")

TASK3 = ('Find the code and write each matching code, one per line, to the file: codes.txt\n'
         '- It is exactly 7 characters long\n- It starts with "AB" and ends with "9"\n'
         '- The code contains only uppercase letters and digits')
LONG = "\n\n".join(f"Thought {i}: the byte at offset {i * 37} looks like part of a header, so step {i} must compare it "
                   f"with the record layout before deciding anything about cell {i}." for i in range(60))
S3 = [{"role": "assistant", "content": None, "reasoning_content": f"look {i}",
       "tool_calls": [tc(i, "run_shell", {"command": f"ls -1; cat data{i}.txt 2>/dev/null; echo {'w' * 900 * (i % 2)}"})]}
      for i in range(1, 8)]
S3 += [
    {"role": "assistant", "content": None, "reasoning_content": LONG, "tool_calls": [tc(8, "run_shell", {"command": "ls"})]},
    {"role": "assistant", "content": None, "reasoning_content": "short", "tool_calls": [tc(9, "run_shell", {"command": "ls"})]},
    {"role": "assistant", "content": None, "reasoning_content": "short", "tool_calls": [tc(10, "run_shell", {"command": "ls"})]},
    {"role": "assistant", "content": None, "reasoning_content": "write", "tool_calls": [tc(11, "write_file", {"path": "codes.txt", "content": "CODE=AB12\n"})]},
    {"role": "assistant", "content": None, "reasoning_content": "check", "tool_calls": [tc(12, "run_shell", {"command": "cat codes.txt"})]},
    {"role": "assistant", "content": "Done."},
    {"role": "assistant", "content": "Done."},
    {"role": "assistant", "content": "Done."},
]


_NORM = D.norm


def norm(obj, wd):
    """D2b 정규화 + 실행 폴더(임시 폴더 · 시각이 든 이름) — E9 꼴은 줄인 출력의 전체 경로를 알림에 적는다."""
    import re
    s = _NORM(obj, wd)
    base = str(Path(wd).parent)
    s = s.replace(base, "<T>").replace(base.replace("/private", ""), "<T>")
    return re.sub(r"(\d{8}-\d{6}-)?chat-t[^/\\\"]*", "<RUN>", s)

# S4(판 180): 생각만 내고 멈춤 두 번(판 171 이음 → 생각 끔 길 A4) → 공개 키 읽기 → 끝 답
S4 = [
    {"role": "assistant", "content": "", "reasoning_content": "I should look at the key file first.\n\nThen answer."},
    {"role": "assistant", "content": "", "reasoning_content": "Still deciding how to read it."},
    {"role": "assistant", "content": None, "reasoning_content": "read", "tool_calls": [tc(41, "read_file", {"path": "id_rsa.pub"})]},
    {"role": "assistant", "content": None, "reasoning_content": "shell", "tool_calls": [tc(42, "run_shell", {"command": "cat id_rsa.pub 2>/dev/null; echo end"})]},
    {"role": "assistant", "content": "Done."},
    {"role": "assistant", "content": "Done."},
    {"role": "assistant", "content": "Done."},
]
TASK4 = "Copy the public key id_rsa.pub into authorized_keys."


def run4():
    old = D.TASK
    D.TASK = TASK4
    try:
        return D.one(S4)
    finally:
        D.TASK = old


def run3(task):
    old = D.TASK
    D.TASK = task
    try:
        return D.one(S3)
    finally:
        D.TASK = old


class TE9(unittest.TestCase):
    def go(self, env):
        cfg = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(cfg, ignore_errors=True))
        empty = {"STEWART_HUB_CONFIG": str(cfg / "none.toml"), "XDG_CONFIG_HOME": str(cfg)}
        with mock.patch.dict(os.environ, {**D.COMMON, **empty, **env}):
            for k in CLEAR:
                if k not in env:
                    os.environ.pop(k, None)
            with mock.patch.object(D, "norm", norm):
                return {"S1": D.one(D.S1), "S2": D.one(D.S2), "S3": run3(TASK3), "S4": run4()}

    def test_e9_env_with_179_off_is_ac28715(self):
        self.assertEqual(self.go({**E9, **OFF179, **OFF180, **OFF181, **OFF183, **OFF184}), GOLD)

    def test_179_defaults_differ_on_s3(self):   # 대조: 판 179 기본값은 S3 에서 갈린다
        got = self.go({**E9, **OFF180, **OFF181, **OFF183, **OFF184})
        self.assertNotEqual(got["S3"], GOLD["S3"])

    def test_180_defaults_differ_on_s4(self):   # 대조: 판 180 기본값은 S4 에서 갈린다
        got = self.go({**E9, **OFF179, **OFF181, **OFF183, **OFF184})
        self.assertNotEqual(got["S4"], GOLD["S4"])


if __name__ == "__main__":
    unittest.main()
