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

    def test_title_and_report(self):
        result = {"title": "Daily product run", "report": "## Found\r\n- a  \n\n\n\n- b\x07\n" + "x" * 3000}
        with tempfile.TemporaryDirectory() as root:
            d = run_dir(root, {"started": "2026-11-22T09:52:02Z", "exit": "0", "task": "app#7",
                               "title": "Fix export\n", "result.json": json.dumps(result)})
            start = rr.build_record(d, "owner/app", "start", host="h")
            rec = rr.build_record(d, "owner/app", "finish", host="h")
        self.assertEqual((start["task"], start["title"]), ("app#7", "Fix export"))
        self.assertEqual(rec["title"], "Daily product run")
        self.assertTrue(rec["report"].startswith("## Found\n- a\n\n- b\n"))
        self.assertEqual(len(rec["report"]), rr.REPORT_LIMIT)
        entry = rr.index_entry({**rec, "task_status": "done"})
        self.assertEqual((entry["title"], entry["task"], entry["task_status"]), ("Daily product run", "app#7", "done"))
        self.assertNotIn("report", entry)

    def test_task_outcome(self):
        issue = {"state": "open", "labels": [{"name": "p1"}, {"name": "in-review"}]}
        comments = [{"created_at": "2026-11-22T09:00:00Z", "body": "older", "html_url": "https://g/1"},
                    {"created_at": "2026-11-22T10:00:00Z", "body": "<!-- log -->\nLog: shipped the fix", "html_url": "https://g/2"},
                    {"created_at": "2026-11-22T10:30:00Z", "body": "<!-- answer -->\nYes", "html_url": "https://g/3"}]
        calls = []

        def fake_gh(method, path, body=None, ok_missing=False):
            calls.append(path)
            return comments if "/comments" in path else issue
        real, rr.gh = rr.gh, fake_gh
        try:
            rec = {"task": "app#7", "started": "2026-11-22T09:52:02Z", "links": [{"label": "x", "url": "https://x"}]}
            rr.task_outcome("owner/app", rec)
            self.assertEqual(rec["task_status"], "input-needed")
            self.assertEqual(rec["report"], "Log: shipped the fix")
            self.assertEqual([l["label"] for l in rec["links"]], ["Task log", "x"])
            self.assertEqual(calls[0], "repos/owner/app/issues/7")
            kept = {"task": "7", "started": "2026-11-22T09:52:02Z", "report": "mine"}
            rr.task_outcome("owner/app", kept)
            self.assertEqual(kept["report"], "mine")
            rr.task_outcome("owner/app", {"started": "x"})   # not a task run: nothing to look up
            self.assertEqual(len(calls), 3)
        finally:
            rr.gh = real
        self.assertEqual(rr.task_status({"state": "closed", "state_reason": "completed"}), "done")
        self.assertEqual(rr.task_status({"state": "closed", "state_reason": "not_planned"}), "dropped")
        self.assertIsNone(rr.task_number("soon"))

    def test_engines_and_limits(self):
        self.assertEqual(rr.engine_of(["codex", "exec", "-m", "gpt-6.1-sol", "x"]), ("codex", "gpt-6.1-sol"))
        self.assertEqual(rr.engine_of(["bash", "-c", "true"]), (None, None))
        self.assertEqual(rr.seconds("210m"), 12600)
        self.assertIsNone(rr.seconds("soon"))


if __name__ == "__main__":
    unittest.main()
