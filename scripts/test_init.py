"""init.sh --add: building blocks land in a fresh workspace without overwriting anything."""
import os
import shutil
import subprocess
import tempfile
import unittest

CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class InitAddTest(unittest.TestCase):
    def setUp(self):
        self.ws = tempfile.mkdtemp()
        shutil.copytree(CORE, os.path.join(self.ws, "core"),
                        ignore=shutil.ignore_patterns(".git", "boss"))
        subprocess.run(["git", "init", "-q"], cwd=self.ws, check=True)
        self.run_init("--owner", "Alice", "--github", "alice", "--name", "ws")

    def tearDown(self):
        shutil.rmtree(self.ws)

    def run_init(self, *args, check=True):
        return subprocess.run(["bash", "core/init.sh", *args], cwd=self.ws, check=check,
                              capture_output=True, text=True)

    def read(self, path):
        with open(os.path.join(self.ws, path)) as f:
            return f.read()

    def test_list(self):
        out = self.run_init("--add").stdout
        for block in ("release", "deep-test", "product-manager", "orchestrator", "prod-access"):
            self.assertIn(block, out)

    def test_add_links_skill_copies_local_and_adds_rule(self):
        self.run_init("--add", "release", "prod-access")
        self.assertEqual(os.readlink(os.path.join(self.ws, ".claude/skills/release")),
                         "../../core/blocks/release")
        local = self.read(".claude/skills/release-local/SKILL.md")
        self.assertIn("name: release-local", local)
        claude = self.read("CLAUDE.md")
        rules, recipes = claude.index("## Rules"), claude.index("## Recipes")
        for marker in ("<!-- block: release -->", "<!-- block: prod-access -->"):
            self.assertTrue(rules < claude.index(marker) < recipes, marker)
        self.assertIn("needs Alice's OK", claude)
        self.assertNotIn("{{", claude)

    def test_add_twice_keeps_edits(self):
        self.run_init("--add", "product-manager", "task-ownership")
        local = os.path.join(self.ws, ".claude/skills/product-manager-local/SKILL.md")
        with open(local, "a") as f:
            f.write("mine\n")
        self.run_init("--add", "product-manager", "task-ownership")
        self.assertTrue(self.read(".claude/skills/product-manager-local/SKILL.md").endswith("mine\n"))
        self.assertEqual(self.read("CLAUDE.md").count("<!-- block: task-ownership -->"), 1)

    def test_no_rules_section_appends_one(self):
        with open(os.path.join(self.ws, "CLAUDE.md"), "w") as f:
            f.write("# Brain\n\n## Recipes\n\nnone\n")
        self.run_init("--add", "fix-friction")
        claude = self.read("CLAUDE.md")
        self.assertLess(claude.index("## Recipes"), claude.index("## Rules"))
        self.assertIn("<!-- block: fix-friction -->", claude)

    def test_unknown_block_fails(self):
        self.assertNotEqual(self.run_init("--add", "nope", check=False).returncode, 0)


if __name__ == "__main__":
    unittest.main()
