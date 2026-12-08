"""Tests for sprite-config.py (workers.yaml settings for the agent-machine scripts)."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SOURCE = Path(__file__).with_name("sprite-config.py")


class SpriteConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def read(self, key):
        env = dict(os.environ, BRAIN_ROOT=str(self.root))
        return subprocess.run([sys.executable, str(SOURCE), key], capture_output=True, text=True, env=env)

    def test_missing_file_or_key_exits_1(self):
        self.assertEqual(self.read("sprites.timezone").returncode, 1)
        (self.root / "workers.yaml").write_text("jobs:\n  develop: [a]\n")
        out = self.read("sprites.timezone")
        self.assertEqual((out.returncode, out.stdout), (1, ""))

    def test_scalars_lists_and_mappings(self):
        (self.root / "workers.yaml").write_text(
            "jobs:\n  develop: [a]\n  release: [b]\n"
            "sprites:\n  timezone: Europe/Paris\n"
            "  lane_clone:\n    apt: [ffmpeg, xvfb]\n    checks:\n      ff: ffmpeg -version\n")
        self.assertEqual(self.read("sprites.timezone").stdout, "Europe/Paris\n")
        self.assertEqual(self.read("sprites.lane_clone.apt").stdout, "ffmpeg\nxvfb\n")
        self.assertEqual(self.read("sprites.lane_clone.checks").stdout, "ff\tffmpeg -version\n")
        self.assertEqual([l.split("\t")[0] for l in self.read("jobs").stdout.split("\n") if l], ["develop", "release"])


if __name__ == "__main__":
    unittest.main()
