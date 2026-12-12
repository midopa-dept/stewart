"""판 182: 판 181 기본값(E12 env)에서 판 182 깃발 셋을 끄면 421544c(판 181)와 같은 요청을 보낸다. 판 182 는 도구 정의 · 지시문을
바꾸지 않으므로 판 182 기본값도 같은 요청이다(내부 설계).

대본은 test_u180_bytes 의 S1–S5. 금 해시는 421544c 사본 트리에서 두 번 떠 같은 값이다(12-09).
"""

import unittest

from tests import test_u179_e9_bytes as E
from tests import test_u180_bytes as X

GOLD = {"S1": (4, "2e089254b02cec3ba9cdd7663f13a69556b64b0d996bed5b6e6a9227f0b0cc54"),
        "S2": (3, "29e36e43b498241ea556b6bfc3958413f8d898ee26ba38702cbd23b0442e8b0f"),
        "S3": (13, "0904f19a336b77f76203241276a85e42baf1ee777b19a2ab765c56d7a4a9afb1"),
        "S4": (5, "d401dc6b26c514982cb19588e368e839765c2d9fef53d4c8e739262daa3a437a"),
        "S5": (6, "bfb170a8c48afe53b010b376fc419270cabfd27ee3d63a9f1502d02feb57428c")}


class T182(X.T180):
    def test_181_defaults_with_182_off_is_421544c(self):
        self.assertEqual(self.go({**E.E9, **E.OFF182, **E.OFF183, **E.OFF184}), GOLD)

    def test_182_defaults_same_requests(self):
        self.assertEqual(self.go({**E.E9, **E.OFF183, **E.OFF184}), GOLD)

    # T180 의 시험은 test_u180_bytes 에서 돈다
    test_179_defaults_with_180_off_is_9af06cd = None
    test_180_defaults = None
    test_residual_mode_a1_differs = None


if __name__ == "__main__":
    unittest.main()
