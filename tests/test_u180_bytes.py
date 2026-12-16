"""판 180: 판 179 기본값(E11 env)에 판 180 손잡이 둘을 끄면 9af06cd(판 179)와 같은 요청을 보낸다.

test_u179_e9_bytes 의 대본 S1–S4 에 S5(판 179 앞채움이 빈 답 → residual → 남은 몫도 넘어 생각 끔 = 길 A1)를 더한다.
S1–S3 은 판 180 기본값에서도 같다(생각 끔 길에 닿지 않음). 금 해시는 9af06cd 사본 트리에서 1분 간격으로 두 번 떠 같은 값이다(12-08).
이 시험이 깨지면 판 180 이 "둘을 끄면 판 179" 를 어긴 것이다.
"""

import hashlib
import os
import shutil
import tempfile
# SW-59: S4(공개 키 읽기를 끈 변형)의 금은 비밀 꼴 파일 알림을 영어표(entr.py)에 넣어 바뀌었다 — 옛 금 6f9f8e03…(한국어 알림이 그대로 나감).
import unittest
from pathlib import Path
from unittest import mock

from tests import test_u177_d2b_bytes as D
from tests import test_u179_e9_bytes as E
from tests.test_u177_d2b_bytes import tc

GOLD = {"S1": (4, "6744344c38e1511984d295e9b3a412d3db6bc2ed43be32c7119367f4531815cd"),
        "S2": (3, "ffa444118ae7dab31063b63e99ac06e8511c15f2008c217790f87314aeb65a23"),
        "S3": (13, "0c3c1d37e030b4f4ff4cf3da78c0647fcfd6cf7dfb80aba555fb1b143101e102"),
        "S4": (6, "08d8eea66b8f5342181ede437fee083a8929f686ab8cb60979adb87eba99db42"),
        "S5": (6, "22ab47e532da4f23db8bbf3add02b89b58211d7e7c45e1dd323d5114e59d98fc")}

# 되풀이 끊개에 걸리지 않는 긴 생각(문단마다 다른 낱말) — E.LONG 은 비슷한 문단이라 예산보다 되풀이 끊개가 먼저 걸린다
LONG2 = "\n\n".join(f"Note {i}: " + " ".join(hashlib.sha256(f"{i}-{j}".encode()).hexdigest()[:8] for j in range(14))
                      for i in range(60))
S5 = [
    {"role": "assistant", "content": None, "reasoning_content": "start", "tool_calls": [tc(51, "run_shell", {"command": "echo a"})]},
    {"role": "assistant", "content": None, "reasoning_content": LONG2, "tool_calls": [tc(52, "run_shell", {"command": "echo b"})]},
    {"role": "assistant", "content": ""},
    {"role": "assistant", "content": None, "reasoning_content": LONG2, "tool_calls": [tc(53, "run_shell", {"command": "echo c"})]},
    {"role": "assistant", "content": None, "reasoning_content": "ok", "tool_calls": [tc(54, "run_shell", {"command": "echo d"})]},
    {"role": "assistant", "content": "Done."},
    {"role": "assistant", "content": "Done."},
    {"role": "assistant", "content": "Done."},
]
TASK5 = "Inspect the data and report."
# S6(대조 전용, 금 없음): residual 꼴에서 1단 · 남은 몫 둘 다 넘는다 → 2단 생각 끔(A1) 자리
S6 = [S5[0], S5[1], S5[3], S5[4], S5[5], S5[6], S5[7]]


def run5():
    old = D.TASK
    D.TASK = TASK5
    try:
        return D.one(S5)
    finally:
        D.TASK = old


class T180(unittest.TestCase):
    def go(self, env):
        cfg = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(cfg, ignore_errors=True))
        empty = {"STEWART_HUB_CONFIG": str(cfg / "none.toml"), "XDG_CONFIG_HOME": str(cfg)}
        with mock.patch.dict(os.environ, {**D.COMMON, **empty, **env}):
            for k in E.CLEAR:
                if k not in env:
                    os.environ.pop(k, None)
            with mock.patch.object(D, "norm", E.norm):
                return {"S1": D.one(D.S1), "S2": D.one(D.S2), "S3": E.run3(E.TASK3), "S4": E.run4(), "S5": run5()}

    def test_179_defaults_with_180_off_is_9af06cd(self):
        self.assertEqual(self.go({**E.E9, **E.OFF180, **E.OFF181, **E.OFF183, **E.OFF184}), GOLD)

    def test_180_defaults(self):
        got = self.go({**E.E9, **E.OFF181, **E.OFF183, **E.OFF184})   # 판 181 깃발은 끈다(이 시험은 판 180 을 본다)
        self.assertNotEqual(got["S4"], GOLD["S4"])   # 공개 키 · 이음 뒤 빈 멈춤(A4) 앞채움
        # S5: 판 179 앞채움이 이 걸음에서 이미 실패했다 — 판 180 은 같은 걸음에 앞채움을 다시 걸지 않는다(설계 1절 안전 길)
        self.assertEqual(got["S5"], GOLD["S5"])
        self.assertEqual({k: got[k] for k in ("S1", "S2", "S3")}, {k: GOLD[k] for k in ("S1", "S2", "S3")})

    def test_residual_mode_a1_differs(self):   # residual 꼴이면 S5 의 2단 생각 끔이 앞채움(A1)으로 바뀐다
        def s6(env):
            with mock.patch.dict(os.environ, {**D.COMMON, **env}), mock.patch.object(D, "norm", E.norm):
                for k in E.CLEAR:
                    if k not in env:
                        os.environ.pop(k, None)
                cfg = Path(tempfile.mkdtemp()).resolve()
                self.addCleanup(lambda: shutil.rmtree(cfg, ignore_errors=True))
                os.environ.update({"STEWART_HUB_CONFIG": str(cfg / "none.toml"), "XDG_CONFIG_HOME": str(cfg)})
                old = D.TASK
                D.TASK = TASK5
                try:
                    return D.one(S6)
                finally:
                    D.TASK = old
        off = s6({**E.E9, "STEWART_THINK_CUT_MODE": "residual", **E.OFF180, **E.OFF181, **E.OFF183, **E.OFF184})
        on = s6({**E.E9, "STEWART_THINK_CUT_MODE": "residual", **E.OFF181, **E.OFF183, **E.OFF184})
        self.assertNotEqual(on, off)


if __name__ == "__main__":
    unittest.main()
