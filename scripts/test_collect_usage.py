import importlib.util
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("collect_usage", Path(__file__).with_name("collect-usage.py"))
usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usage)


class UsageTests(unittest.TestCase):
    def test_codex_whitelists_windows_and_does_not_export_account_or_credit_ids(self):
        snapshot = usage.normalize_codex({"accountId": "private", "ordinaryUsageAllowed": False, "rateLimitResetCredits": {"credits": [{"id": "private-credit"}]},
            "rateLimitsByLimitId": {"codex": {"primary": {"usedPercent": 18, "windowDurationMins": 300, "resetsAt": 1794747583},
                "secondary": {"usedPercent": 42, "windowDurationMins": 10080}, "credits": {"balance": "2.5"}},
                "other": {"primary": {"usedPercent": 101, "windowDurationMins": 15}}}})
        self.assertEqual(3, len(snapshot["windows"]))
        self.assertEqual(300, snapshot["windows"][0]["window_minutes"])
        self.assertIsNone(snapshot["windows"][2]["used_percent"])
        self.assertNotIn("private", json.dumps(snapshot))
        self.assertEqual("2.5", snapshot["credits"])
        self.assertTrue(snapshot["quota_reached"])

    def test_claude_preserves_model_windows_and_does_not_export_other_data(self):
        s = usage.normalize_claude({"five_hour": {"utilization": 2, "resets_at": "2026-11-15T00:00:00Z"},
            "seven_day_sonnet": {"utilization": 35}, "email": "private@example.invalid"})
        self.assertEqual([300, 10080], [w["window_minutes"] for w in s["windows"]])
        self.assertNotIn("private", json.dumps(s))

    def test_refresh_failure_keeps_last_measurement_time_and_never_exports_raw_exception(self):
        old = {"providers": [{"key": "codex", "observed_at": "old-time", "windows": [{"used_percent": 20}]}]}
        with patch.object(usage, "codex", side_effect=ValueError("secret=bad")), \
             patch.object(usage, "claude", return_value={"auth_state": "unknown", "windows": []}), \
             patch.object(usage, "antigravity", return_value={"auth_state": "not_authenticated", "windows": []}):
            result = usage.collect(old, root="/nonexistent")
        codex = result["providers"][-1]
        self.assertEqual("old-time", codex["observed_at"])
        self.assertEqual(20, codex["windows"][0]["used_percent"])
        self.assertIn("error", codex)
        self.assertNotIn("secret", json.dumps(result))

    def test_engines_come_from_workers_yaml(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(["agy", "claude", "codex"], usage.engines(root))
            Path(root, "workers.yaml").write_text(
                "filter: []\njobs:\n  develop: [cc]\nworkers:\n  cc:\n    name: Claude Code\n    cli: claude\n"
                "  other:\n    cli: aider\n  cx:\n    cli: codex  # note\n")
            self.assertEqual(["claude", "codex"], usage.engines(root))

    def test_home_repo_outside_a_workspace_uses_the_last_published_repo(self):
        with tempfile.TemporaryDirectory() as state, tempfile.TemporaryDirectory() as root:
            with self.assertRaises(RuntimeError):
                usage.home_repo(state, root)
            Path(state, "repo").write_text("owner/brain\n")
            self.assertEqual("owner/brain", usage.home_repo(state, root))

    AGY_SCREEN = """└ Models & Quota
  Account: someone@example.invalid
GEMINI MODELS
  Models within this group: Gemini 4 Neon, Gemini 4 Hydrogen
  Weekly Limit Remaining
    [██████████████████████████████████░░░░░░░░░░░░░░░░] 68.05%
    Refreshes in 5d 20h 22m
  Five Hour Limit Remaining
    [████████████░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░] 24.89%
    Refreshes in 1h 22m
CLAUDE AND GPT MODELS
  Models within this group: Claude Opus 5.5, GPT-OSS 120B
  Weekly Limit Remaining
    [██████████████████████████████████████████████████] 100.00%
    Quota available
  Five Hour Limit Remaining
    [░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░] 0.00%
    Refreshes in 2h
  │Within each group, models share a weekly limit and a 5-hour limit.
"""

    def test_antigravity_usage_screen_parses_groups_and_never_exports_account(self):
        s = usage.parse_agy_usage(self.AGY_SCREEN, 1795800000)
        names = [w["name"] for w in s["windows"]]
        self.assertEqual(["Gemini · weekly", "Gemini · 5 hours", "Claude and GPT · weekly", "Claude and GPT · 5 hours"], names)
        self.assertEqual([31.95, 75.11, 0.0, 100.0], [w["used_percent"] for w in s["windows"]])
        self.assertEqual([10080, 300, 10080, 300], [w["window_minutes"] for w in s["windows"]])
        self.assertEqual(usage.iso(1795800000 + 82 * 60), s["windows"][1]["resets_at"])
        self.assertEqual("", s["windows"][2]["resets_at"])
        self.assertTrue(s["quota_reached"])
        self.assertNotIn("example", json.dumps(s))

    def test_antigravity_screen_without_quota_is_an_error_not_zero(self):
        with self.assertRaises(RuntimeError):
            usage.parse_agy_usage("Sign in with Google", 0)

    def test_antigravity_busy_keeps_last_measurement(self):
        with patch.object(usage.subprocess, "run", return_value=type("P", (), {"returncode": 0})()):
            with self.assertRaises(RuntimeError):
                usage.antigravity()

    def test_claude_rate_limit_event_converts_fractions_to_percent(self):
        s = usage.normalize_claude_event({"status": "allowed_warning", "utilization": 0.79, "rateLimitType": "seven_day",
            "unifiedWindows": {"five_hour": {"utilization": 0.56, "resetsAt": 1795853400, "status": "allowed"},
                               "seven_day": {"utilization": 0.79, "resetsAt": 1795989600, "status": "allowed_warning"}}})
        self.assertEqual([("five hour", 56.0, 300), ("seven day", 79.0, 10080)],
                         [(w["name"], w["used_percent"], w["window_minutes"]) for w in s["windows"]])
        self.assertFalse(s["quota_reached"])
        self.assertTrue(usage.normalize_claude_event({"unifiedWindows": {"five_hour": {"utilization": 1.0, "status": "rejected"}}})["quota_reached"])

    def test_claude_falls_back_to_probe_when_endpoint_refuses_token(self):
        with patch.dict(usage.os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": "t"}), \
             patch.object(usage.Path, "exists", return_value=False), \
             patch.object(usage, "claude_usage_endpoint", side_effect=PermissionError), \
             patch.object(usage, "claude_probe", return_value={"windows": ["probe"]}):
            self.assertEqual(["probe"], usage.claude()["windows"])


if __name__ == "__main__":
    unittest.main()
