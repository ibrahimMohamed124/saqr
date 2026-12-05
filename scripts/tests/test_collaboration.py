import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import call, patch

spec = importlib.util.spec_from_file_location("guard", Path(__file__).resolve().parents[1] / "check_collaboration.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class GitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.temp.name)
        self.git("init", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        Path("shared.txt").write_text("original\n")
        self.base = self.commit("base")

    def git(self, *args):
        return subprocess.check_output(["git", *args], text=True, stderr=subprocess.STDOUT).strip()

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD")

    def test_fresh(self):
        Path("ours.txt").write_text("feature\n")
        head = self.commit("feature")
        self.assertEqual(guard.baseline_status(self.base, head), (True, True))
        self.assertEqual(guard.changed_files(self.base, head), {"ours.txt"})

    def test_canonical_tip_uses_requested_target_branch(self):
        tip = "a" * 40
        with patch.object(guard, "git") as mocked_git:
            mocked_git.side_effect = [
                subprocess.CompletedProcess([], 0, "", ""),
                subprocess.CompletedProcess([], 0, "", ""),
                subprocess.CompletedProcess([], 0, f"{tip}\n", ""),
            ]
            self.assertEqual(guard.canonical_tip("feat/i04-vat-rules-clean"), tip)

        self.assertEqual(
            mocked_git.call_args_list,
            [
                call("check-ref-format", "--branch", "feat/i04-vat-rules-clean", check=False),
                call(
                    "fetch",
                    "--no-tags",
                    "--no-recurse-submodules",
                    "https://github.com/ibrahimMohamed124/saqr.git",
                    "refs/heads/feat/i04-vat-rules-clean",
                ),
                call("rev-parse", "--verify", "FETCH_HEAD^{commit}"),
            ],
        )

    def test_stale_and_conflicting(self):
        self.git("switch", "-c", "feature")
        Path("shared.txt").write_text("feature\n")
        feature = self.commit("feature")
        self.git("switch", "main")
        Path("different.txt").write_text("upstream\n")
        clean = self.commit("upstream")
        self.assertEqual(guard.baseline_status(clean, feature), (False, True))
        Path("shared.txt").write_text("upstream\n")
        conflict = self.commit("conflict")
        self.git("switch", "feature")
        before = self.git("status", "--porcelain")
        self.assertEqual(guard.baseline_status(conflict, feature), (False, False))
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual(self.git("rev-parse", "HEAD"), feature)


class OwnershipTests(unittest.TestCase):
    def test_order(self):
        rules = [{"pattern": "web/src/lib/api/*", "owner": "Shared"},
                 {"pattern": "web/*", "owner": "Roxy"}]
        self.assertEqual(guard.file_owner("web/src/lib/api/http.ts", rules), "Shared")
        self.assertEqual(guard.file_owner("web/src/app/page.tsx", rules), "Roxy")

    def test_overlap_excludes_current_and_includes_rename(self):
        def pages(path, query=""):
            if path == "pulls":
                return iter([{"number": 1}, {"number": 2}])
            self.assertEqual(path, "pulls/2/files")
            return iter([{"filename": "new.md", "previous_filename": "old.md"}])
        with patch.object(guard, "api_pages", side_effect=pages):
            self.assertEqual(guard.overlaps({"old.md"}, 1), 1)
