"""판 185: webfetch._check_url 을 명세에서 거꾸로 쓴 시험— 해석할 수 없는 주소(외부 검토 지적, 원래 코드에서 재현).

명세: 받기 전에 주소를 검사하고 urlsplit 결과를 돌려준다.
- 앞뒤 공백을 뗀 뒤 나눈다. scheme 은 http · https, 호스트가 있어야 하고, 사용자 이름 · 비밀번호를 넣지 않는다.
- **해석할 수 없는 주소(닫히지 않은 [ · 숫자가 아니거나 범위 밖 포트)도 FetchError** 로 거부한다(ValueError 가 새지 않는다).
- **오류 글에 주소의 사용자 정보(user:password@)를 싣지 않는다** — 어떤 거부 까닭이든.
"""
import unittest

from stewart.webfetch import FetchError, _check_url

SECRET = "hunter2"


class TMalformed(unittest.TestCase):
    def test_malformed_is_fetch_error(self):
        for u in ["ftp://[", "http://[::1", "https://[zz/x", "http://h:99999/", "http://h:abc/", "https://h:-1/"]:
            with self.subTest(u=u):
                with self.assertRaises(FetchError):
                    _check_url(u)

    def test_good_still_ok(self):
        self.assertEqual(_check_url(" https://Example.com:8443/p ").port, 8443)
        self.assertEqual(_check_url("http://[::1]:8080/").hostname, "::1")


if __name__ == "__main__":
    unittest.main()
