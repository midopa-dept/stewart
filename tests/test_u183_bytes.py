"""판 183: 판 182 기본값(E12 env)에서 판 183 ①(STEWART_PASSBACK_AUTO)을 끄면 f2dd6b9(판 182)와 같은 요청을 보낸다.
② 생각 0 감시는 기록만이고 ③ temperature 손잡이는 값이 없으면 그대로라, 둘을 켜 둔 채로도 같아야 한다.
판 183 기본은 지난 걸음 생각을 실어 요청이 달라진다(대본 S3 · S4 에 생각이 있다).

금 해시는 f2dd6b9 사본 트리에서 두 번 떠 같은 값이다(12-09, 421544c 금과 같음 — 판 182 는 요청을 바꾸지 않았다).
"""

import unittest

from tests import test_u179_e9_bytes as E
from tests import test_u180_bytes as X

GOLD = {"S1": (4, "2e089254b02cec3ba9cdd7663f13a69556b64b0d996bed5b6e6a9227f0b0cc54"),
        "S2": (3, "29e36e43b498241ea556b6bfc3958413f8d898ee26ba38702cbd23b0442e8b0f"),
        "S3": (13, "0904f19a336b77f76203241276a85e42baf1ee777b19a2ab765c56d7a4a9afb1"),
        "S4": (5, "d401dc6b26c514982cb19588e368e839765c2d9fef53d4c8e739262daa3a437a"),
        "S5": (6, "bfb170a8c48afe53b010b376fc419270cabfd27ee3d63a9f1502d02feb57428c")}


class T183(X.T180):
    def test_183_passback_off_is_f2dd6b9(self):
        self.assertEqual(self.go({**E.E9, **E.OFF183, **E.OFF184}), GOLD)

    def test_183_defaults_differ_where_thought_exists(self):
        got = self.go(E.E9)
        self.assertNotEqual(got["S3"], GOLD["S3"])   # 생각이 든 대본은 요청이 달라진다
        self.assertEqual(got["S1"][0], GOLD["S1"][0])   # 요청 수는 그대로

    # T180 의 시험은 test_u180_bytes 에서 돈다
    test_179_defaults_with_180_off_is_9af06cd = None
    test_180_defaults = None
    test_residual_mode_a1_differs = None


if __name__ == "__main__":
    unittest.main()
