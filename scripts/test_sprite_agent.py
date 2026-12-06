"""Offline integration tests for independent clones and per-role process locks."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


SOURCE = Path(__file__).with_name("sprite-agent.py")
spec = importlib.util.spec_from_file_location("sprite_agent", SOURCE)
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.git("init", "-b", "main", self.source)
        self.git("-C", self.source, "config", "user.name", "Workspace test")
        self.git("-C", self.source, "config", "user.email", "test@example.invalid")
        (self.source / "tracked").write_text("initial\n")
        (self.source / ".gitignore").write_text("repos/\n")
        (self.source / "repos.yaml").write_text("repos:\n  app:\n    remote: " + str(self.source) + "\n    path: repos/app\n    branch: main\n")
        self.commit("initial")

    def git(self, *args):
        return subprocess.run(["git", *map(str, args)], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message):
        self.git("-C", self.source, "add", ".")
        self.git("-C", self.source, "commit", "-m", message)

    def prepare(self, role):
        return agent.prepare_clone(str(self.source), self.root / role / "brain")

    def test_provider_env_loads_claude_token_only_when_missing(self):
        with tempfile.TemporaryDirectory() as home:
            token = Path(home) / ".config" / "claude-code" / "oauth-token"
            token.parent.mkdir(parents=True)
            token.write_text("tok\n")
            self.assertEqual(agent.provider_env({}, home)["CLAUDE_CODE_OAUTH_TOKEN"], "tok")
            self.assertEqual(agent.provider_env({"CLAUDE_CODE_OAUTH_TOKEN": "x"}, home)["CLAUDE_CODE_OAUTH_TOKEN"], "x")
        with tempfile.TemporaryDirectory() as home:
            self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", agent.provider_env({}, home))

    def test_provider_env_loads_configured_keys(self):
        with tempfile.TemporaryDirectory() as home:
            for rel, value in (("svc-a/key", "a_k\n"), ("svc-b/key", "b_k\n")):
                path = Path(home) / ".config" / rel
                path.parent.mkdir(parents=True)
                path.write_text(value)
            files = {"A_API_KEY": "svc-a/key", "B_API_KEY": "svc-b/key"}
            env = agent.provider_env({"B_API_KEY": "set"}, home, files)
            self.assertEqual(env["A_API_KEY"], "a_k")
            self.assertEqual(env["B_API_KEY"], "set")

    def test_provider_files_merge_workers_yaml(self):
        self.assertEqual(agent.provider_files(self.source), agent.PROVIDER_FILES)
        (self.source / "workers.yaml").write_text("sprites:\n  env_files:\n    A_API_KEY: svc-a/key\n")
        files = agent.provider_files(self.source)
        self.assertEqual(files["A_API_KEY"], "svc-a/key")
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", files)

    def test_roles_have_independent_refs_files_and_dependency_directories(self):
        a, b = self.prepare("autopilot"), self.prepare("release")
        self.git("-C", a, "checkout", "-b", "experiment")
        (a / "tracked").write_text("private edit\n")
        (a / "node_modules").mkdir()
        (a / "node_modules" / "private").write_text("dependency")
        self.assertEqual((b / "tracked").read_text(), "initial\n")
        self.assertEqual(self.git("-C", b, "branch", "--show-current"), "main")
        self.assertFalse((b / "node_modules").exists())
        self.assertNotEqual((a / ".git").resolve(), (b / ".git").resolve())

    def test_clean_workspace_fast_forwards_without_touching_other_role(self):
        a, b = self.prepare("autopilot"), self.prepare("release")
        (self.source / "tracked").write_text("upstream\n")
        self.commit("advance upstream")
        self.prepare("autopilot")
        self.assertEqual((a / "tracked").read_text(), "upstream\n")
        self.assertEqual((b / "tracked").read_text(), "initial\n")

    def test_fresh_clone_can_commit_and_existing_identity_is_preserved(self):
        a = self.prepare("autopilot")
        (a / "new-file").write_text("new work")
        self.git("-C", a, "add", "new-file")
        self.git("-C", a, "commit", "-m", "agent work")
        self.git("-C", a, "config", "user.name", "Custom identity")
        agent.configure_identity(a)
        self.assertEqual(self.git("-C", a, "config", "--get", "user.name"), "Custom identity")

    def test_dirty_workspace_is_preserved(self):
        a = self.prepare("autopilot")
        (a / "tracked").write_text("unfinished work\n")
        with self.assertRaisesRegex(RuntimeError, "uncommitted work"):
            self.prepare("autopilot")
        self.assertEqual((a / "tracked").read_text(), "unfinished work\n")

    def test_wrong_branch_is_preserved(self):
        a = self.prepare("autopilot")
        self.git("-C", a, "checkout", "-b", "unfinished")
        with self.assertRaisesRegex(RuntimeError, "not on main"):
            self.prepare("autopilot")
        self.assertEqual(self.git("-C", a, "branch", "--show-current"), "unfinished")

    def test_diverged_local_commits_are_preserved(self):
        a = self.prepare("autopilot")
        self.git("-C", a, "config", "user.name", "Test")
        self.git("-C", a, "config", "user.email", "test@example.invalid")
        (a / "local").write_text("unpublished")
        self.git("-C", a, "add", "local")
        self.git("-C", a, "commit", "-m", "local work")
        old = self.git("-C", a, "rev-parse", "HEAD")
        (self.source / "upstream").write_text("new upstream")
        self.commit("upstream work")
        with self.assertRaises(subprocess.CalledProcessError):
            self.prepare("autopilot")
        self.assertEqual(self.git("-C", a, "rev-parse", "HEAD"), old)
        self.assertEqual((a / "local").read_text(), "unpublished")

    def test_symlinked_role_cannot_alias_another_workspace(self):
        self.prepare("autopilot")
        (self.root / "release").symlink_to(self.root / "autopilot", target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, "symlink"):
            self.prepare("release")

    def test_linked_worktree_is_rejected(self):
        a = self.prepare("autopilot")
        b = self.root / "release" / "brain"
        b.parent.mkdir()
        self.git("-C", a, "worktree", "add", "-b", "release", b)
        with self.assertRaisesRegex(RuntimeError, "independent Git clone"):
            self.prepare("release")

    def test_registry_clones_live_inside_role_workspace(self):
        a = self.prepare("pm")
        for remote, path, branch in agent.repo_settings(a, ["app"]):
            agent.prepare_clone(remote, path, branch)
        self.assertTrue((a / "repos/app/.git").is_dir())

    def test_registry_rejects_path_escape(self):
        a = self.prepare("pm")
        (a / "repos.yaml").write_text("repos:\n  bad:\n    remote: ignored\n    path: ../release\n")
        with self.assertRaisesRegex(RuntimeError, "repos/<name>"):
            agent.repo_settings(a, ["bad"])

    def test_instance_lock_allows_same_role_concurrency_but_prevents_folder_reuse(self):
        locks = self.root / "workspaces"
        a = agent.lock_instance(locks, "autopilot", "one")
        try:
            with self.assertRaisesRegex(RuntimeError, "instance autopilot/one"):
                agent.lock_instance(locks, "autopilot", "one")
            b = agent.lock_instance(locks, "autopilot", "two")
            os.close(b)
        finally:
            os.close(a)
        os.close(agent.lock_instance(locks, "autopilot", "one"))

    def launch(self, role, code, instance=None):
        args = ["sprite-agent.py", "--role", role, "--root", str(self.root / "workspaces"), "--repo", "app"]
        if instance:
            args += ["--instance", instance]
        bootstrap = ("import importlib.util,sys; "
                     f"s=importlib.util.spec_from_file_location('agent',{str(SOURCE)!r}); "
                     "m=importlib.util.module_from_spec(s);s.loader.exec_module(m); "
                     f"m.REMOTE={str(self.source)!r}; "
                     f"sys.argv={args!r}+['--',sys.executable,'-c',{code!r}];m.main()")
        return subprocess.Popen([sys.executable, "-c", bootstrap], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_lock_survives_exec_and_environment_uses_private_paths(self):
        marker = self.root / "ready.json"
        code = f"import os,json,time,pathlib;pathlib.Path({str(marker)!r}).write_text(json.dumps(dict(os.environ)));time.sleep(1)"
        worker = self.launch("autopilot", code, "one")
        self.addCleanup(lambda: worker.poll() is None and worker.kill())
        deadline = time.monotonic() + 5
        while not marker.exists() and worker.poll() is None and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(marker.exists(), worker.stderr.read() if worker.poll() is not None else "worker not ready")
        env = json.loads(marker.read_text())
        self.assertEqual(env["HOME"], os.environ["HOME"])
        self.assertEqual(env["AGENT_ROLE"], "autopilot")
        self.assertTrue(Path(env["BRAIN_WORKSPACE"]).is_dir())
        self.assertTrue(Path(env["TMPDIR"]).is_relative_to(Path(env["AGENT_RUN_DIR"])))
        blocked = self.launch("autopilot", "pass", "one")
        _, stderr = blocked.communicate(timeout=5)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("instance autopilot/one", stderr)
        other = self.launch("autopilot", "pass", "two")
        _, stderr = other.communicate(timeout=5)
        self.assertEqual(other.returncode, 0, stderr)
        worker.communicate(timeout=5)
        self.assertEqual(worker.returncode, 0)
        again = self.launch("autopilot", "pass", "one")
        _, stderr = again.communicate(timeout=5)
        self.assertEqual(again.returncode, 0, stderr)

    def test_default_instances_of_same_role_get_different_folders(self):
        markers = [self.root / f"instance-{n}.json" for n in range(2)]
        workers = [self.launch("autopilot", f"import os,json,pathlib;pathlib.Path({str(marker)!r}).write_text(json.dumps(dict(os.environ)))") for marker in markers]
        for worker in workers:
            _, stderr = worker.communicate(timeout=5)
            self.assertEqual(worker.returncode, 0, stderr)
        envs = [json.loads(marker.read_text()) for marker in markers]
        self.assertNotEqual(envs[0]["AGENT_INSTANCE"], envs[1]["AGENT_INSTANCE"])
        self.assertNotEqual(envs[0]["BRAIN_WORKSPACE"], envs[1]["BRAIN_WORKSPACE"])


if __name__ == "__main__":
    unittest.main()
