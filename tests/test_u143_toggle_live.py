"""판 143 → 판 169: 칩을 바꿔도 모델이 지금 상태를 알게 — 단, 지시문(messages[0])과 도구 목록은 바이트 그대로.

- 판 143 에서 본 것: 칩을 켠 긴 대화가 압축되자 "칩 켬" 알림 줄은 사라지고 지시문은 여전히 그 도구가 꺼져 있다고 말해,
  모델이 도구 목록에 있는 도구를 "꺼져 있다, 켜 달라"고 답했다. 판 143 은 지시문 줄을 고쳐 막았다.
- 판 169: 지시문을 고치면 접두 캐시가 깨진다. 지시문은 시작 때 상태 그대로 두고,
  칩 알림을 다음에 붙는 말(사람 말 또는 차례 도중이면 마지막 도구 결과)에 붙이며, 압축으로 사라지면 다시 붙인다.
"""

import json
import unittest
from unittest import mock

from stewart import chat as C
from tests.test_u60 import resp
from tests.test_u78 import sess


def off_line(system: str) -> str:
    return next((ln for ln in system.split("\n") if ln.startswith(C.OFF_TOOLS_NOTE.split(":")[0])), "")


def names(tools) -> list:
    return [d["function"]["name"] for d in tools or []]


class TToggleLive(unittest.TestCase):
    def mk(self, **raw):
        s = sess({"toggle_tools": ["list_dir"], **raw})
        self.addCleanup(lambda: s.rec._ev.closed or s.rec._ev.close())
        return s

    def test_system_and_defs_fixed(self):
        s = self.mk()
        sys0, defs0 = s.messages[0]["content"], json.dumps(s.tool_defs, ensure_ascii=False)
        self.assertIn("list_dir", off_line(sys0))                                   # 시작 때 상태는 지시문에
        for i in range(10):
            s.set_tool("list_dir", i % 2 == 0)
            self.assertEqual(s.messages[0]["content"], sys0)
            self.assertEqual(json.dumps(s.tool_defs, ensure_ascii=False), defs0)
        self.assertEqual(s.system, sys0)

    def test_note_on_next_human(self):
        s = self.mk()
        s.set_tool("list_dir", True)
        sent = []
        with mock.patch.object(C, "chat", side_effect=lambda b, m, tools=None, *a, **k: (sent.append(json.dumps(m, ensure_ascii=False)), resp("끝"))[1]):
            s.turn("첫 말")
        self.assertIn("list_dir 켬", sent[0])
        self.assertIn("지금 꺼진 도구: 없음", sent[0])
        self.assertEqual(s.st.get("prefix_changes", 0), 0)

    def test_after_compaction(self):
        s = self.mk()
        s.set_tool("list_dir", True)
        with mock.patch.object(C, "chat", return_value=resp("끝")):
            s.turn("첫 말")
        self.assertIn("켬", json.dumps(s.messages, ensure_ascii=False))           # 칩 알림은 첫 사람 말에 붙었다
        s.messages = [s.messages[0], {"role": "user", "content": "[압축된 앞 대화 요약]"}]   # 압축 꼴: 앞 말이 요약으로 바뀜
        s._resync_off_note()                                                        # 압축(_summarize)이 부르는 것
        sent = []
        with mock.patch.object(C, "chat", side_effect=lambda b, m, tools=None, *a, **k: (sent.append((json.dumps(m, ensure_ascii=False), names(tools))), resp("끝"))[1]):
            s.turn("둘째 말")
        msgs, tl = sent[0]
        self.assertIn("list_dir", tl)
        self.assertIn("지금 꺼진 도구: 없음", msgs)                                   # 지시문 줄보다 새로운 상태를 다시 알림

    def test_no_resync_when_same_as_start(self):
        s = self.mk()
        s.set_tool("list_dir", True)
        s.set_tool("list_dir", False)
        s._toggle_note = None
        s._resync_off_note()
        self.assertIsNone(s._toggle_note)                                           # 시작 때와 같으면 지시문 줄이 맞다

    def test_mid_turn(self):
        s = self.mk()
        sent = []

        def fake(b, m, tools=None, *a, **k):
            sent.append((m[0]["content"], names(tools), json.dumps(m[1:], ensure_ascii=False)))
            if len(sent) == 1:
                s.set_tool("list_dir", True)                                          # 차례 도중(첫 걸음 뒤) 사람이 칩을 켬
                return resp(calls=[("read_file", {"path": "x"})])
            return resp("끝")
        with mock.patch.object(C, "chat", side_effect=fake):
            s.turn("목록을 봐")
        self.assertEqual(sent[0][0], sent[1][0])                                    # 지시문 그대로
        self.assertEqual(sent[0][1], sent[1][1])                                    # 목록 그대로
        self.assertIn("list_dir 켬", sent[1][2])                                     # 마지막 도구 결과 끝에 알림
        self.assertEqual(s.st.get("prefix_changes", 0), 0)

    def test_off_tool_refused(self):
        s = self.mk()
        seq = [resp(calls=[("list_dir", {"path": "."})]), resp("끝")]
        with mock.patch.object(C, "chat", side_effect=lambda *a, **k: seq.pop(0)):
            s.turn("목록")
        tool_msgs = [m for m in s.messages if m.get("role") == "tool"]
        self.assertIn("꺼져 있다", tool_msgs[0]["content"])

    def test_slim_adds_only_on_enable(self):
        from stewart import slim as SL
        s = self.mk(slim={"keep": ["read_file"]})
        if s.slim is None:
            self.skipTest("slim 꼴을 만들 수 없는 시험 프로필")
        n0 = names(s.tool_defs)
        self.assertNotIn("list_dir", n0)
        s.set_tool("list_dir", True)
        n1 = names(s.tool_defs)
        self.assertIn("list_dir", n1)
        s.set_tool("list_dir", False)
        self.assertEqual(names(s.tool_defs), n1)                                     # 끌 때는 빼지 않는다
        self.assertNotIn("list_dir", s.tool_names)


if __name__ == "__main__":
    unittest.main()
