import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("run_record", Path(__file__).with_name("run-record.py"))
rr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rr)


def run_dir(root, files, argv=("python3", "scripts/agent.py", "--", "agy", "--model", "gemini-x", "-p", "go")):
    d = Path(root) / "deep-test-20261122-095202-cd3b"
    d.mkdir()
    (d / "cmd").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
    for name, content in files.items():
        (d / name).write_text(content)
    return d


class RunRecordTest(unittest.TestCase):
    def test_running_record(self):
        with tempfile.TemporaryDirectory() as root:
            d = run_dir(root, {"started": "2026-11-22T09:52:02Z", "timeout": "2h"})
            rec = rr.build_record(d, "owner/app", "start", host="h")
        self.assertEqual(rec["kind"], "deep-test")
        self.assertEqual(rec["status"], "running")
        self.assertEqual(rec["deadline"], "2026-11-22T11:52:02Z")
        self.assertEqual((rec["engine"], rec["model"]), ("antigravity", "gemini-x"))

    def test_finish_uses_the_agents_result(self):
        result = {"status": "failed", "summary": "3/4 pass", "target": {"sha": "a" * 40, "env": "staging"},
                  "checks": [{"name": "voiceover", "result": "fail", "note": "drift 300 ms"},
                             {"name": "bogus", "result": "maybe"}],
                  "links": [{"label": "log", "url": "https://x/y"}, {"url": "file:///etc/passwd"}],
                  "issues": ["app#90", "not an issue"], "log": "raw log must not be kept"}
        with tempfile.TemporaryDirectory() as root:
            d = run_dir(root, {"started": "2026-11-22T09:52:02Z", "exit": "0", "ended": "2026-11-22T11:00:00Z",
                               "result.json": json.dumps(result)})
            rec = rr.build_record(d, "owner/app", "finish", host="h")
        self.assertEqual(rec["status"], "failed")
        self.assertEqual([c["name"] for c in rec["checks"]], ["voiceover"])
        self.assertEqual(rec["links"], [{"label": "log", "url": "https://x/y"}])
        self.assertEqual(rec["issues"], ["app#90"])
        self.assertNotIn("log", rec)
        self.assertEqual(rec["exit"], 0)

    def test_status_without_a_verdict(self):
        self.assertEqual(rr.final_status("0", False, {}), "done")
        self.assertEqual(rr.final_status("1", False, {}), "error")
        self.assertEqual(rr.final_status("124", False, {"status": "passed"}), "timeout")
        self.assertEqual(rr.final_status("124", True, {}), "stopped")

    def test_bad_result_json(self):
        with tempfile.TemporaryDirectory() as root:
            d = run_dir(root, {"exit": "0", "result.json": "{not json"})
            rec = rr.build_record(d, "owner/app", "finish", host="h")
        self.assertEqual(rec["status"], "done")
        self.assertIn("note", rec)

    def test_index_is_newest_first_and_replaces_the_run(self):
        index = {"runs": [{"id": "a", "started": "2026-11-20T00:00:00Z"},
                          {"id": "deep-test-20261122-095202-cd3b", "status": "running", "started": "2026-11-22T09:52:02Z"}]}
        rec = {"id": "deep-test-20261122-095202-cd3b", "kind": "deep-test", "status": "passed",
               "started": "2026-11-22T09:52:02Z", "checks": [{"name": "x", "result": "pass"}]}
        out = rr.merge_index(index, rec)
        self.assertEqual([r["id"] for r in out["runs"]], ["deep-test-20261122-095202-cd3b", "a"])
        self.assertEqual(out["runs"][0]["status"], "passed")
        self.assertNotIn("checks", out["runs"][0])

    def test_engines_and_limits(self):
        self.assertEqual(rr.engine_of(["codex", "exec", "-m", "gpt-6.1-sol", "x"]), ("codex", "gpt-6.1-sol"))
        self.assertEqual(rr.engine_of(["bash", "-c", "true"]), (None, None))
        self.assertEqual(rr.seconds("210m"), 12600)
        self.assertIsNone(rr.seconds("soon"))


if __name__ == "__main__":
    unittest.main()
