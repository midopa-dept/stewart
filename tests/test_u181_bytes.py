"""판 181: 판 180 기본값(E12 env)에 판 181 손잡이(STEWART_PIPE_HANG)를 끄면 d9b8338(판 180)과 같은 요청을 보낸다.

대본은 test_u180_bytes 의 S1–S5. 금 해시는 d9b8338 사본 트리에서 두 번 떠 같은 값이다(12-09). 켜면 run_shell 의 background 설명 덧줄로
모든 대본이 갈린다. 이 시험이 깨지면 판 181 이 "끄면 판 180" 을 어긴 것이다.
"""

import unittest

from tests import test_u179_e9_bytes as E
from tests import test_u180_bytes as X

GOLD = {"S1": (4, "6744344c38e1511984d295e9b3a412d3db6bc2ed43be32c7119367f4531815cd"),
        "S2": (3, "ffa444118ae7dab31063b63e99ac06e8511c15f2008c217790f87314aeb65a23"),
        "S3": (13, "0c3c1d37e030b4f4ff4cf3da78c0647fcfd6cf7dfb80aba555fb1b143101e102"),
        "S4": (5, "21c027e9487378489cf35ec662527eb50b123696edbba98088fab1b72c8cbea5"),
        "S5": (6, "22ab47e532da4f23db8bbf3add02b89b58211d7e7c45e1dd323d5114e59d98fc")}


class T181(X.T180):
    def test_180_defaults_with_181_off_is_d9b8338(self):
        self.assertEqual(self.go({**E.E9, **E.OFF181, **E.OFF183, **E.OFF184}), GOLD)

    def test_181_defaults_differ(self):
        got = self.go(E.E9)
        for k in GOLD:
            self.assertNotEqual(got[k], GOLD[k], k)

    # T180 의 시험은 test_u180_bytes 에서 돈다
    test_179_defaults_with_180_off_is_9af06cd = None
    test_180_defaults = None
    test_residual_mode_a1_differs = None


if __name__ == "__main__":
    unittest.main()
