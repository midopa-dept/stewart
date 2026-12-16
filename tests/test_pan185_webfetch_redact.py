"""판 185: webfetch._check_url 을 명세에서 거꾸로 쓴 시험— 오류 글의 사용자 정보(외부 검토가 패치에 짚은 꼴이 원래 코드 오류 글에도 있었다).

명세: 받기 전에 주소를 검사하고 urlsplit 결과를 돌려준다.
- 앞뒤 공백을 뗀 뒤 나눈다. scheme 은 http · https, 호스트가 있어야 하고, 사용자 이름 · 비밀번호를 넣지 않는다.
- **해석할 수 없는 주소(닫히지 않은 [ · 숫자가 아니거나 범위 밖 포트)도 FetchError** 로 거부한다(ValueError 가 새지 않는다).
- **오류 글에 주소의 사용자 정보(user:password@)를 싣지 않는다** — 어떤 거부 까닭이든.
"""
import unittest

from stewart.webfetch import FetchError, _check_url

SECRET = "hunter2"


class TNoSecretInErrors(unittest.TestCase):
    def test_userinfo_never_in_message(self):
        for u in [f"ftp://bob:{SECRET}@h/x", f"https://bob:{SECRET}@/x", f"https://bob:{SECRET}@h/x", f"http://bob:{SECRET}@[::1",
                  f"http://bob:{SECRET}@h:99999/", f"javascript://bob:{SECRET}@h/"]:
            with self.subTest(u=u):
                with self.assertRaises(FetchError) as cm:
                    _check_url(u)
                self.assertNotIn(SECRET, str(cm.exception))
                self.assertNotIn("bob", str(cm.exception))

    def test_message_still_names_the_place(self):   # 사용자 정보만 가리고 나머지(호스트 · 경로)는 남겨 무엇이 거부됐는지 보이게
        with self.assertRaises(FetchError) as cm:
            _check_url(f"ftp://bob:{SECRET}@files.example/x")
        self.assertIn("files.example/x", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
