"""판 177: 판 172 무인 요약 접기의 '과제 원문 머리 두기'를 STEWART_PROGRESS 아래로 묶는다(D2b: 손잡이를 다 끄면 판 170.2 꼴).

- 켬(기본): 요약 접기 뒤 첫 user 말 머리에 [과제 원문] + 진행 노트(판 172 시험이 본다).
- STEWART_PROGRESS=0: 과제 원문 머리도 진행 노트도 없다(task_kept False).
"""

import os
import unittest
from unittest import mock

from stewart import chat as C
from tests.test_u172_long_run2 import Base


class THead(Base):
    def fold(self, env):
        with mock.patch.dict(os.environ, env):
            s = self.sess()
        s.messages += [{"role": "user", "content": "과제: 파일 셋을 고쳐라"}]
        for i in range(12):
            s.messages += [{"role": "assistant", "content": f"걸음 {i}"}, {"role": "user", "content": f"계속 {i}"}]
        with mock.patch.object(C, "ask_summary", return_value="요약 글"):
            return s, s.summarize("auto")

    def test_on(self):
        s, info = self.fold({})
        self.assertEqual((info["task_kept"], info["progress_note"]), (True, True))
        self.assertTrue(s.messages[1]["content"].startswith("[과제 원문]\n과제: 파일 셋을 고쳐라"))

    def test_progress_off_no_head(self):
        s, info = self.fold({"STEWART_PROGRESS": "0"})
        self.assertEqual((info["task_kept"], info["progress_note"]), (False, False))
        self.assertTrue(s.messages[1]["content"].startswith("[엔진] 앞 대화 요약"))
        self.assertNotIn("[과제 원문]", s.messages[1]["content"])


if __name__ == "__main__":
    unittest.main()
