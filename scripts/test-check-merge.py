"""Offline self-tests. Git runs in a disposable fixture. GitHub responses are synthetic."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("check_merge", Path(__file__).with_name("check-merge.py"))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
REPO = "zrd-fixture/Team.Radio_2026"


class ReadOnlyGate(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args]).decode().strip()

    def setUp(self):
        work = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(contextlib.chdir(work))
        self.enterContext(patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_COUNT": "0",
            "GIT_AUTHOR_NAME": "Local Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
            "GIT_COMMITTER_NAME": "Local Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        }))
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
            os.environ.pop(key, None)
        self.git("init", "-q", "--initial-branch=develop")
        self.git("config", "--local", "zrd.repository", REPO)
        self.git("remote", "add", "origin", f"https://github.com/{REPO}.git")
        self.info = {"full_name": REPO, "private": True}
        self.git("commit", "--allow-empty", "-qm", "Local base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/main", self.base)
        workflow = Path(gate.WORKFLOW)
        workflow.parent.mkdir(parents=True)
        workflow.write_text("name: zrd-local\n", encoding="utf-8")
        self.git("add", gate.WORKFLOW)
        self.git("commit", "-qm", "Local candidate")
        self.candidate = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/develop", self.candidate)
        self.flags = ["--main", self.base, "--develop", self.candidate]
        self.run_info = dict(
            workflow_id=4, name=gate.NAME, path=gate.WORKFLOW, head_sha=self.candidate,
            head_branch="develop", event="push", status="completed", conclusion="success",
            id=9, run_number=3, run_attempt=1, repository={"full_name": REPO},
            head_repository={"full_name": REPO},
        )
        self.runs = [self.run_info]
        self.workflow = dict(id=4, name=gate.NAME, path=gate.WORKFLOW, state="active")
        self.calls = []
        real = gate.command

        def fake_command(*args):
            if args[0] == "git":
                assert args[3] in {"remote", "rev-parse", "status", "symbolic-ref", "merge-base",
                                   "cat-file", "config"}
                if args[3] == "config":
                    self.assertEqual(args[4:], ("--local", "--no-includes", "--get-all", "zrd.repository"))
                return real(*args)
            self.assertEqual(args[:-1], ("gh", "api", "--hostname", "github.com", "--method", "GET"))
            if args[-1] == "repos/" + REPO:
                self.calls.append("repository")
                return json.dumps(self.info)
            self.assertTrue(args[-1].startswith(f"repos/{REPO}/"))
            path = args[-1].removeprefix(f"repos/{REPO}/")
            self.calls.append(path)
            if path.startswith("branches/"):
                name = path.split("/")[1]
                sha = self.candidate if name == "develop" else self.base
                return json.dumps({"name": name, "commit": {"sha": sha}})
            if path == "actions/workflows/test.yml":
                return json.dumps(self.workflow)
            self.assertEqual(path, "actions/workflows/4/runs?branch=develop&event=push"
                             f"&head_sha={self.candidate}&per_page=100")
            return json.dumps({"workflow_runs": self.runs, "total_count": len(self.runs)})

        self.enterContext(patch.object(gate, "command", fake_command))

    def test_exact_revision_and_read_only_calls(self):
        self.assertEqual(gate.check(self.candidate, self.base), (REPO, 9))
        self.assertEqual(self.calls.count("repository"), 2)
        self.assertEqual(self.calls.count("branches/main"), 2)
        self.assertEqual(self.calls.count("branches/develop"), 2)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.candidate)
        self.assertFalse(self.git("status", "--porcelain"))

    def test_cli_prints_team_url(self):
        self.git("remote", "set-url", "origin", f"git@github.com:{REPO}.git")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(gate.main(self.flags), 0)
        self.assertIn(f"https://github.com/{REPO}/actions/runs/9", out.getvalue())

    def test_missing_invalid_or_duplicate_pin_is_rejected_locally(self):
        self.git("config", "--local", "--unset-all", "zrd.repository")
        with self.assertRaises(gate.Blocked):
            gate.check(self.candidate, self.base)
        for value in ["broken", "owner/..", "owner/foo.git", "owner/a?x=1", "owner/a/b", "user@host/a"]:
            self.git("config", "--local", "zrd.repository", value)
            with self.assertRaises(gate.Blocked):
                gate.repository()
        self.git("config", "--local", "zrd.repository", REPO)
        self.git("config", "--local", "--add", "zrd.repository", "another/fixture")
        with self.assertRaises(gate.Blocked):
            gate.repository()
        self.assertFalse(self.calls)

    def test_unexpected_team_or_push_url(self):
        self.git("config", "--local", "zrd.repository", "another/repo")
        with self.assertRaises(gate.Blocked):
            gate.check(self.candidate, self.base)
        self.git("config", "--local", "zrd.repository", REPO)
        self.git("remote", "set-url", "--push", "origin", "git@github.com:other/repo.git")
        with self.assertRaises(gate.Blocked):
            gate.check(self.candidate, self.base)
        self.assertFalse(self.calls)

    def test_private_team_repository_required(self):
        for info in [{"full_name": REPO, "private": False}, {"full_name": REPO},
                     {"full_name": "another/repo", "private": True}]:
            self.info = info
            with self.assertRaises(gate.Blocked):
                gate.check(self.candidate, self.base)
        self.assertEqual(self.calls, ["repository"] * 3)

    def test_dirty_untracked_or_staged(self):
        Path("draft").write_text("fixture")
        with self.assertRaises(gate.Blocked):
            gate.check(self.candidate, self.base)
        self.git("add", "draft")
        with self.assertRaises(gate.Blocked):
            gate.check(self.candidate, self.base)
        self.assertFalse(self.calls)

    def test_wrong_or_abbreviated_revision(self):
        for candidate in [self.candidate[:7], self.base, "0"*40]:
            with self.assertRaises(gate.Blocked):
                gate.check(candidate, self.base)
        self.git("update-ref", "refs/remotes/origin/develop", self.base)
        with self.assertRaises(gate.Blocked):
            gate.check(self.candidate, self.base)
        self.assertFalse(self.calls)

    def test_main_is_not_ancestor(self):
        other = self.git("commit-tree", "HEAD^{tree}", "-m", "Unrelated local root")
        self.git("update-ref", "refs/remotes/origin/main", other)
        with self.assertRaises(gate.Blocked):
            gate.check(self.candidate, other)
        self.assertFalse(self.calls)

    def test_untrusted_origin(self):
        self.git("remote", "set-url", "origin", "https://example.invalid/unrelated.git")
        with self.assertRaises(gate.Blocked):
            gate.check(self.candidate, self.base)
        self.assertFalse(self.calls)

    def test_ci_invalid_or_pending(self):
        for change in [{"status": "queued"}, {"head_sha": self.base}, {"name": "another"},
                       {"conclusion": "cancelled"}, {"event": "pull_request"}, {"workflow_id": 5},
                       {"head_repository": {"full_name": "other/repo"}}, {"head_branch": "main"}]:
            self.runs = [{**self.run_info, **change}]
            with self.assertRaises(gate.Blocked):
                gate.ci(REPO, self.candidate)
        self.runs = []
        with self.assertRaises(gate.Blocked):
            gate.ci(REPO, self.candidate)

    def test_newer_failure_blocks_old_success(self):
        self.runs.append({**self.run_info, "run_attempt": 2, "conclusion": "failure"})
        with self.assertRaises(gate.Blocked):
            gate.ci(REPO, self.candidate)

    def test_branch_advance_after_ci_blocks(self):
        original = gate.github

        def moved(repo, path=""):
            if path == "branches/main" and path in self.calls:
                return {"name": "main", "commit": {"sha": "0"*40}}
            return original(repo, path)

        with patch.object(gate, "github", moved), self.assertRaises(gate.Blocked):
            gate.check(self.candidate, self.base)

    def test_client_error_never_echoes_credentials(self):
        synthetic = "synthetic-credential-not-for-output"
        with patch.object(gate, "command", return_value=synthetic), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(gate.main(self.flags), 1)
            self.assertNotIn(synthetic, err.getvalue())
        with patch.object(gate, "command", return_value=synthetic), self.assertRaises(gate.Blocked):
            gate.github(REPO, "actions/workflows/test.yml")


if __name__ == "__main__":
    unittest.main()
