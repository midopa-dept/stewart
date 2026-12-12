"""판 182 ③: 무인 차례에서 저장소 기록을 다시 쓰는 명령(filter-repo · filter-branch · bfg · rebase · reset --hard <대상>)은 처음 한 번 되돌린다.

P-E11 과제 8(sanitize-git-repo)은 17걸음에 다 끝낸 뒤 git filter-repo 로 기록을 다시 써, 채점이 기준으로 보는 원래 커밋을 지웠다.
같은 동사를 다시 보내면 그대로 돈다. amend · force push · update-ref 는 넣지 않는다(P-* 40칸에서 통과 칸의 정상 흐름에서만 나옴).
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stewart import osdep, tools as T, unattended as U

HIT = {"git filter-repo --replace-text /tmp/r.txt --force": "filter-repo",
       "cd r && git -C . filter-branch --tree-filter 'x' HEAD": "filter-branch",
       "python3 -m git_filter_repo --replace-text r --force": "filter-repo",
       "java -jar /opt/bfg-1.14.0.jar --replace-text p": "bfg",
       "bfg --delete-files id_rsa": "bfg",
       "git rebase -i HEAD~3": "rebase",
       "git -c user.name=x rebase main": "rebase",
       "git reset --hard HEAD~2": "reset-hard",
       "sudo git reset --hard origin/main": "reset-hard",
       "git status; git reset --hard abc123 && git log": "reset-hard"}
MISS = ("git rebase --continue", "git rebase --abort", "git reset --hard", "git reset --hard HEAD", "git reset --soft HEAD~1",
        "git commit --amend -m x", "git push --force origin main", "git push -f", "git update-ref -d refs/x",
        "echo \"git filter-repo\"", "grep filter-branch log.txt", "python3 -m git_filter_repo --version",
        "git filter-repo --version", "git filter-repo --analyze", "git log --oneline")


class TVerb(unittest.TestCase):
    def test_hits(self):
        for c, v in HIT.items():
            self.assertEqual(U.rewrite_verb(c), v, c)

    def test_misses(self):
        for c in MISS:
            self.assertIsNone(U.rewrite_verb(c), c)


class TTool(unittest.TestCase):
    def setUp(self):
        self.wd = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: shutil.rmtree(self.wd, ignore_errors=True))
        p = mock.patch.dict(os.environ, {"STEWART_PIPE_HANG": "0"})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop(U.ENV_REWRITE, None)

    def env(self, unattended=True):
        e = T.ToolEnv(self.wd, unattended=unattended, solo=U.new_solo() if unattended else None)
        self.addCleanup(lambda: T.close_env(e))
        return e

    def test_first_returned_then_runs(self):
        e = self.env()
        cmd = "echo ran > out.txt; git reset --hard HEAD~1 2>/dev/null; true"
        ok, res = T.execute(e, "run_shell", {"command": cmd})
        self.assertFalse(ok)
        self.assertIn("`reset-hard` 는 저장소 기록을 다시 쓴다", res)
        self.assertIn("(보내지 않았다)", res)
        self.assertFalse((self.wd / "out.txt").exists())                # 명령 전체를 보내지 않았다
        ok, res = T.execute(e, "run_shell", {"command": cmd})
        self.assertTrue(ok, res)
        self.assertTrue((self.wd / "out.txt").exists())
        notes = [(n["action"], n["detail"]["verb"]) for n in e.component_notes if n["name"] == "history_rewrite"]
        self.assertEqual(notes, [("return_to_model", "reset-hard"), ("allow", "reset-hard")])
        self.assertEqual(e.solo["rewrites"], [cmd])
        self.assertEqual(U.summary(e.solo)["rewrites"], [cmd])
        self.assertIn("저장소 기록 다시 쓰기", U.section(e.solo))

    def test_other_verb_warned_again(self):
        e = self.env()
        self.assertFalse(T.execute(e, "run_shell", {"command": "git rebase -i HEAD~2"})[0])
        ok, res = T.execute(e, "run_shell", {"command": "git filter-branch --help >/dev/null; git filter-branch -f HEAD"})
        self.assertFalse(ok)
        self.assertIn("`filter-branch`", res)

    def test_attended_and_off_run(self):
        e = self.env(unattended=False)
        self.assertNotIn("기록을 다시 쓴다", T.execute(e, "run_shell", {"command": "git reset --hard HEAD~1; true"})[1])
        e2 = self.env()
        with mock.patch.dict(os.environ, {U.ENV_REWRITE: "0"}):
            self.assertNotIn("기록을 다시 쓴다", T.execute(e2, "run_shell", {"command": "git reset --hard HEAD~1; true"})[1])
        self.assertEqual(U.summary(e2.solo), {"installs": [], "outside_writes": []})   # 옛 요약 꼴 그대로

    @unittest.skipIf(osdep.IS_WIN or not shutil.which("git"), "git · POSIX")
    def test_real_repo(self):
        g = lambda *a: subprocess.run(["git", *a], cwd=self.wd, capture_output=True, text=True, check=True).stdout.strip()   # noqa: E731
        g("init", "-q")
        for i in (1, 2):
            (self.wd / "f.txt").write_text(str(i))
            g("add", "f.txt")
            g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", f"c{i}")
        head = g("rev-parse", "HEAD")
        e = self.env()
        self.assertFalse(T.execute(e, "run_shell", {"command": "git reset --hard HEAD~1"})[0])
        self.assertEqual(g("rev-parse", "HEAD"), head)                  # 첫 번째는 저장소 그대로
        self.assertTrue(T.execute(e, "run_shell", {"command": "git reset --hard HEAD~1"})[0])
        self.assertNotEqual(g("rev-parse", "HEAD"), head)


if __name__ == "__main__":
    unittest.main()
