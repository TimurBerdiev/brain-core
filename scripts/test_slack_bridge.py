"""Tests for scripts/slack_bridge.py. Run: python3 -m unittest discover -s scripts -p 'test_*.py'."""
import json
import unittest
from pathlib import Path
from unittest.mock import call, patch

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
        self.assertNotIn("Suggested priority", first["live_card"]["message"]["text"])
        self.assertNotIn("actions", [b["type"] for b in first["live_card"]["message"]["blocks"]])
        self.assertTrue(any(m == "POST" and p == "labels" and d["name"] == "p1" for m, p, d in calls))
        self.assertFalse(second["created"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["ref"], "#15")

    def test_plain_text_suggests_priority_and_creates_confirmation_card(self):
        cases = [
            ("Book the dentist appointment before Friday", 2, "No explicit urgency or deferral cue"),
            ("Review the plan later\nNeed a decision ASAP", 1, "Urgency cue: “ASAP”"),
            ("Maybe explore a new layout", 3, "Low-urgency cue: “Maybe”"),
        ]
        for message, priority, reason in cases:
            with self.subTest(message=message):
                def fake_api(path, method="GET", data=None, **kwargs):
                    if path.startswith("labels?"):
                        return [{"name": name} for name in ("ready", "p1", "p2", "p3", sb.SLACK_PRIORITY_PENDING)]
                    self.assertEqual((method, path), ("POST", "issues"))
                    self.assertEqual(data["labels"], ["ready", f"p{priority}", sb.SLACK_PRIORITY_PENDING])
                    return make_issue(number=16, title=data["title"], labels=data["labels"], body=data["body"])

                with patch.object(task, "registry", return_value={}), \
                        patch.object(task, "full", return_value="TimurBerdiev/brain-core"), \
                        patch.object(task, "me", return_value="timurberdiev"):
                    out = sb.create_task_from_slack(message, api=fake_api)
                self.assertEqual(out["priority"], priority)
                card = out["live_card"]["message"]
                summary = f"Suggested priority: P{priority} ({reason})"
                self.assertIn(summary, card["text"])
                self.assertIn(f"{summary}\nReply P1/P2/P3 to accept or change it.", [
                    b["text"]["text"] for b in card["blocks"] if b["type"] == "section"
                ])
                buttons = next(b["elements"] for b in card["blocks"] if b["type"] == "actions")
                self.assertEqual([json.loads(b["value"]) for b in buttons], [
                    {"ref": "#16", "priority": choice} for choice in (1, 2, 3)
                ])
                self.assertEqual(buttons[priority - 1]["text"]["text"], f"Accept P{priority}")

    def test_explicit_priority_overrides_urgency_cues_without_confirmation(self):
        with patch.object(task, "registry", return_value={}), \
                patch.object(task, "full", return_value="TimurBerdiev/brain-core"), \
                patch.object(task, "me", return_value="timurberdiev"):
            for message, override in (("P2: Fix login today", None), ("Fix login today [P2]", None), ("Fix login today", 2)):
                with self.subTest(message=message, override=override):
                    out = sb.create_task_from_slack(message, priority=override, dry_run=True)
                    self.assertEqual(out["payload"]["labels"], ["ready", "p2"])
                    self.assertNotIn("Suggested priority", out["live_card"]["message"]["text"])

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

    def test_duplicate_create_respects_render_mode_for_active_decision(self):
        issue = make_issue(
            labels=("input-needed", "p2"),
            body=sb.build_task_body(channel="C1", thread_ts="100.200", card_ts="100.300"),
        )

        def fake_api(path, method="GET", **kwargs):
            self.assertEqual(method, "GET")
            if path.startswith("issues?state=all"):
                return [issue]
            self.assertTrue(path.startswith("issues/12/comments?"))
            return [{"body": f"{task.CARD}\n### Ship it?"}]

        with patch.object(task, "registry", return_value={}), \
                patch.object(task, "full", return_value="TimurBerdiev/brain-core"), \
                patch.object(task, "me", return_value="timurberdiev"):
            for mode in ("interactive", "display"):
                with self.subTest(mode=mode):
                    out = sb.create_task_from_slack(
                        "P2: Ship Slack bridge", channel="C1", thread_ts="100.200", mode=mode, api=fake_api,
                    )
                    self.assertTrue(out["duplicate"])
                    self.assertEqual(out["live_card"]["ts"], "100.300")
                    blocks = out["live_card"]["message"]["blocks"]
                    if mode == "interactive":
                        buttons = next(block["elements"] for block in blocks if block["type"] == "actions")
                        self.assertEqual([button["text"]["text"] for button in buttons], ["Yes", "No", "Ask"])
                    else:
                        self.assertNotIn("actions", [block["type"] for block in blocks])
                        self.assertIn("Respond in thread", json.dumps(blocks))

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


class SetPriorityTests(unittest.TestCase):
    def test_changes_priority_by_ref_without_overwriting_concurrent_status_change(self):
        body = sb.build_task_body(channel="C1", thread_ts="100.200", card_ts="100.300")
        issue = make_issue(labels=("ready", "p1", "ws:boss", "agent:dev"), body=body)
        overlapping = make_issue(labels=("input-needed", "p1", "p2", "p3", "ws:boss", "agent:dev"), body=body)
        updated = make_issue(labels=("input-needed", "p3", "ws:boss", "agent:dev"), body=body)

        def fake_api(path, method="GET", data=None, **kwargs):
            if path.startswith("issues/12/comments?"):
                return [{"body": f"{task.CARD}\n### Ship it?"}]
            if path.startswith("labels?"):
                return []
            self.assertEqual((method, path), ("POST", "labels"))
            self.assertEqual(data["name"], "p3")
            return data

        with patch.object(task, "me", return_value="timurberdiev"), \
                patch.object(task, "iapi", side_effect=[issue, None, overlapping, None, None, updated]) as iapi:
            out = sb.set_task_priority(3, task_ref="#12", iapi=iapi, api=fake_api,
                                       claims=lambda: {12: ("sha", "claim", "agent-1", 0)})
        self.assertEqual(iapi.call_args_list, [
            call(12),
            call(12, "/labels", "POST", {"labels": ["p3"]}),
            call(12),
            call(12, "/labels/p1", "DELETE"),
            call(12, "/labels/p2", "DELETE"),
            call(12),
        ])
        self.assertTrue(out["changed"])
        self.assertEqual(out["priority"], 3)
        self.assertEqual((out["live_card"]["action"], out["live_card"]["ts"]), ("update", "100.300"))
        self.assertIn("Decision needed · #12 (P3)", out["live_card"]["message"]["text"])
        self.assertIn("Ship it?", json.dumps(out["live_card"]["message"]))
        self.assertEqual(out["thread_reply"]["thread_ts"], "100.200")
        self.assertIn("Changed priority from P1 to P3.", json.dumps(out["thread_reply"]["message"]))

    def test_keeps_suggestion_through_updates_until_accepted_by_thread(self):
        body = "<!-- slack-priority: p2 No explicit urgency or deferral cue -->\n\n" + sb.build_task_body(
            channel="C1", thread_ts="100.200", card_ts="100.300",
        )
        issue = make_issue(labels=("input-needed", "p2", sb.SLACK_PRIORITY_PENDING), body=body)
        claimed = make_issue(labels=("ready", "p2", sb.SLACK_PRIORITY_PENDING), body=body)
        confirmed = make_issue(labels=("input-needed", "p2"), body=body)
        card = f"{task.CARD}\n### Ship it?"

        def fake_api(path, method="GET", **kwargs):
            self.assertEqual(method, "GET")
            if path.startswith("issues?"):
                return [issue]
            self.assertTrue(path.startswith("issues/12/comments?"))
            return [{"body": card}]

        with patch.object(task, "me", return_value="timurberdiev"), \
                patch.object(task, "registry", return_value={}), \
                patch.object(task, "iapi", side_effect=[None, confirmed]) as iapi:
            refreshed = sb.render_hybrid_update(claimed, "claimed", mode="interactive")
            display = sb.render_hybrid_update(claimed, "claimed", mode="display")["live_card"]["message"]
            out = sb.set_task_priority(2, channel="C1", thread_ts="100.200", api=fake_api, iapi=iapi, claims=dict)
        self.assertIn("Suggested priority: P2 (No explicit urgency or deferral cue)", refreshed["live_card"]["message"]["text"])
        self.assertIn("Accept P2", json.dumps(refreshed["live_card"]["message"]))
        self.assertIn("Reply P1/P2/P3 to accept or change it.", display["text"])
        self.assertNotIn("actions", [block["type"] for block in display["blocks"]])
        self.assertEqual(iapi.call_args_list, [call(12, f"/labels/{sb.SLACK_PRIORITY_PENDING}", "DELETE"), call(12)])
        self.assertFalse(out["changed"])
        self.assertIsNone(out["thread_reply"])
        self.assertEqual(out["live_card"]["action"], "update")
        self.assertIn("Ship it?", json.dumps(out["live_card"]["message"]))
        self.assertNotIn("Suggested priority", out["live_card"]["message"]["text"])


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
        self.assertTrue(posted[0].startswith("<!-- answer -->\n<!-- choice -->\n> Ship Slack bridge?"))
        self.assertIn("**Yes**", posted[0])
        self.assertIn("looks great", posted[0])
        self.assertIn("<!-- slack-reply: ts=10.99 -->", posted[0])
        self.assertNotIn("<!-- choice -->", sb._latest_comment_note([{"body": posted[0]}]))
        self.assertEqual(status_calls, [(11, "ready")])
        self.assertEqual(paginate_calls, [True, True])
        self.assertFalse(dup["recorded"])
        self.assertTrue(dup["duplicate"])

    def test_bold_note_does_not_write_choice_marker(self):
        parsed = sb.parse_slack_reply("**Yes**", options=["Yes", "No"])
        self.assertEqual(parsed, {"kind": "answer", "choice": "", "note": "**Yes**"})
        body = sb.format_reply_comment(question="Ship?", **parsed)
        self.assertTrue(body.startswith("<!-- answer -->\n> Ship?\n\n**Yes**"))
        self.assertNotIn("<!-- choice -->", body)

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


class HybridHistoryModelTests(unittest.TestCase):
    def test_upsert_and_extract_slack_card_marker(self):
        body = sb.build_task_body("Ship feature", channel="C123", thread_ts="100.1")
        self.assertIsNone(sb.extract_slack_card(body))

        linked = sb.upsert_slack_card_marker(body, "C123", "100.2")
        self.assertEqual(sb.extract_slack_thread(linked), ("C123", "100.1"))
        self.assertEqual(sb.extract_slack_card(linked), ("C123", "100.2"))

        replaced = sb.upsert_slack_card_marker(linked, "C123", "100.9")
        self.assertEqual(sb.extract_slack_card(replaced), ("C123", "100.9"))
        self.assertEqual(replaced.count("slack-card:"), 1)

    def test_link_slack_card_patches_once(self):
        issue = make_issue(
            15,
            "Hybrid live card",
            ("ready", "p1"),
            body="<!-- slack-thread: channel=C123 ts=100.1 -->\n\n## Goal\n\nTest",
        )
        patches = []

        def fake_iapi(k, sub="", method="GET", data=None):
            if sub == "" and method == "GET":
                return issue
            if sub == "" and method == "PATCH":
                patches.append(data["body"])
                issue["body"] = data["body"]
                return issue
            raise AssertionError((k, sub, method))

        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            first = sb.link_slack_card("15", "C123", "100.5", iapi=fake_iapi)
            second = sb.link_slack_card("15", "C123", "100.5", iapi=fake_iapi)

        self.assertTrue(first["updated"])
        self.assertFalse(second["updated"])
        self.assertEqual(len(patches), 1)
        self.assertEqual(sb.extract_slack_card(issue["body"]), ("C123", "100.5"))

    def test_routine_log_updates_live_card_only_without_thread_reply(self):
        body = sb.build_task_body("Check logs", channel="C123", thread_ts="200.1", card_ts="200.1")
        issue = make_issue(16, "Routine update test", ("ready", "p2"), body=body)
        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            upd = sb.render_hybrid_update(issue, "log", agent="devin-1", note="Ran unit tests (55 passed)")

        self.assertFalse(upd["is_milestone"])
        self.assertIsNone(upd["thread_reply"])
        self.assertEqual(upd["live_card"]["action"], "update")
        self.assertEqual(upd["live_card"]["channel"], "C123")
        self.assertEqual(upd["live_card"]["ts"], "200.1")
        rendered = json.dumps(upd["live_card"]["message"]["blocks"], ensure_ascii=False)
        self.assertIn("In progress · #16 (P2)", rendered)
        self.assertIn("Ran unit tests (55 passed)", rendered)

    def test_milestones_update_live_card_and_append_thread_reply(self):
        body = sb.build_task_body("Ship hybrid", channel="C123", thread_ts="300.1", card_ts="300.1")
        issue = make_issue(17, "Milestone test", ("input-needed", "p1"), body=body)
        card_comment = {
            "body": "<!-- card -->\n### Keep one live card?\nRecommend: Yes\n- Reduces channel noise\n"
        }
        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            claimed = sb.render_hybrid_update(
                make_issue(17, "Milestone test", ("ready", "p1"), body=body),
                "claimed",
                agent="devin-1",
                note="Claimed and starting work",
            )
            blocked = sb.render_hybrid_update(issue, "blocked", comments=[card_comment])
            completed = sb.render_hybrid_update(
                make_issue(17, "Milestone test", ("ready", "p1"), body=body, state="closed"),
                "completed",
                note="Merged PR #13",
            )

        self.assertTrue(claimed["is_milestone"])
        self.assertIsNotNone(claimed["thread_reply"])
        self.assertEqual(claimed["thread_reply"]["thread_ts"], "300.1")
        self.assertIn("In progress · #17", claimed["live_card"]["message"]["text"])

        self.assertTrue(blocked["is_milestone"])
        self.assertIsNotNone(blocked["thread_reply"])
        # Blocked + input-needed renders native decision card in thread AND updates live card with decision summary
        self.assertIn("Decision needed (#17, P1)", blocked["thread_reply"]["message"]["text"])
        self.assertIn("Keep one live card?", json.dumps(blocked["live_card"]["message"]["blocks"]))
        self.assertIn("Reduces channel noise", json.dumps(blocked["thread_reply"]["message"]["blocks"]))

        self.assertTrue(completed["is_milestone"])
        self.assertIsNotNone(completed["thread_reply"])
        self.assertEqual(completed["status"], "done")
        self.assertIn("Completed · #17", completed["live_card"]["message"]["text"])
        self.assertIn("Merged PR #13", json.dumps(completed["thread_reply"]["message"]["blocks"]))

    def test_reply_returns_live_card_and_decision_answered_milestone(self):
        body = sb.build_task_body("Test reply", channel="C123", thread_ts="400.1", card_ts="400.1")
        issue = make_issue(18, "Decision reply hybrid", ("input-needed", "p1"), body=body)
        comments = [{"body": "<!-- card -->\n### Deploy now?\nRecommend: Yes\n- CI green"}]

        def fake_api(path, method="GET", data=None, paginate=False, repo_name=None):
            if path == "issues/18/comments?per_page=100":
                return comments
            raise AssertionError(path)

        def fake_iapi(k, sub="", method="GET", data=None):
            if sub == "" and method == "GET":
                return issue
            if sub == "/comments" and method == "POST":
                return {"id": 99}
            raise AssertionError((k, sub, method))

        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            res = sb.write_reply_to_github(
                "Yes — deploy now",
                task_ref="18",
                reply_ts="400.9",
                user="Timur",
                api=fake_api,
                iapi=fake_iapi,
                set_status=lambda iss, st: None,
            )

        self.assertTrue(res["recorded"])
        self.assertEqual(res["live_card"]["action"], "update")
        self.assertEqual(res["live_card"]["ts"], "400.1")
        self.assertIn("Ready · #18", res["live_card"]["message"]["text"])
        self.assertEqual(res["thread_reply"]["action"], "post")
        self.assertEqual(res["thread_reply"]["thread_ts"], "400.1")
        self.assertIn("Decision answered · #18", res["thread_reply"]["message"]["text"])

    def test_find_issue_by_thread_matches_card_only_linked_issues(self):
        card_only_issue = make_issue(
            19,
            "Linked from GitHub",
            ("input-needed", "p1"),
            body=sb.upsert_slack_card_marker("## Goal\n\nCreated outside Slack", "C123", "500.1"),
        )

        def fake_api(path, method="GET", data=None, paginate=False, repo_name=None):
            if path == "issues?state=all&per_page=100":
                return [card_only_issue]
            raise AssertionError(path)

        with patch.object(task, "task_repos", return_value=[None]), patch.object(task, "mine", return_value=True):
            found = sb.find_issue_by_thread("C123", "500.1", api=fake_api)

        self.assertIsNotNone(found)
        self.assertEqual(found["number"], 19)

    def test_duplicate_create_preserves_custom_decision_options_on_live_card(self):
        existing = make_issue(
            20,
            "Waiting decision",
            ("input-needed", "p1"),
            body=sb.build_task_body("Pick option", channel="C123", thread_ts="600.1", card_ts="600.1"),
        )
        decision_comments = [
            {"body": "<!-- card -->\n### Pick rollout path?\nOptions: Canary | Full\nRecommend: Canary\n- Safer"}
        ]

        def fake_api(path, method="GET", data=None, paginate=False, repo_name=None):
            if path == "issues?state=all&per_page=100":
                return [existing]
            if path == "issues/20/comments?per_page=100":
                return decision_comments
            raise AssertionError((path, method))

        with (
            patch.object(task, "registry", return_value={}),
            patch.object(task, "task_repos", return_value=[None]),
            patch.object(task, "me", return_value="timurberdiev"),
            patch.object(task, "mine", return_value=True),
            patch.object(task, "full", return_value="TimurBerdiev/brain-core"),
        ):
            res = sb.create_task_from_slack("Pick option", channel="C123", thread_ts="600.1", api=fake_api)

        self.assertTrue(res["duplicate"])
        rendered = json.dumps(res["live_card"]["message"]["blocks"], ensure_ascii=False)
        self.assertIn("Canary", rendered)
        self.assertIn("Full", rendered)
        self.assertNotIn("`Yes`", rendered)


class DecisionTodoListTests(unittest.TestCase):
    def test_collect_and_render_decision_cards_as_slack_todo_checklist(self):
        xs = [
            make_issue(
                21,
                "Ship Slack to-do sync",
                ("input-needed", "p1"),
                body="<!-- slack-thread: channel=C123 ts=700.1 -->\n\nWaiting on: Sync decisions?",
            ),
            make_issue(22, "Ready task", ("ready", "p1")),
            make_issue(
                23,
                "Pick deploy target",
                ("input-needed", "p2"),
                body="Waiting on: Pick target?",
            ),
        ]
        comments_by_key = {
            21: [
                {
                    "body": "<!-- card -->\n### Mirror Boss decision cards into Slack to-do list?\nRecommend: Yes\n- Keeps #brain canvas actionable\n"
                }
            ],
            23: [
                {
                    "body": "<!-- card -->\n### Deploy to staging or prod?\nOptions: Staging | Prod\nRecommend: Staging\n- Lower risk\n"
                }
            ],
        }
        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            todos = sb.collect_decision_todos(xs, comments_by_key=comments_by_key)
            todo_md = sb.render_decisions_todo_markdown(xs, owner="Timur", comments_by_key=comments_by_key)
            tracker_md = sb.render_tracker_markdown(xs, {}, owner="Timur", comments_by_key=comments_by_key)

        self.assertEqual([t["number"] for t in todos], [21, 23])
        self.assertEqual(todos[0]["choices"], ["Yes", "No", "Ask"])
        self.assertEqual(todos[1]["choices"], ["Staging", "Prod", "Ask"])
        self.assertEqual(todos[0]["slack_thread"], {"channel": "C123", "ts": "700.1"})

        self.assertIn("# Decisions to-do", todo_md)
        self.assertIn("## Waiting on Timur", todo_md)
        self.assertIn("- [ ] **[P1] [#21](https://github.com/TimurBerdiev/brain-core/issues/21) — Mirror Boss decision cards into Slack to-do list?**", todo_md)
        self.assertIn("Recommend: Yes", todo_md)
        self.assertIn("`Staging` / `Prod` / `Ask`", todo_md)

        # Tracker canvas also renders pending Boss decisions as native Slack to-do checkboxes
        self.assertIn("- [ ] **[P1] [#21](", tracker_md)
        self.assertIn("- [ ] **[P2] [#23](", tracker_md)
        self.assertIn("Ready task", tracker_md)

    def test_decision_todo_line_shows_assignees(self):
        xs = [
            make_issue(
                24,
                "Approve vendor contract",
                ("input-needed", "p1"),
                body="Waiting on: Sign vendor contract?",
                assignees=("alice",),
            ),
        ]
        comments_by_key = {
            24: [{"body": "<!-- card -->\n### Approve vendor contract?\nRecommend: Yes\n"}],
        }
        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            todo_md = sb.render_decisions_todo_markdown(xs, owner="Timur", comments_by_key=comments_by_key)
        self.assertIn("Owner: @alice", todo_md)

    def test_factual_question_without_card_omits_yes_no_choices(self):
        xs = [
            make_issue(
                25,
                "Configure Stripe billing",
                ("input-needed", "p1"),
                body="Waiting on: Which Stripe account, personal or company?",
            ),
        ]
        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            todos = sb.collect_decision_todos(xs, comments_by_key={25: []})
            todo_md = sb.render_decisions_todo_markdown(xs, owner="Timur", comments_by_key={25: []})
        self.assertEqual(todos[0]["choices"], [])
        self.assertIn("Which Stripe account, personal or company?", todo_md)
        self.assertNotIn("Choices:", todo_md)
        self.assertNotIn("`Yes`", todo_md)


class SlackRemindersSyncTests(unittest.TestCase):
    def test_sync_creates_once_writes_marker_and_skips_on_repeat(self):
        issue31 = make_issue(
            31,
            "Approve release",
            ("input-needed", "p1"),
            body="<!-- slack-thread: channel=C1 ts=111.222 -->\n## Goal\n\nShip v2",
            assignees=("timurberdiev",),
        )
        issue33 = make_issue(33, "Now ready", ("ready", "p1"), assignees=("timurberdiev",))
        issues_store = {31: dict(issue31), 33: dict(issue33)}
        comments_by_key = {
            31: [{"body": "<!-- card -->\n### Ship v2 today?\nRecommend: Yes\n"}],
        }
        slack_calls = []
        gh_patches = []

        def fake_iapi(k, path="", method="GET", body=None):
            if method == "GET":
                return dict(issues_store[k])
            if method == "PATCH":
                gh_patches.append((k, body["body"]))
                issues_store[k]["body"] = body["body"]
                return dict(issues_store[k])
            raise AssertionError((k, path, method))

        def fake_slack_api(method, *, payload=None, token=None):
            slack_calls.append((method, payload))
            if method == "auth.test":
                return {"ok": True, "user_id": "U111"}
            if method == "reminders.add":
                return {"ok": True, "reminder": {"id": "RmNEW31", "text": payload["text"]}}
            raise AssertionError(f"unexpected Slack call: {method}")

        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            res1 = sb.sync_decision_reminders(
                [issues_store[31], issues_store[33]],
                token="xoxp-test",
                due_in=3600,
                now=1800000000,
                comments_by_key=comments_by_key,
                iapi=fake_iapi,
                slack_api=fake_slack_api,
            )

        self.assertEqual(res1["mode"], "one-way")
        self.assertTrue(res1["manual_completion_required"])
        self.assertNotIn("completed", res1)
        self.assertEqual(res1["open_decisions"], 1)
        self.assertEqual([c["ref"] for c in res1["created"]], ["TimurBerdiev/brain-core#31"])
        self.assertEqual(res1["created"][0]["id"], "RmNEW31")
        self.assertEqual(res1["created"][0]["time"], 1800003600)
        self.assertIn("[Brain Core TimurBerdiev/brain-core#31] [P1] Ship v2 today?", res1["created"][0]["text"])
        self.assertIn("Recommend: Yes", res1["created"][0]["text"])
        self.assertIn("Choices: Yes/No/Ask", res1["created"][0]["text"])
        self.assertIn("https://github.com/TimurBerdiev/brain-core/issues/31", res1["created"][0]["text"])
        self.assertEqual(res1["skipped"], [])
        self.assertEqual([m for m, _ in slack_calls], ["auth.test", "reminders.add"])
        self.assertNotIn("user", slack_calls[1][1])
        self.assertEqual(len(gh_patches), 1)
        self.assertIn("<!-- slack-thread: channel=C1 ts=111.222 -->", issues_store[31]["body"])
        self.assertIn(f"<!-- slack-reminder: user=U111 id=RmNEW31 hash={res1['created'][0]['hash']} -->", issues_store[31]["body"])
        self.assertIn("## Goal\n\nShip v2", issues_store[31]["body"])

        # Second sync with updated issue body: auth.test only (no reminders.add), zero GitHub writes
        slack_calls.clear()
        gh_patches.clear()
        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            res2 = sb.sync_decision_reminders(
                [issues_store[31], issues_store[33]],
                token="xoxp-test",
                due_in=3600,
                now=1800000100,
                comments_by_key=comments_by_key,
                iapi=fake_iapi,
                slack_api=fake_slack_api,
            )

        self.assertEqual(res2["created"], [])
        self.assertEqual([s["id"] for s in res2["skipped"]], ["RmNEW31"])
        self.assertEqual([m for m, _ in slack_calls], ["auth.test"])
        self.assertEqual(gh_patches, [])

    def test_sync_rechecks_latest_issue_body_before_creating(self):
        stale_issue = make_issue(35, "Concurrent sync", ("input-needed", "p1"))
        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            todo = sb.collect_decision_todos([stale_issue], comments_by_key={35: []})[0]
            expected_hash = sb.decision_reminder_hash(todo)
        latest_issue = dict(stale_issue)
        latest_issue["body"] = sb.upsert_slack_reminder_marker(stale_issue["body"], "U111", "RmEXISTING", expected_hash)

        slack_calls = []

        def fake_iapi(k, path="", method="GET", body=None):
            if method == "GET":
                return dict(latest_issue)
            raise AssertionError("should not PATCH when latest body already has marker")

        def fake_slack_api(method, *, payload=None, token=None):
            slack_calls.append(method)
            if method == "auth.test":
                return {"ok": True, "user_id": "U111"}
            raise AssertionError("should not call reminders.add when latest body already has marker")

        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            res = sb.sync_decision_reminders(
                [stale_issue],
                token="xoxp-test",
                comments_by_key={35: []},
                iapi=fake_iapi,
                slack_api=fake_slack_api,
            )

        self.assertEqual(res["created"], [])
        self.assertEqual([s["id"] for s in res["skipped"]], ["RmEXISTING"])
        self.assertEqual(slack_calls, ["auth.test"])

    def test_sync_creates_new_reminder_when_followup_decision_changes_and_replaces_marker(self):
        old_body = "<!-- slack-reminder: user=U111 id=RmOLD50 hash=000000000000 -->\n\n## Goal\n\nMigrate billing"
        issue50 = make_issue(50, "Billing migration", ("input-needed", "p1"), body=old_body, assignees=("timurberdiev",))
        issues_store = {50: dict(issue50)}
        comments_by_key = {
            50: [{"body": "<!-- card -->\n### Enable Stripe live mode now?\nOptions: Now | Later\nRecommend: Later\n"}],
        }
        slack_calls = []

        def fake_iapi(k, path="", method="GET", body=None):
            if method == "GET":
                return dict(issues_store[k])
            if method == "PATCH":
                issues_store[k]["body"] = body["body"]
                return dict(issues_store[k])
            raise AssertionError((k, path, method))

        def fake_slack_api(method, *, payload=None, token=None):
            slack_calls.append(method)
            if method == "auth.test":
                return {"ok": True, "user_id": "U111"}
            if method == "reminders.add":
                return {"ok": True, "reminder": {"id": "RmFRESH50", "text": payload["text"]}}
            raise AssertionError(method)

        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            res = sb.sync_decision_reminders(
                [issues_store[50]],
                token="xoxp-test",
                comments_by_key=comments_by_key,
                iapi=fake_iapi,
                slack_api=fake_slack_api,
            )

        self.assertEqual(slack_calls, ["auth.test", "reminders.add"])
        self.assertEqual([c["id"] for c in res["created"]], ["RmFRESH50"])
        self.assertIn("Enable Stripe live mode now?", res["created"][0]["text"])
        self.assertIn("Choices: Now/Later/Ask", res["created"][0]["text"])
        self.assertEqual(issues_store[50]["body"].count("<!-- slack-reminder:"), 1)
        self.assertIn("user=U111 id=RmFRESH50", issues_store[50]["body"])
        self.assertNotIn("RmOLD50", issues_store[50]["body"])

    def test_sync_dry_run_makes_no_mutating_calls(self):
        xs = [make_issue(40, "Check dry run", ("input-needed", "p1"))]

        def fail_iapi(*args, **kwargs):
            raise AssertionError("dry_run must not call GitHub iapi")

        def fail_slack(*args, **kwargs):
            raise AssertionError("dry_run must not call Slack API")

        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            res = sb.sync_decision_reminders(
                xs,
                dry_run=True,
                comments_by_key={40: []},
                iapi=fail_iapi,
                slack_api=fail_slack,
            )

        self.assertTrue(res["dry_run"])
        self.assertEqual(res["mode"], "one-way")
        self.assertTrue(res["manual_completion_required"])
        self.assertEqual(len(res["created"]), 1)
        self.assertIsNone(res["created"][0]["id"])
        self.assertNotIn("Choices:", res["created"][0]["text"])
        self.assertEqual(res["skipped"], [])

    def test_resolve_slack_user_token_validation(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(SystemExit, "SLACK_USER_TOKEN"):
                sb.resolve_slack_user_token()
        with self.assertRaisesRegex(SystemExit, "not a bot token"):
            sb.resolve_slack_user_token("xoxb-123")
        self.assertEqual(sb.resolve_slack_user_token("  xoxp-valid  "), "xoxp-valid")

    def test_sync_handles_secondary_repo_issue_keys(self):
        sec = make_issue(60, "Cross-repo decision", ("input-needed", "p1"))
        sec["_repo"] = "OtherOrg/other-repo"
        sec["html_url"] = "https://github.com/OtherOrg/other-repo/issues/60"
        sec_key = task.key(sec)
        issues_store = {sec_key: dict(sec)}
        patched_keys = []

        def fake_iapi(k, path="", method="GET", body=None):
            if method == "GET":
                return dict(issues_store[k])
            if method == "PATCH":
                patched_keys.append(k)
                issues_store[k]["body"] = body["body"]
                return dict(issues_store[k])
            raise AssertionError((k, path, method))

        def fake_slack_api(method, *, payload=None, token=None):
            if method == "auth.test":
                return {"ok": True, "user_id": "U111"}
            if method == "reminders.add":
                return {"ok": True, "reminder": {"id": "Rm60", "text": payload["text"]}}
            raise AssertionError(method)

        with patch.object(task, "full", side_effect=lambda r=None: r or "TimurBerdiev/brain-core"):
            res = sb.sync_decision_reminders(
                [sec],
                token="xoxp-test",
                comments_by_key={sec_key: []},
                iapi=fake_iapi,
                slack_api=fake_slack_api,
            )

        self.assertEqual([c["ref"] for c in res["created"]], ["OtherOrg/other-repo#60"])
        self.assertEqual(patched_keys, [sec_key])

    def test_sync_skips_when_only_priority_or_assignee_changes(self):
        issue = make_issue(65, "Reprioritized decision", ("input-needed", "p2"), assignees=("alice",))
        issues_store = {65: dict(issue)}
        comments_by_key = {65: [{"body": "<!-- card -->\n### Ship v3?\nRecommend: Yes\n"}]}
        slack_calls = []

        def fake_iapi(k, path="", method="GET", body=None):
            if method == "GET":
                return dict(issues_store[k])
            if method == "PATCH":
                issues_store[k]["body"] = body["body"]
                return dict(issues_store[k])
            raise AssertionError((k, path, method))

        def fake_slack_api(method, *, payload=None, token=None):
            slack_calls.append(method)
            if method == "auth.test":
                return {"ok": True, "user_id": "U111"}
            if method == "reminders.add":
                return {"ok": True, "reminder": {"id": "Rm65", "text": payload["text"]}}
            raise AssertionError(method)

        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            res1 = sb.sync_decision_reminders(
                [issues_store[65]],
                token="xoxp-test",
                comments_by_key=comments_by_key,
                iapi=fake_iapi,
                slack_api=fake_slack_api,
            )
            self.assertEqual(len(res1["created"]), 1)

            # Relabel P2 -> P1 and change assignees: same decision, must not create duplicate
            issues_store[65]["labels"] = [{"name": "input-needed"}, {"name": "p1"}]
            issues_store[65]["assignees"] = [{"login": "timurberdiev"}]
            slack_calls.clear()
            res2 = sb.sync_decision_reminders(
                [issues_store[65]],
                token="xoxp-test",
                comments_by_key=comments_by_key,
                iapi=fake_iapi,
                slack_api=fake_slack_api,
            )

        self.assertEqual(res2["created"], [])
        self.assertEqual([s["id"] for s in res2["skipped"]], ["Rm65"])
        self.assertEqual(slack_calls, ["auth.test"])

    def test_sync_isolates_markers_per_slack_account_on_shared_decisions(self):
        issue = make_issue(70, "Shared decision", ("input-needed", "p1"))
        issues_store = {70: dict(issue)}
        comments_by_key = {70: [{"body": "<!-- card -->\n### Approve shared plan?\n"}]}

        def fake_iapi(k, path="", method="GET", body=None):
            if method == "GET":
                return dict(issues_store[k])
            if method == "PATCH":
                issues_store[k]["body"] = body["body"]
                return dict(issues_store[k])
            raise AssertionError((k, path, method))

        def slack_for(uid, rid):
            def _call(method, *, payload=None, token=None):
                if method == "auth.test":
                    return {"ok": True, "user_id": uid}
                if method == "reminders.add":
                    return {"ok": True, "reminder": {"id": rid, "text": payload["text"]}}
                raise AssertionError(method)
            return _call

        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            r_alice = sb.sync_decision_reminders(
                [issues_store[70]], token="xoxp-alice", comments_by_key=comments_by_key,
                iapi=fake_iapi, slack_api=slack_for("UALICE", "RmALICE"),
            )
            r_bob = sb.sync_decision_reminders(
                [issues_store[70]], token="xoxp-bob", comments_by_key=comments_by_key,
                iapi=fake_iapi, slack_api=slack_for("UBOB", "RmBOB"),
            )
            # Re-sync for Alice skips without disturbing Bob
            r_alice_again = sb.sync_decision_reminders(
                [issues_store[70]], token="xoxp-alice", comments_by_key=comments_by_key,
                iapi=fake_iapi, slack_api=slack_for("UALICE", "RmUNUSED"),
            )

        self.assertEqual([c["id"] for c in r_alice["created"]], ["RmALICE"])
        self.assertEqual([c["id"] for c in r_bob["created"]], ["RmBOB"])
        self.assertEqual(r_alice_again["created"], [])
        self.assertEqual([s["id"] for s in r_alice_again["skipped"]], ["RmALICE"])
        markers = sb.extract_slack_reminders(issues_store[70]["body"])
        self.assertEqual(set(markers.keys()), {"UALICE", "UBOB"})

    def test_sync_preserves_issue_edits_saved_during_reminders_add(self):
        issue = make_issue(75, "Concurrent edit", ("input-needed", "p1"), body="## Goal\n\nOriginal")
        issues_store = {75: dict(issue)}
        comments_by_key = {75: [{"body": "<!-- card -->\n### Approve deploy?\n"}]}

        def fake_iapi(k, path="", method="GET", body=None):
            if method == "GET":
                return dict(issues_store[k])
            if method == "PATCH":
                issues_store[k]["body"] = body["body"]
                return dict(issues_store[k])
            raise AssertionError((k, path, method))

        def fake_slack_api(method, *, payload=None, token=None):
            if method == "auth.test":
                return {"ok": True, "user_id": "U111"}
            if method == "reminders.add":
                # Simulate a human editing the GitHub issue while reminders.add is in flight
                issues_store[75]["body"] = "## Goal\n\nEdited during Slack call"
                return {"ok": True, "reminder": {"id": "Rm75", "text": payload["text"]}}
            raise AssertionError(method)

        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            sb.sync_decision_reminders(
                [dict(issue)],
                token="xoxp-test",
                comments_by_key=comments_by_key,
                iapi=fake_iapi,
                slack_api=fake_slack_api,
            )

        self.assertIn("Edited during Slack call", issues_store[75]["body"])
        self.assertIn("user=U111 id=Rm75", issues_store[75]["body"])

    def test_sync_dry_run_does_not_skip_decision_synced_only_by_teammate(self):
        base = make_issue(80, "Shared dry run", ("input-needed", "p1"))
        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            todo = sb.collect_decision_todos([base], comments_by_key={80: []})[0]
            expected_hash = sb.decision_reminder_hash(todo)
        teammate_synced = dict(base)
        teammate_synced["body"] = sb.upsert_slack_reminder_marker(base["body"], "UALICE", "RmALICE", expected_hash)
        slack_calls = []

        def fake_slack_api(method, *, payload=None, token=None):
            slack_calls.append(method)
            if method == "auth.test":
                return {"ok": True, "user_id": "UBOB"}
            raise AssertionError(f"dry_run must not mutate Slack: {method}")

        with patch.object(task, "full", return_value="TimurBerdiev/brain-core"):
            res_with_tok = sb.sync_decision_reminders(
                [teammate_synced],
                token="xoxp-bob",
                dry_run=True,
                comments_by_key={80: []},
                slack_api=fake_slack_api,
            )
            with patch.dict("os.environ", {}, clear=True):
                res_offline = sb.sync_decision_reminders(
                    [teammate_synced],
                    dry_run=True,
                    comments_by_key={80: []},
                    slack_api=fake_slack_api,
                )

        self.assertEqual(slack_calls, ["auth.test"])
        self.assertEqual(len(res_with_tok["created"]), 1)
        self.assertEqual(res_with_tok["skipped"], [])
        self.assertEqual(len(res_offline["created"]), 1)
        self.assertEqual(res_offline["skipped"], [])


if __name__ == "__main__":
    unittest.main()
