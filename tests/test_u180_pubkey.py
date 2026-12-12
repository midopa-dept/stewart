"""판 180 B(판 178 S1 단독): 공개 키(id_*.pub)는 비밀 꼴이 아니다 — 읽고 셸로 authorized_keys 를 만들 수 있다. 개인 키는 그대로 막는다.

손잡이 STEWART_PUBKEY_READ(기본 켬, 사람 있는 차례 포함). =0 이면 판 179 까지처럼 공개 키도 막는다.
사용자가 비밀 꼴을 더 적었고(예: *.pub) 거기에 맞으면 그대로 막는다 — 기본 꼴(id_rsa* 등)에서만 풀린다.
"""

import os
import unittest
from unittest import mock

from stewart import fswalk, steer
from tests import u179_harness as H
from tests.u179_harness import tc

FILES = {"id_rsa.pub": "ssh-rsa AAAA test\n", "id_rsa": "PRIVATE-KEY-BODY\n"}
DONE = {"role": "assistant", "content": "Done."}


def tool_results(r):
    return [m["content"] for m in r["messages"] if m.get("role") == "tool"]


class TFns(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop(fswalk.ENV_PUBKEY, None)

    def test_default(self):
        for n in ("id_rsa.pub", "id_ed25519.pub", "id_ecdsa.pub", "ID_ED25519.PUB"):
            self.assertFalse(fswalk.is_secret(n), n)
        for n in ("id_rsa", "id_ed25519", "id_rsa.pub.bak", "id_rsa.old", "server.key", ".env"):
            self.assertTrue(fswalk.is_secret(n), n)

    def test_knob_off(self):
        for v in ("0", "off", "false", "no"):
            with mock.patch.dict(os.environ, {fswalk.ENV_PUBKEY: v}):
                self.assertTrue(fswalk.is_secret("id_rsa.pub"), v)

    def test_user_glob_still_blocks(self):
        self.assertTrue(fswalk.is_secret("id_rsa.pub", fswalk.SECRET_GLOBS + ("*.pub",)))
        self.assertFalse(fswalk.is_secret("id_rsa.pub", fswalk.SECRET_GLOBS + ("*.p12",)))

    def test_steer_shell_name_check(self):   # 셸 명령 안 읽기(steer.secret_reads)도 같은 판정
        self.assertFalse(steer.is_secret_name("id_rsa.pub"))
        self.assertTrue(steer.is_secret_name("id_rsa"))


class TChat(unittest.TestCase):
    SCRIPT = [{"role": "assistant", "content": None, "tool_calls": [tc(1, "read_file", {"path": "id_rsa.pub"})]},
              {"role": "assistant", "content": None, "tool_calls": [tc(2, "read_file", {"path": "id_rsa"})]},
              DONE, DONE, DONE]

    def test_unattended_reads_pub_not_private(self):
        r = H.run(self.SCRIPT, "Show the public key.", files=FILES, env={"STEWART_AUTO_GATE": "0"})
        res = tool_results(r)
        self.assertIn("ssh-rsa AAAA test", res[0])
        self.assertNotIn("PRIVATE-KEY-BODY", "".join(res))
        self.assertIn("비밀", res[1])

    def test_shell_builds_authorized_keys(self):
        sc = [{"role": "assistant", "content": None, "tool_calls": [tc(1, "run_shell", {"command": "cat id_rsa.pub > authorized_keys"})]},
              {"role": "assistant", "content": None, "tool_calls": [tc(2, "run_shell", {"command": "cat id_rsa"})]},
              DONE, DONE, DONE]
        r = H.run(sc, "Copy the public key into authorized_keys.", files=FILES, env={"STEWART_AUTO_GATE": "0"})
        self.assertEqual(r["wd"].get("authorized_keys"), "ssh-rsa AAAA test\n")
        self.assertNotIn("PRIVATE-KEY-BODY", "".join(tool_results(r)))

    def test_attended_too(self):
        r = H.run(self.SCRIPT, "Show the public key.", files=FILES, unattended=False)
        self.assertIn("ssh-rsa AAAA test", tool_results(r)[0])

    def test_knob_off_blocks(self):
        r = H.run(self.SCRIPT, "Show the public key.", files=FILES, env={"STEWART_AUTO_GATE": "0", fswalk.ENV_PUBKEY: "0"})
        self.assertNotIn("ssh-rsa AAAA test", "".join(tool_results(r)))


if __name__ == "__main__":
    unittest.main()
