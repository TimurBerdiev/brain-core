"""Tests for scripts/slack_bridge.py. Run: python3 -m unittest discover -s scripts -p 'test_*.py'."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import slack_bridge as sb
import task

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def make_issue(number=12, title="Ship Slack bridge", labels=("ready", "p2"), body="", state="open", assignees=("TimurBerdiev",)):
    return {
        "number": number,
        "title": title,
        "body": body,
        "state": state,
        "labels": [{"name": l} for l in labels],
        "assignees": [{"login": a} for a in assignees],
        "html_url": f"https://github.com/TimurBerdiev/brain-core/issues/{number}",
        "_repo": None,
    }


class ParseSlackTaskTests(unittest.TestCase):
    def test_parses_priority_prefixes_mentions_and_tags(self):
        parsed = sb.parse_slack_task("<@U0CNJ3HQUQY> P1: Fix Boss sync ws:boss\nDetails line 1\nDetails line 2")
        self.assertEqual(parsed["title"], "Fix Boss sync")
        self.assertEqual(parsed["priority"], 1)
        self.assertEqual(parsed["ws"], ["boss"])
        self.assertFalse(parsed["backlog"])
        self.assertEqual(parsed["description"], "Details line 1\nDetails line 2")

    def test_defaults_to_p2_and_supports_backlog_and_low(self):
        self.assertEqual(sb.parse_slack_task("Add dark mode")["priority"], 2)
        parsed = sb.parse_slack_task("[backlog] [p3] Explore iMessage integration repo:brain-core")
        self.assertTrue(parsed["backlog"])
        self.assertEqual(parsed["priority"], 3)
        self.assertEqual(parsed["repo"], "brain-core")
        self.assertEqual(parsed["title"], "Explore iMessage integration")

    def test_parses_compact_colon_and_standalone_tag_lines(self):
        compact = sb.parse_slack_task("P1:Fix login")
        self.assertEqual(compact["priority"], 1)
        self.assertEqual(compact["title"], "Fix login")

        standalone = sb.parse_slack_task("[backlog]\nExplore iMessage integration\nMore notes")
        self.assertTrue(standalone["backlog"])
        self.assertEqual(standalone["title"], "Explore iMessage integration")
        self.assertEqual(standalone["description"], "More notes")

        hyphenated = sb.parse_slack_task("low-latency cache")
        self.assertEqual(hyphenated["priority"], 2)
        self.assertEqual(hyphenated["title"], "low-latency cache")

        dash_prefix = sb.parse_slack_task("P1- Fix login")
        self.assertEqual(dash_prefix["priority"], 1)
        self.assertEqual(dash_prefix["title"], "Fix login")

        backlog_dash = sb.parse_slack_task("backlog- Explore integration")
        self.assertTrue(backlog_dash["backlog"])
        self.assertEqual(backlog_dash["title"], "Explore integration")

        blank_after_tag = sb.parse_slack_task("[backlog]\n\nExplore after blank line\nBody text")
        self.assertTrue(blank_after_tag["backlog"])
        self.assertEqual(blank_after_tag["title"], "Explore after blank line")
        self.assertEqual(blank_after_tag["description"], "Body text")

        suspended_hyphen = sb.parse_slack_task("Low- and high-priority tasks")
        self.assertEqual(suspended_hyphen["priority"], 2)
        self.assertEqual(suspended_hyphen["title"], "Low- and high-priority tasks")

    def test_escapes_reserved_protocol_lines_in_body(self):
        body = sb.build_task_body(
            "Waiting on: real user text\nCheck after: 2026-12-01\nNormal line",
            channel="C0CMRJL0LM7",
            thread_ts="1795891665.010819",
            permalink="https://example.slack.com/archives/C0CMRJL0LM7/p1795891665010819",
        )
        self.assertIn("<!-- slack-thread: channel=C0CMRJL0LM7 ts=1795891665.010819 -->", body)
        self.assertIn("> Waiting on: real user text", body)
        self.assertIn("> Check after: 2026-12-01", body)
        self.assertIn("## Goal", body)
        self.assertIn("## Done when", body)
        self.assertEqual(sb.extract_slack_thread(body), ("C0CMRJL0LM7", "1795891665.010819"))

    def test_empty_message_raises(self):
        with self.assertRaises(ValueError):
            sb.parse_slack_task("   ")


class CreateTaskTests(unittest.TestCase):
    def test_creates_issue_ensures_labels_and_is_idempotent_by_thread(self):
        calls = []
        created_issue = make_issue(
            number=15,
            title="Wire Slack cards",
            labels=("ready", "p1"),
            body=sb.build_task_body("Keep GitHub as source of truth", channel="C1", thread_ts="100.200"),
        )

        def fake_api(path, method="GET", data=None, paginate=False, repo_name=None):
            calls.append((method, path, data))
            if path.startswith("issues?state=all"):
                return [] if not any(m == "POST" and p == "issues" for m, p, _ in calls) else [created_issue]
            if path.startswith("labels?"):
                return [{"name": "ready"}]
            if path == "labels" and method == "POST":
                return data
            if path == "issues" and method == "POST":
                return dict(created_issue)
            raise AssertionError(f"Unexpected call: {method} {path}")

        with patch.object(task, "registry", return_value={}), \
                patch.object(task, "full", return_value="TimurBerdiev/brain-core"), \
                patch.object(task, "me", return_value="timurberdiev"):
            first = sb.create_task_from_slack(
                "P1: Wire Slack cards\nKeep GitHub as source of truth",
                channel="C1",
                thread_ts="100.200",
                api=fake_api,
            )
            second = sb.create_task_from_slack(
                "P1: Wire Slack cards",
                channel="C1",
                thread_ts="100.200",
                api=fake_api,
            )

        self.assertTrue(first["created"])
        self.assertEqual(first["ref"], "#15")
        self.assertEqual(first["priority"], 1)
        self.assertTrue(any(m == "POST" and p == "labels" and d["name"] == "p1" for m, p, d in calls))
        self.assertFalse(second["created"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["ref"], "#15")

    def test_create_deduplicates_slack_thread_across_task_repos(self):
        existing_in_app = make_issue(
            number=7,
            title="Already in app",
            labels=("ready", "p2"),
            body=sb.build_task_body("Details", channel="C1", thread_ts="200.300"),
        )
        existing_in_app["html_url"] = "https://github.com/TimurBerdiev/app/issues/7"
        posts = []

        def fake_api(path, method="GET", data=None, paginate=False, repo_name=None):
            if path.startswith("issues?state=all"):
                return [dict(existing_in_app)] if repo_name == "app" else []
            posts.append((method, path, repo_name))
            raise AssertionError(f"Should not create duplicate: {method} {path} {repo_name}")

        with patch.object(task, "registry", return_value={"app": "TimurBerdiev/app"}), \
                patch.object(task, "task_repos", return_value=[None, "app"]), \
                patch.object(task, "full", side_effect=lambda r: "TimurBerdiev/app" if r == "app" else "TimurBerdiev/brain-core"), \
                patch.object(task, "me", return_value="timurberdiev"):
            res = sb.create_task_from_slack("Retry in home repo", channel="C1", thread_ts="200.300", api=fake_api)

        self.assertFalse(res["created"])
        self.assertTrue(res["duplicate"])
        self.assertEqual(res["ref"], "app#7")
        self.assertEqual(res["repo"], "TimurBerdiev/app")
        self.assertEqual(posts, [])

    def test_find_issue_by_thread_ignores_untrusted_issues_in_shared_repo(self):
        spoofed = make_issue(
            number=99,
            title="Spoofed issue",
            labels=("ready", "p2"),
            body=sb.build_task_body("Spoof", channel="C1", thread_ts="999.111"),
            assignees=(),
        )

        def fake_api(path, method="GET", data=None, paginate=False, repo_name=None):
            if path.startswith("issues?state=all"):
                return [dict(spoofed)] if repo_name == "shared" else []
            raise AssertionError(path)

        with patch.object(task, "task_repos", return_value=[None, "shared"]), \
                patch.object(task, "pickup", side_effect=lambda r: "assigned" if r == "shared" else "all"), \
                patch.object(task, "me", return_value="timurberdiev"):
            found = sb.find_issue_by_thread("C1", "999.111", api=fake_api)
        self.assertIsNone(found)


class DecisionCardTests(unittest.TestCase):
    def test_parse_card_matches_shared_fixtures(self):
        cases = json.loads((FIXTURES / "cards.json").read_text())["cases"]
        for c in cases:
            with self.subTest(c["name"]):
                parsed = sb.parse_card(f"{task.CARD}\n" + "\n".join(c["card"]))
                self.assertEqual(parsed["question"], c["question"])
                self.assertEqual(parsed["options"], c["options"])
                self.assertEqual(parsed["recommend"], c["recommend"])

    def test_render_decision_card_display_and_interactive_modes(self):
        issue = make_issue(number=11, title="Slack decision card", labels=("input-needed", "p1"))
        card = sb.parse_card(
            f"{task.CARD}\n"
            "### Ship #brain decision cards with thread replies?\n"
            "Recommend: Yes, works natively with Chief of Staff today\n\n"
            "- Keeps GitHub Issues as the single source of truth\n"
            "- Supports custom options and Ask follow-ups\n\n"
            "[Log](https://github.com/TimurBerdiev/brain-core/issues/11)"
        )
        display = sb.render_decision_card(issue, card, mode="display")
        block_types = [b["type"] for b in display["blocks"]]
        self.assertNotIn("actions", block_types)
        self.assertIn("header", block_types)
        joined = json.dumps(display["blocks"])
        self.assertIn("Ship #brain decision cards with thread replies?", joined)
        self.assertIn("Recommendation", joined)
        self.assertIn("Evidence", joined)
        self.assertIn("`Yes`", joined)
        self.assertIn("`No`", joined)
        self.assertIn("`Ask: <question>`", joined)

        interactive = sb.render_decision_card(issue, card, mode="interactive")
        actions = [b for b in interactive["blocks"] if b["type"] == "actions"]
        self.assertEqual(len(actions), 1)
        labels = [el["text"]["text"] for el in actions[0]["elements"]]
        self.assertEqual(labels, ["Yes", "No", "Ask"])
        self.assertEqual(actions[0]["elements"][0]["style"], "primary")
        self.assertEqual(actions[0]["elements"][1]["style"], "danger")

    def test_current_card_respects_answer_and_status(self):
        issue = make_issue(number=11, labels=("input-needed", "p2"), body="Waiting on: Fallback question?")
        card_comment = {"body": f"{task.CARD}\n### Real question?\nRecommend: Yes"}
        self.assertEqual(sb.current_card(issue, [card_comment])["question"], "Real question?")
        answered = [card_comment, {"body": f"{sb.ANSWER}\n> Real question?\n\n**Yes**"}]
        self.assertEqual(sb.current_card(issue, answered)["question"], "Fallback question?")
        ready_issue = make_issue(number=11, labels=("ready", "p2"))
        self.assertIsNone(sb.current_card(ready_issue, [card_comment]))


class ReplyWritebackTests(unittest.TestCase):
    def test_parse_slack_reply_variants(self):
        self.assertEqual(sb.parse_slack_reply("Yes — ship it"), {"kind": "answer", "choice": "Yes", "note": "ship it"})
        self.assertEqual(sb.parse_slack_reply("<@U1> No, keep current flow"), {"kind": "answer", "choice": "No", "note": "keep current flow"})
        self.assertEqual(sb.parse_slack_reply("Ask: What happens on mobile?"), {"kind": "question", "choice": "", "note": "What happens on mobile?"})
        self.assertEqual(sb.parse_slack_reply("? Does this need a token?"), {"kind": "question", "choice": "", "note": "Does this need a token?"})
        self.assertEqual(
            sb.parse_slack_reply("Pop: cleanest on phone", options=["Pop", "Glide"]),
            {"kind": "answer", "choice": "Pop", "note": "cleanest on phone"},
        )
        self.assertEqual(
            sb.parse_slack_reply("Ask Legal — check GDPR first", options=["Ask Legal", "Ship Now"]),
            {"kind": "answer", "choice": "Ask Legal", "note": "check GDPR first"},
        )
        self.assertEqual(
            sb.parse_slack_reply("Go with option 2 after lunch"),
            {"kind": "answer", "choice": "", "note": "Go with option 2 after lunch"},
        )

    def test_write_reply_posts_answer_moves_to_ready_and_deduplicates(self):
        issue = make_issue(
            number=11,
            labels=("input-needed", "p1"),
            body="Waiting on: Ship Slack bridge?\n\n" + sb.slack_thread_marker("C1", "10.20") + "\n\n## Goal\n",
        )
        comments = [{"body": f"{task.CARD}\n### Ship Slack bridge?\nRecommend: Yes"}]
        posted = []
        status_calls = []

        paginate_calls = []

        def fake_api(path, method="GET", data=None, paginate=False, repo_name=None):
            if path.startswith("issues?state=all"):
                return [issue]
            if path == "issues/11/comments?per_page=100":
                paginate_calls.append(paginate)
                return list(comments)
            raise AssertionError(path)

        def fake_iapi(k, sub="", method="GET", data=None):
            if sub == "/comments" and method == "POST":
                posted.append(data["body"])
                comments.append({"body": data["body"]})
                return {"id": 1}
            if sub == "" and method == "GET":
                return issue
            raise AssertionError((k, sub, method))

        with patch.object(task, "task_repos", return_value=[None]), \
                patch.object(task, "me", return_value="timurberdiev"), \
                patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            res = sb.write_reply_to_github(
                "Yes — looks great",
                channel="C1",
                thread_ts="10.20",
                reply_ts="10.99",
                user="Timur",
                api=fake_api,
                iapi=fake_iapi,
                set_status=lambda iss, st: status_calls.append((iss["number"], st)),
            )
            dup = sb.write_reply_to_github(
                "Yes — looks great",
                channel="C1",
                thread_ts="10.20",
                reply_ts="10.99",
                user="Timur",
                api=fake_api,
                iapi=fake_iapi,
                set_status=lambda iss, st: status_calls.append((iss["number"], st)),
            )

        self.assertTrue(res["recorded"])
        self.assertEqual(res["choice"], "Yes")
        self.assertEqual(res["next_status"], "ready")
        self.assertEqual(len(posted), 1)
        self.assertTrue(posted[0].startswith("<!-- answer -->\n> Ship Slack bridge?"))
        self.assertIn("**Yes**", posted[0])
        self.assertIn("looks great", posted[0])
        self.assertIn("<!-- slack-reply: ts=10.99 -->", posted[0])
        self.assertEqual(status_calls, [(11, "ready")])
        self.assertEqual(paginate_calls, [True, True])
        self.assertFalse(dup["recorded"])
        self.assertTrue(dup["duplicate"])

    def test_write_reply_rejects_closed_and_non_input_needed_issues(self):
        for closed_or_other in (
            make_issue(11, labels=("p1",), state="closed"),
            make_issue(11, labels=("on-hold", "p1"), body="Waiting on: CI"),
            make_issue(11, labels=("ready", "p1")),
        ):
            with self.subTest(state=closed_or_other["state"], labels=closed_or_other["labels"]):
                posted = []
                status_calls = []

                def fake_api(path, method="GET", data=None, paginate=False, repo_name=None):
                    if path == "issues/11/comments?per_page=100":
                        return []
                    raise AssertionError(path)

                def fake_iapi(k, sub="", method="GET", data=None):
                    if sub == "" and method == "GET":
                        return closed_or_other
                    posted.append((sub, method, data))
                    return {}

                with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
                    with self.assertRaisesRegex(SystemExit, "not waiting for a decision"):
                        sb.write_reply_to_github(
                            "Yes",
                            task_ref="11",
                            api=fake_api,
                            iapi=fake_iapi,
                            set_status=lambda iss, st: status_calls.append(st),
                        )
                self.assertEqual(posted, [])
                self.assertEqual(status_calls, [])


class TrackerMarkdownTests(unittest.TestCase):
    def test_renders_waiting_in_flight_ready_and_on_hold(self):
        xs = [
            make_issue(1, "Need answer", ("input-needed", "p1"), body="Waiting on: Pick A or B?"),
            make_issue(2, "Active task", ("ready", "p1")),
            make_issue(3, "Queued task", ("ready", "p2")),
            make_issue(4, "Waiting CI", ("on-hold", "p3"), body="Waiting on: CI green"),
        ]
        claims = {2: ("sha", "claim", "devin-worker", 0.2)}
        md = sb.render_tracker_markdown(xs, claims, owner="Timur")
        self.assertIn("## Waiting on Timur", md)
        self.assertIn("Pick A or B?", md)
        self.assertIn("## In flight", md)
        self.assertIn("claimed by `devin-worker`", md)
        self.assertIn("## Ready queue", md)
        self.assertIn("Queued task", md)
        self.assertIn("## On hold", md)
        self.assertIn("CI green", md)


if __name__ == "__main__":
    unittest.main()
