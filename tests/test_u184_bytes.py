"""판 184 지문.

① STEWART_CONT_THINK_CAP=0 이면 8d8359d(판 183)와 같은 요청(E11 env = E9 + 판 179–183 기본, E9c env = E9 + 판 179 끔).
② 판 184 기본도 이 대본들에서는 판 183 과 같다 — 대본 모델은 continue 앞채움 뒤 생각을 다시 열지 않는다(다시 여는 꼴은 test_u184).
③ eval 청(18:5x, E12 (다) 칸 갈음): 판 180 둘 · 181 · 182 셋 · 183 · 184 를 다 끄면 9af06cd(판 179)와 같은 요청 — E11 env · E9c env 둘.

금: 9af06cd · 8d8359d 의 src 를 git archive 로 꺼내, 지금 대본 도구(tests — 판 179 뒤로는 손잡이 목록만 늘었다)로
PYTHONHASHSEED=0 두 번 떠 cmp 같은 값(12-09, 내부 스크립트로 셈).
판 179 E11 금은 test_u180_bytes.GOLD 와 같다.
"""

# SW-59: S4(공개 키 읽기를 끈 변형)의 금은 비밀 꼴 파일 알림을 영어표(entr.py)에 넣어 바뀌었다 — 옛 금 6f9f8e03…(한국어 알림이 그대로 나감).
import unittest

from tests import test_u179_e9_bytes as E
from tests import test_u180_bytes as X

G183_E11 = {"S1": (4, "d1889f97b178951fdd22ae70bf48b9c8f8f6984d922b4c2e45b9baf0f9301938"),
        "S2": (3, "29e36e43b498241ea556b6bfc3958413f8d898ee26ba38702cbd23b0442e8b0f"),
        "S3": (13, "c9f3225ab8218a5494907e6e8c5b25142eb9a0cb63c36ce3237f9a184f6234e0"),
        "S4": (5, "22f71a771bef2e64ce2e5bb85b4fb6873591633002fb823ce963ec6df424052f"),
        "S5": (6, "546dc4092de09efddf70aa51f5cde57fa6be527e9d437f3497011017904ecc5c")}
G183_E9C = {"S1": (4, "c2b86ba032e4510e27466b1edd3de4d26b57eb6aebba7fb86ffe86cd9ad071bf"),
        "S2": (3, "29e36e43b498241ea556b6bfc3958413f8d898ee26ba38702cbd23b0442e8b0f"),
        "S3": (13, "7dd9f798e2a3b703b1de38d0a79a887a10616c25a0519c417caba07bac8fd74c"),
        "S4": (5, "22f71a771bef2e64ce2e5bb85b4fb6873591633002fb823ce963ec6df424052f"),
        "S5": (6, "11b1492fbfb5373dc0a521c13be3ad8cb7ae503355906bd72b8d76b0fce7abbd")}
G179_E11 = {"S1": (4, "6744344c38e1511984d295e9b3a412d3db6bc2ed43be32c7119367f4531815cd"),
        "S2": (3, "ffa444118ae7dab31063b63e99ac06e8511c15f2008c217790f87314aeb65a23"),
        "S3": (13, "0c3c1d37e030b4f4ff4cf3da78c0647fcfd6cf7dfb80aba555fb1b143101e102"),
        "S4": (6, "08d8eea66b8f5342181ede437fee083a8929f686ab8cb60979adb87eba99db42"),
        "S5": (6, "22ab47e532da4f23db8bbf3add02b89b58211d7e7c45e1dd323d5114e59d98fc")}
G179_E9C = {"S1": (4, "0c5c29f6daf8549cba34f9f308f7f20783c4c290f260189a30f55120ad9746cb"),
        "S2": (3, "ffa444118ae7dab31063b63e99ac06e8511c15f2008c217790f87314aeb65a23"),
        "S3": (13, "89c89120be6ab249383695a6cabc5ec643f26accd75d80c84a00d08fe98c0208"),
        "S4": (6, "08d8eea66b8f5342181ede437fee083a8929f686ab8cb60979adb87eba99db42"),
        "S5": (6, "524c7e6242e9a9f0f4114aff2a536bb565788b68d121897da6725dc20308125c")}
ALL_OFF = {**E.OFF180, **E.OFF181, **E.OFF182, **E.OFF183, **E.OFF184}
E11, E9C = E.E9, {**E.E9, **E.OFF179}


class T184(X.T180):
    def test_184_cap_off_is_8d8359d(self):
        self.assertEqual(self.go({**E11, **E.OFF184}), G183_E11)
        self.assertEqual(self.go({**E9C, **E.OFF184}), G183_E9C)

    def test_184_defaults_same_without_reopen(self):
        self.assertEqual(self.go(E11), G183_E11)

    def test_all_off_is_9af06cd(self):
        self.assertEqual(self.go({**E11, **ALL_OFF}), G179_E11)
        self.assertEqual(self.go({**E9C, **ALL_OFF}), G179_E9C)
        self.assertEqual(G179_E11, X.GOLD)

    # T180 의 시험은 test_u180_bytes 에서 돈다
    test_179_defaults_with_180_off_is_9af06cd = None
    test_180_defaults = None
    test_residual_mode_a1_differs = None


if __name__ == "__main__":
    unittest.main()
