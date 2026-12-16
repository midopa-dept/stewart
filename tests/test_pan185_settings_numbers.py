"""판 185: settings._clean 수 칸을 명세에서 거꾸로 쓴 시험(외부 검토 지적, 원래 코드에서 재현).

명세: int · float 칸은 int(값) · float(값)으로 바꾸고, 바꿀 수 없으면 ValueError(TypeError · OverflowError 가 새지 않는다).
결과는 0 이상이어야 한다(음수 · NaN 은 ValueError — NaN 은 0 이상이 아니다). 0 은 된다.
"""
import unittest

from stewart.settings import _clean

SPEC = {"n": int, "r": float}


class TNumbers(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(_clean({"n": "0", "r": "2.5"}, SPEC, "x"), {"n": 0, "r": 2.5})
        self.assertEqual(_clean({"n": 7.0}, SPEC, "x"), {"n": 7})

    def test_unconvertible_is_value_error(self):
        for bad in [{"n": float("inf")}, {"n": float("-inf")}, {"n": "inf"}, {"n": float("nan")}, {"n": [1]}, {"r": {"a": 1}},
                    {"n": "3.5"}, {"r": "abc"}]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    _clean(bad, SPEC, "x")

    def test_negative_and_nan_rejected(self):
        for bad in [{"n": -1}, {"r": "-0.5"}, {"r": float("nan")}, {"r": "nan"}]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    _clean(bad, SPEC, "x")


if __name__ == "__main__":
    unittest.main()
