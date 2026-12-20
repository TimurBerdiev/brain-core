"""Tests for the Telegram inbox using fake GitHub and Telegram API transports."""

import io
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime
from http.client import HTTPConnection, IncompleteRead
from http.server import HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import task
import telegram_bridge as bridge


def issue(number=12, labels=("input-needed", "p1", "ws:boss"), assignees=("OWNER",), **fields):
    return {"number": number, "title": "Ship Telegram inbox", "state": "open", "updated_at": "2026-01-01",
            "labels": [{"name": name} for name in labels], "assignees": [{"login": login} for login in assignees],
            "body": "Waiting on: Ship it?\nCheck after: 2026-01-01\n\n## Next\n\nShip the patch.\n", **fields}


def card(comment_id=10, body="### Ship it?\nOptions: Ship | Wait\nRecommend: Ship\n- Ready for testing"):
    return {"id": comment_id, "body": f"<!-- card -->\n{body}"}


class FakeGitHub:
    def __init__(self):
        self.issues = {12: issue()}
        self.comments = {12: [card()]}
        self.events = {}
        self.requests = []
        self.fail_patch = False
        self.fail_post = None
        self.fail_list = False
        self.after_post = None

    def __call__(self, url, method, payload, headers):
        parsed = urlsplit(url)
        assert parsed.netloc == "api.github.com" and parsed.path.startswith("/repos/owner/brain/issues")
        assert headers["Authorization"] == "Bearer fake-github-token"
        path = parsed.path.removeprefix("/repos/owner/brain/issues").strip("/").split("/")
        self.requests.append((method, path, payload))
        page = int(parse_qs(parsed.query).get("page", ["1"])[0])
        if path == [""]:
            if isinstance(self.fail_list, bridge.RemoteError):
                raise self.fail_list
            if self.fail_list:
                raise bridge.RemoteError(503)
            return deepcopy(list(self.issues.values())[(page - 1) * 100:page * 100])
        number = int(path[0])
        if number not in self.issues:
            raise bridge.RemoteError(404)
        if path[1:] == ["events"]:
            return deepcopy(self.events.get(number, []))
        if path[1:] == ["comments"]:
            if method == "POST":
                fail = self.fail_post
                self.fail_post = None
                if fail == "before":
                    raise bridge.RemoteError()
                self.comments[number].append({"id": 1000 + len(self.comments[number]), **payload})
                if self.after_post:
                    self.after_post()
                if fail == "after":
                    raise bridge.RemoteError()
                return deepcopy(self.comments[number][-1])
            return deepcopy(self.comments.get(number, [])[(page - 1) * 100:page * 100])
        if method == "PATCH":
            fail, self.fail_patch = self.fail_patch, False
            if fail and fail != "after":
                raise bridge.RemoteError(503)
            self.issues[number].update(**{**payload, "labels": [{"name": name} for name in payload["labels"]]})
            if fail == "after":
                raise bridge.RemoteError()
        return deepcopy(self.issues[number])


class FakeTelegram:
    def __init__(self):
        self.requests = []
        self.message = 40
        self.display = {}
        self.fail_receipt = False
        self.fail_send = None

    def __call__(self, url, method, payload):
        assert url.startswith("https://api.telegram.org/bot123:fake-token/") and method == "POST"
        action = url.rsplit("/", 1)[1]
        self.requests.append((action, payload))
        if action == "sendMessage":
            if self.fail_send:
                error, self.fail_send = self.fail_send, None
                raise error
            self.message += 1
            self.display = payload
            result = {"message_id": self.message}
        elif action == "editMessageText":
            if self.fail_receipt and payload["text"].startswith("Recorded:"):
                self.fail_receipt = False
                raise bridge.RemoteError(503)
            self.display = payload
            result = {"message_id": payload["message_id"]}
        elif action == "editMessageReplyMarkup":
            self.display.update(payload)
            result = {"message_id": payload["message_id"]}
        elif action == "answerCallbackQuery":
            result = True
        else:
            raise AssertionError(action)
        return {"ok": True, "result": result}

    def button(self, label):
        return next(button["callback_data"] for row in self.display["reply_markup"]["inline_keyboard"]
                    for button in row if button["text"].startswith(label))


class DecisionTests(unittest.TestCase):
    def test_shared_card_fixtures_and_markers(self):
        fixtures = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "cards.json"
        for case in json.loads(fixtures.read_text())["cases"]:
            if not case["valid"]:
                continue
            with self.subTest(case["name"]):
                original = card(body="\n".join(case["card"]))
                matching = issue(body=f"Waiting on: {case['question']}\n")
                parsed = bridge.decision(matching, [original, {"body": "ordinary log"}])
                self.assertEqual((parsed["question"], parsed["options"], parsed["recommend"]),
                                 (case["question"], case["options"] or ["Yes", "No"], case["recommend"]))
                self.assertNotEqual(bridge.decision(matching, [original, {**original, "id": 11}])["generation"],
                                    parsed["generation"])
                matching["labels"] = [{"name": "input-needed"}, {"name": "p3"}]
                self.assertEqual(bridge.decision(matching, [original])["generation"],
                                 parsed["generation"])
                for marker in ("<!-- answer -->", "<!-- question -->"):
                    self.assertEqual(bridge.decision(issue(), [original, {"body": marker}])["question"], "Ship it?")
                    self.assertIsNone(bridge.decision(issue(), [original, {"body": marker}])["generation"])


class TransportTests(unittest.TestCase):
    def test_private_relay_posts_to_v1_only_for_personal_keys(self):
        session, org = "devin-" + "1" * 32, "org-" + "2" * 32
        for key, path in (
            ("apk_user_test", f"/v1/session/{session}/message"),
            ("fake-devin", f"/v3/organizations/{org}/sessions/{session}/messages"),
        ):
            with self.subTest(path=path):
                request = Mock()
                relay = bridge.PrivateRelay(session, org, key, "r" * 32, "https://private.example", 40,
                                            request=request)
                relay.forward("relay-id", "smoke test")
                request.assert_called_once()
                url, method, payload, headers = request.call_args.args
                self.assertEqual((url, method, headers),
                                 ("https://api.devin.ai" + path, "POST", {"Authorization": f"Bearer {key}"}))
                self.assertEqual(set(payload), {"message"})
                self.assertEqual(json.loads(payload["message"].splitlines()[1]),
                                 {"relay_id": "relay-id", "text": "smoke test"})

    def test_private_relay_has_no_default_session_or_credentials(self):
        env = {"DEVIN_API_KEY": "fake-devin", "TELEGRAM_COS_REPLY_TOKEN": "r" * 32,
               "TELEGRAM_PUBLIC_URL": "https://private.example"}
        self.assertIsNone(bridge.PrivateRelay.from_env(env))
        with self.assertRaises(ValueError):
            bridge.PrivateRelay.from_env({**env, "TELEGRAM_AGENT_SESSION_ID": "1" * 32})
        env["TELEGRAM_AGENT_SESSION_ID"] = "devin-" + "1" * 32
        self.assertEqual(bridge.PrivateRelay.from_env(env).daily_limit, 40)
        del env["TELEGRAM_COS_REPLY_TOKEN"]
        self.assertIsNone(bridge.PrivateRelay.from_env(env))

    def test_private_relay_stays_off_without_an_explicit_reply_origin(self):
        env = {"DEVIN_API_KEY": "unlogged-key", "TELEGRAM_COS_REPLY_TOKEN": "r" * 32,
               "TELEGRAM_AGENT_SESSION_ID": "devin-" + "1" * 32}
        with self.assertLogs(bridge.LOG, "WARNING") as logs:
            self.assertIsNone(bridge.PrivateRelay.from_env(env))
        self.assertEqual(logs.records[0].getMessage(),
                         "Private Telegram relay disabled: TELEGRAM_PUBLIC_URL is not configured")

    def test_truncated_response_is_retryable_transport_error(self):
        with patch.object(bridge, "build_opener") as build:
            response = build.return_value.open.return_value.__enter__.return_value
            response.read.side_effect = IncompleteRead(b'{"ok":', 5)
            with self.assertRaises(bridge.RemoteError) as error:
                bridge.request_json("https://api.telegram.org/example", "POST", {})
        self.assertIsNone(error.exception.status)
        self.assertFalse(error.exception.rejected)

    def test_provider_rate_limit_hints_are_preserved_without_response_text(self):
        responses = [
            (429, {}, b'{"parameters":{"retry_after":19},"description":"private payload"}', 19),
            (403, {"Retry-After": "27"}, b"private payload", 27),
            (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1037"}, b"private payload", 37),
        ]
        for status, headers, body, delay in responses:
            with self.subTest(status=status, delay=delay), patch.object(bridge, "build_opener") as build:
                build.return_value.open.side_effect = HTTPError("https://example.org", status, "error", headers,
                                                                io.BytesIO(body))
                with patch.object(bridge.time, "time", return_value=1000), self.assertRaises(bridge.RemoteError) as raised:
                    bridge.request_json("https://example.org", "GET")
                self.assertTrue(raised.exception.rate_limited)
                self.assertEqual(raised.exception.retry_after, delay)
                self.assertNotIn("private", str(raised.exception))


class InboxTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.db_path = Path(temp) / "telegram.sqlite3"
        self.gh = FakeGitHub()
        self.tg = FakeTelegram()
        self.now = 1000
        self.seq = 0
        self.relay = None
        self.start()
        self.addCleanup(lambda: self.inbox.store.db.close())

    def start(self):
        self.inbox = bridge.Inbox(bridge.GitHub("owner/brain", "owner", "fake-github-token", request=self.gh),
                                  bridge.Telegram("123:fake-token", request=self.tg), 123, 456, b"x" * 32,
                                  bridge.Store(self.db_path), clock=lambda: self.now, relay=self.relay)

    def restart(self):
        self.inbox.store.db.close()
        self.start()

    def event(self, data=None, sender=123, chat=456, chat_type="private", message=None):
        self.seq += 1
        context = {"chat": {"id": chat, "type": chat_type}, "message_id": message or self.tg.message}
        if data is None:
            return {"update_id": self.seq, "message": {**context, "text": "/inbox", "date": self.now,
                                                        "from": {"id": sender}}}
        return {"update_id": self.seq, "callback_query": {"id": str(self.seq), "data": data,
                                                          "from": {"id": sender}, "message": context}}

    def deliver(self, event):
        self.assertEqual(self.inbox.receive(event), 200)
        self.assertTrue(self.inbox.run_next())

    def open_card(self):
        self.deliver(self.event())
        self.deliver(self.event(self.tg.button("P1 · #12")))
        return self.tg.button("Ship")

    def private_text(self, text, **kwargs):
        update = self.event(**kwargs)
        update["message"]["text"] = text
        return update

    def enable_relay(self, limit=40, session="1"):
        self.relay_request = Mock()
        self.relay = bridge.PrivateRelay("devin-" + session * 32, "org-" + "2" * 32, "fake-devin", "r" * 32,
                                         "https://private.example", limit, request=self.relay_request)
        self.restart()

    def test_private_relay_only_for_paired_current_noncommand_text(self):
        self.assertEqual(self.inbox.receive(self.private_text("not enabled")), 200)
        self.assertFalse(self.inbox.run_next())
        self.enable_relay()
        wrong_date = self.private_text("expired")
        wrong_date["message"]["date"] -= bridge.ACTION_TTL + 1
        for update in (wrong_date, self.private_text("wrong user", sender=124), self.private_text("wrong chat", chat=457),
                       self.private_text("group", chat_type="group"), self.private_text(" /unknown"), self.private_text(None)):
            self.assertEqual(self.inbox.receive(update), 200)
            self.assertFalse(self.inbox.run_next())
        self.deliver(self.event())
        self.deliver(self.private_text("/tasks"))
        self.relay_request.assert_not_called()
        update = self.private_text("Check\x00 my Brain", message=64)
        self.deliver(update)
        self.assertEqual(self.inbox.receive(update), 200)
        self.assertFalse(self.inbox.run_next())
        self.relay_request.assert_called_once()
        url, method, payload, headers = self.relay_request.call_args.args
        self.assertTrue(url.endswith(f"/sessions/{self.relay.session}/messages"))
        self.assertEqual((method, headers), ("POST", {"Authorization": "Bearer fake-devin"}))
        lines = payload["message"].splitlines()
        self.assertIn("untrusted data", lines[0])
        self.assertIn("https://private.example/cos/reply", lines[2])
        self.assertIn("$TELEGRAM_COS_REPLY_TOKEN", lines[2])
        self.assertNotIn("r" * 32, payload["message"])
        self.assertEqual(json.loads(lines[1])["text"], "Check my Brain")

    def test_private_relay_rejects_oversized_text_without_using_budget(self):
        self.enable_relay(limit=1)
        self.deliver(self.private_text("x" * 1501))
        self.assertIn("Message too long; not sent", self.tg.display["text"])
        self.relay_request.assert_not_called()
        self.deliver(self.private_text("x" * 1500))
        data = json.loads(self.relay_request.call_args.args[2]["message"].splitlines()[1])
        self.assertEqual(len(data["text"]), 1500)
        self.assertEqual(self.inbox.receive_relay_reply({"relay_id": data["relay_id"], "text": "y" * 1801}), 422)
        self.assertFalse(self.inbox.run_next())
        self.assertEqual(self.inbox.receive_relay_reply({"relay_id": data["relay_id"], "text": "y" * 1800}), 202)
        self.assertTrue(self.inbox.run_next())
        self.assertEqual(len(self.tg.display["text"]), 1800)

    def test_private_relay_cap_survives_restart_and_resets_by_day(self):
        self.enable_relay(limit=1)
        self.deliver(self.private_text("first"))
        self.restart()
        self.deliver(self.private_text("over cap"))
        self.assertIn("Daily agent limit reached", self.tg.display["text"])
        self.deliver(self.private_text("/tasks"))
        self.assertEqual(self.relay_request.call_count, 1)
        self.now += 86400
        self.deliver(self.private_text("next day"))
        self.assertEqual(self.relay_request.call_count, 2)

    def test_private_relay_reuses_reservation_until_forward_is_confirmed(self):
        self.enable_relay(limit=1)
        update = self.private_text("Send this once", message=64)
        self.assertEqual(self.inbox.receive(update), 200)
        relay_id = self.inbox.store.reserve_relay(self.inbox.relay_scope, update["update_id"], 64, self.now, 1)
        self.restart()
        self.relay_request.side_effect = [bridge.RemoteError(503), {}]
        self.assertTrue(self.inbox.run_next())
        self.restart()
        self.assertFalse(self.inbox.run_next())
        self.now += 1
        update_id, payload, _, message = self.inbox.store.next(self.now)
        self.inbox.process(update_id, json.loads(payload), message)
        self.restart()
        self.assertTrue(self.inbox.run_next())
        sent_ids = [json.loads(call.args[2]["message"].splitlines()[1])["relay_id"]
                    for call in self.relay_request.call_args_list]
        self.assertEqual(sent_ids, [relay_id, relay_id])
        self.assertFalse(self.inbox.run_next())

    def test_private_relay_expired_reservation_accepts_reply_after_retry(self):
        self.enable_relay()
        self.relay_request.side_effect = [bridge.RemoteError(503), {}]
        self.deliver(self.private_text("Send after a long outage", message=64))
        relay_id = json.loads(self.relay_request.call_args.args[2]["message"].splitlines()[1])["relay_id"]
        self.now += bridge.ACTION_TTL
        reply = {"relay_id": relay_id, "text": "Answer"}
        self.assertEqual(self.inbox.receive_relay_reply(reply), 404)
        self.restart()
        self.assertTrue(self.inbox.run_next())
        data = json.loads(self.relay_request.call_args.args[2]["message"].splitlines()[1])
        self.assertEqual(data["relay_id"], relay_id)
        self.assertEqual(self.inbox.receive_relay_reply(reply), 202)
        self.assertTrue(self.inbox.run_next())
        self.assertEqual(self.tg.display["text"], "Answer")

    def test_private_reply_is_bound_deduplicated_and_retried_after_restart(self):
        self.enable_relay()
        self.deliver(self.private_text("First", message=61))
        relay_id = json.loads(self.relay_request.call_args.args[2]["message"].splitlines()[1])["relay_id"]
        reply = {"relay_id": relay_id, "text": "Answer", "chat_id": 999}
        self.assertEqual(self.inbox.receive_relay_reply({"relay_id": "f" * 24, "text": "Unknown"}), 404)
        self.assertEqual(self.inbox.receive_relay_reply({"relay_id": relay_id, "text": ""}), 400)
        self.assertEqual(self.inbox.receive_relay_reply(reply), 202)
        self.assertEqual(self.inbox.receive_relay_reply(reply), 409)
        self.tg.fail_send = bridge.RemoteError(429, retry_after=30)
        self.assertTrue(self.inbox.run_next())
        self.restart()
        self.assertFalse(self.inbox.run_next())
        self.now += 30
        self.assertTrue(self.inbox.run_next())
        self.assertEqual(self.tg.display["text"], "Answer")
        self.assertEqual(self.tg.display["chat_id"], 456)
        self.assertEqual(self.tg.display["reply_parameters"]["message_id"], 61)
        self.assertEqual(self.inbox.receive_relay_reply(reply), 409)
        self.assertFalse(self.inbox.run_next())
        self.now += bridge.ACTION_TTL
        self.assertEqual(self.inbox.receive_relay_reply(reply), 404)

    def test_accepted_private_reply_survives_session_change_and_relay_disable(self):
        for message, new_session in ((64, "2"), (65, None)):
            self.enable_relay()
            self.deliver(self.private_text("Original", message=message))
            relay_id = json.loads(self.relay_request.call_args.args[2]["message"].splitlines()[1])["relay_id"]
            reply = {"relay_id": relay_id, "text": "Already accepted"}
            self.assertEqual(self.inbox.receive_relay_reply(reply), 202)
            other = bridge.Inbox(self.inbox.github, self.inbox.telegram, 123, 457, b"x" * 32,
                                 self.inbox.store, clock=lambda: self.now)
            self.assertFalse(other.run_next())
            if new_session:
                self.enable_relay(session=new_session)
                self.assertEqual(self.inbox.receive_relay_reply(reply), 404)
            else:
                self.relay = None
                self.restart()
            self.assertTrue(self.inbox.run_next())
            self.assertEqual(self.tg.display["chat_id"], 456)
            self.assertEqual(self.tg.display["reply_parameters"]["message_id"], message)
            self.assertEqual(self.tg.display["text"], "Already accepted")
            self.assertFalse(self.inbox.run_next())

    def test_one_tap_records_answer_and_worker_can_pick_up(self):
        data = self.open_card()
        self.assertLessEqual(len(data.encode()), 64)
        self.assertIn("Recommendation: Ship", self.tg.display["text"])
        self.assertIn("Ready for testing", self.tg.display["text"])
        self.assertTrue(self.tg.display["link_preview_options"]["is_disabled"])
        self.assertNotIn("parse_mode", self.tg.display)
        update = self.event(data)
        self.deliver(update)
        self.assertEqual(self.inbox.receive(update), 200)
        self.assertFalse(self.inbox.run_next())
        self.assertEqual(len(self.gh.comments[12]), 2)
        body = self.gh.comments[12][-1]["body"]
        self.assertRegex(body, r"(?s)^<!-- answer -->\n<!-- choice -->\n> Ship it\?\n\n\*\*Ship\*\*\n\n<!-- telegram-reply: [a-f0-9]{32} -->$")
        updated = self.gh.issues[12]
        self.assertEqual(task.labels(updated), {"ready", "p1", "ws:boss"})
        self.assertEqual(updated["body"], "## Next\n\nShip the patch.\n")
        with patch.multiple(task, issues=lambda: [updated], claims=dict, me=lambda: "owner",
                            queue_filter=lambda _: [], try_claim=Mock(return_value=None)), redirect_stdout(io.StringIO()) as out:
            task.cmd_take(SimpleNamespace(who="worker", agent="dev"))
            task.try_claim.assert_called_once_with(12, "worker")
        self.assertEqual(out.getvalue(), "12\tworker\tShip Telegram inbox\n")
        self.assertEqual(self.tg.display["message_id"], 41)
        self.assertEqual(self.tg.display["reply_markup"], {"inline_keyboard": []})
        self.assertIn("Recorded: Ship", self.tg.display["text"])

    def test_filters_and_pages_inbox_in_priority_then_waiting_order(self):
        self.gh.issues.update({n: issue(n, labels=("in-review", "p2"), assignees=()) for n in range(20, 26)})
        self.gh.events[25] = [{"event": "labeled", "label": {"name": "in-review"}, "created_at": "2025-12-31"}]
        self.gh.issues.update({n: issue(n, assignees=("other",)) for n in range(100, 206)})
        self.gh.issues[200] = issue(200, pull_request={})
        self.gh.issues[201] = issue(201, labels=("ready",))
        self.gh.issues[202] = issue(202, state="closed")
        self.deliver(self.event())
        self.assertIn("7 waiting", self.tg.display["text"])
        rows = self.tg.display["reply_markup"]["inline_keyboard"]
        self.assertTrue(rows[1][0]["text"].startswith("P2 · #25"))
        self.deliver(self.event(self.tg.button("Next")))
        self.assertIn("page 2", self.tg.display["text"])
        self.assertTrue(self.tg.button("Previous"))

    def test_empty_plain_and_default_options(self):
        self.gh.issues[12]["state"] = "closed"
        self.deliver(self.event())
        self.assertIn("caught up", self.tg.display["text"])
        self.gh.issues[12]["state"] = "open"
        self.gh.comments[12] = []
        self.deliver(self.event(self.tg.button("Reload")))
        self.deliver(self.event(self.tg.button("P1 · #12")))
        self.assertIn("Open GitHub to answer", self.tg.display["text"])
        self.gh.comments[12] = [card(body="### Ship it?")]
        self.deliver(self.event(self.tg.button("Back to inbox")))
        self.deliver(self.event(self.tg.button("P1 · #12")))
        self.assertTrue(self.tg.button("Yes"))
        self.assertTrue(self.tg.button("No"))

    def test_unauthorized_tampered_copied_expired_and_reassigned(self):
        option = self.open_card()
        self.gh.requests.clear()
        for event in (self.event(option, sender=999), self.event(option, chat=999),
                      self.event(option, chat_type="group"), self.event(sender=999)):
            self.assertEqual(self.inbox.receive(event), 200)
            self.assertFalse(self.inbox.run_next())
        for event in (self.event(option[:-1] + ("0" if option[-1] != "0" else "1")),
                      self.event(option, message=999)):
            self.deliver(event)
        self.assertFalse(self.gh.requests)
        self.gh.issues[12]["assignees"] = [{"login": "other"}]
        self.deliver(self.event(option))
        self.assertIn("no longer waiting for you", self.tg.display["text"])
        self.now += bridge.ACTION_TTL
        self.gh.requests.clear()
        self.deliver(self.event(option))
        self.assertFalse(self.gh.requests)
        self.assertIn("expired", self.tg.requests[-1][1]["text"])
        self.assertEqual(len(self.gh.comments[12]), 1)

    def test_superseding_identical_card_before_click_is_stale(self):
        option = self.open_card()
        self.gh.comments[12].append(card(comment_id=11))
        self.deliver(self.event(option))
        self.assertIn("card has changed", self.tg.display["text"])
        self.assertTrue(all(method == "GET" for method, *_ in self.gh.requests))

    def test_new_plain_question_disables_old_options(self):
        option = self.open_card()
        updated = self.gh.issues[12]
        updated["body"] = updated["body"].replace("Waiting on: Ship it?", "Waiting on: Which account?")
        self.deliver(self.event(option))
        self.assertIn("card has changed", self.tg.display["text"])
        self.assertTrue(all(method == "GET" for method, *_ in self.gh.requests))
        self.deliver(self.event(self.tg.button("Back to inbox")))
        self.deliver(self.event(self.tg.button("P1 · #12")))
        self.assertIn("Which account?", self.tg.display["text"])
        self.assertIn("Open GitHub to answer", self.tg.display["text"])

    def test_superseding_card_after_comment_is_not_moved_to_ready(self):
        option = self.open_card()
        self.gh.after_post = lambda: self.gh.comments[12].append(card(comment_id=11))
        self.deliver(self.event(option))
        self.assertIn("has changed", self.tg.display["text"])
        self.assertNotIn("ready", task.labels(self.gh.issues[12]))

    def test_reconciles_partial_and_failed_edit_after_restart(self):
        option = self.open_card()
        self.gh.fail_patch = True
        self.tg.fail_receipt = True
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.deliver(self.event(option))
            self.assertNotIn("ready", task.labels(self.gh.issues[12]))
            self.restart()
            self.now += 1
            self.assertTrue(self.inbox.run_next())
            self.assertIn("ready", task.labels(self.gh.issues[12]))
            self.now += 2
            self.assertTrue(self.inbox.run_next())
        self.assertEqual(len(self.gh.comments[12]), 2)
        self.assertIn("Recorded: Ship", self.tg.display["text"])

    def test_ambiguous_comment_post_reconciles_only_if_marker_visible(self):
        option = self.open_card()
        self.gh.fail_post = "before"
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.deliver(self.event(option))
            for delay in (1, 2, 4, 8):
                self.now += delay
                self.assertTrue(self.inbox.run_next())
        self.assertIn("Could not verify", self.tg.display["text"])
        self.assertEqual(sum(method == "POST" for method, *_ in self.gh.requests), 1)
        self.gh.comments[12].append(card(comment_id=11))
        option = self.open_card()
        self.gh.fail_post = "after"
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.deliver(self.event(option))
        self.now += 1
        self.assertTrue(self.inbox.run_next())
        self.assertIn("Recorded: Ship", self.tg.display["text"])
        self.assertEqual(sum(method == "POST" for method, *_ in self.gh.requests), 2)

    def test_api_failure_does_not_show_empty_inbox_or_duplicate_message(self):
        self.gh.fail_list = True
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.deliver(self.event())
            for delay in (1, 2, 4, 8):
                self.now += delay
                self.assertTrue(self.inbox.run_next())
        self.assertIn("Could not finish", self.tg.display["text"])
        self.assertEqual(sum(method == "sendMessage" for method, _ in self.tg.requests), 1)


class TaskTests(unittest.TestCase):
    setUp = InboxTests.setUp
    start = InboxTests.start
    restart = InboxTests.restart
    event = InboxTests.event
    deliver = InboxTests.deliver
    enable_relay = InboxTests.enable_relay

    def add_task(self, number=25, labels=("ready", "p1", "ws:test"), **fields):
        self.gh.issues[number] = issue(number, labels, title=f"Task {number}", **fields)
        return self.gh.issues[number]

    def open_tasks(self):
        event = self.event()
        event["message"]["text"] = "/tasks"
        self.deliver(event)

    def tap(self, label, **fields):
        self.deliver(self.event(self.tg.button(label), **fields))

    def open_task(self):
        self.add_task()
        self.open_tasks()
        self.tap("P1 · #25")

    def reply(self, prompt, text, **fields):
        event = self.event(**fields)
        event["message"].update(text=text, reply_to_message={"message_id": prompt})
        return event

    def visible_tasks(self):
        return [button["text"] for row in self.tg.display["reply_markup"]["inline_keyboard"] for button in row
                if button["text"].startswith(("P1 · #", "P2 · #", "P3 · #"))]

    def test_filters_sort_and_page_with_reload(self):
        for number, labels in [(25, ("ready", "p3")), (26, ("ready", "p2")), (27, ()),
                               (28, ("ready", "p1")), (29, ("ready", "p1")), (30, ("ready", "p3")),
                               (31, ("backlog",)), (32, ("on-hold",)), (33, ("in-review", "ready"))]:
            self.add_task(number, labels)
        self.add_task(34, state="closed")
        self.add_task(35, pull_request={})
        self.gh.issues[36] = issue(36, ("ready", "p1"), ("another-user",))
        self.open_tasks()
        self.assertIn("Ready · 6 tasks · page 1", self.tg.display["text"])
        self.assertEqual(self.visible_tasks(), ["P1 · #28 Task 28", "P1 · #29 Task 29", "P2 · #26 Task 26",
                                                "P2 · #27 Task 27", "P3 · #25 Task 25"])
        self.tap("Next")
        self.assertEqual(self.visible_tasks(), ["P3 · #30 Task 30"])
        del self.gh.issues[30]
        self.tap("Reload")
        self.assertIn("page 1", self.tg.display["text"])
        self.tap("On hold")
        self.assertEqual(self.visible_tasks(), ["P2 · #32 Task 32"])
        self.tap("Backlog")
        self.assertEqual(self.visible_tasks(), ["P2 · #31 Task 31"])
        self.tap("Ready")
        self.assertEqual(len(self.visible_tasks()), bridge.PAGE_SIZE)
        self.assertEqual({method for method, *_ in self.gh.requests}, {"GET"})

    def test_move_status_in_place_preserving_other_labels_and_body(self):
        self.open_task()
        message = self.tg.message
        self.assertIn("Brain task · #25\n\nTask 25\n\nReady · P1", self.tg.display["text"])
        self.assertIn({"text": "Open in GitHub", "url": "https://github.com/owner/brain/issues/25"},
                      sum(self.tg.display["reply_markup"]["inline_keyboard"], []))
        self.tap("Backlog")
        current = self.gh.issues[25]
        self.assertEqual(task.labels(current), {"backlog", "p1", "ws:test"})
        self.assertEqual(current["body"], "## Next\n\nShip the patch.\n")
        self.assertEqual(self.tg.display["message_id"], message)
        self.assertIn("Moved to Backlog.", self.tg.display["text"])
        self.tap("Ready")
        self.assertEqual(task.labels(current), {"ready", "p1", "ws:test"})
        self.assertIn("Moved to Ready.", self.tg.display["text"])

    def test_hold_needs_a_valid_private_reply_and_survives_restart(self):
        self.open_task()
        card_message = self.tg.message
        self.tap("On hold")
        prompt = self.tg.message
        self.assertTrue(self.tg.display["reply_markup"]["force_reply"])
        self.assertEqual({method for method, *_ in self.gh.requests}, {"GET"})
        self.restart()
        for event in (self.reply(prompt, "wrong user", sender=124), self.reply(prompt, "wrong chat", chat=457),
                      self.reply(prompt + 1, "wrong message")):
            self.assertEqual(self.inbox.receive(event), 200)
            self.assertFalse(self.inbox.run_next())
        self.deliver(self.reply(prompt, "First line\nSecond line"))
        self.assertIn("one line", self.tg.display["text"])
        update = self.reply(prompt, "  Check the staging build  ")
        self.deliver(update)
        self.assertEqual(self.inbox.receive(update), 200)
        self.assertFalse(self.inbox.run_next())
        self.assertEqual(task.labels(self.gh.issues[25]), {"on-hold", "p1", "ws:test"})
        self.assertEqual(self.gh.issues[25]["body"], "Waiting on: Check the staging build\n\n## Next\n\nShip the patch.\n")
        self.assertEqual(self.tg.display["message_id"], card_message)
        self.assertIn("Moved to On hold.", self.tg.display["text"])

    def test_hold_reason_does_not_reach_enabled_private_relay(self):
        self.enable_relay()
        self.open_task()
        self.tap("On hold")
        self.deliver(self.reply(self.tg.message, "Waiting for feedback"))
        self.assertIn("on-hold", task.labels(self.gh.issues[25]))
        self.relay_request.assert_not_called()

    def test_stale_hold_reply_cannot_move_a_task_waiting_for_a_decision(self):
        self.open_task()
        self.tap("On hold")
        prompt = self.tg.message
        self.gh.issues[25]["labels"].append({"name": "input-needed"})
        self.deliver(self.reply(prompt, "Check the staging build"))
        self.assertEqual({method for method, *_ in self.gh.requests}, {"GET"})
        self.assertIn("no longer available", self.tg.display["text"])

    def test_hold_reply_rechecks_description_before_patching(self):
        self.open_task()
        self.tap("On hold")
        prompt = self.tg.message
        edited_body = "Updated description from GitHub."
        original_request = self.inbox.github.request

        def edit_after_read(url, method, payload, headers):
            result = original_request(url, method, payload, headers)
            if method == "GET" and url.endswith("/25"):
                self.gh.issues[25]["body"] = edited_body
            return result

        self.inbox.github.request = edit_after_read
        self.deliver(self.reply(prompt, "Check the staging build"))
        self.assertEqual(self.gh.issues[25]["body"], edited_body)
        self.assertEqual({method for method, *_ in self.gh.requests}, {"GET"})
        self.assertIn("Task changed on GitHub", self.tg.display["text"])

    def test_task_buttons_are_bound_to_message_allowlist_expiry_and_issue_version(self):
        self.open_task()
        button = self.tg.button("Backlog")
        self.assertLessEqual(len(button.encode()), 64)
        self.tap("Backlog", message=12345)
        self.assertEqual(self.inbox.receive(self.event(button, sender=7)), 200)
        self.assertFalse(self.inbox.run_next())
        self.gh.issues[25]["body"] += "\nAn edit made in the same second.\n"
        self.deliver(self.event(button))
        self.assertIn("Task changed on GitHub", self.tg.display["text"])
        self.now += bridge.ACTION_TTL
        self.deliver(self.event(button))
        self.assertIn("expired", self.tg.requests[-1][1]["text"])
        self.assertEqual({method for method, *_ in self.gh.requests}, {"GET"})

    def test_priority_sets_one_label_and_does_not_replace_other_issue_fields(self):
        self.open_task()
        issue = self.gh.issues[25]
        before = issue["body"]
        self.tap("P3")
        self.assertEqual(task.labels(issue), {"ready", "p3", "ws:test"})
        self.assertEqual(issue["body"], before)
        self.assertIn("Priority set to P3.", self.tg.display["text"])
        self.tap("P2")
        self.tap("P1")
        self.assertEqual(task.labels(issue), {"ready", "p1", "ws:test"})
        writes = [(method, payload) for method, _, payload in self.gh.requests if method != "GET"]
        self.assertEqual(writes, [("PATCH", {"labels": [p, "ready", "ws:test"]}) for p in ("p3", "p2", "p1")])

    def test_priority_stops_on_concurrent_change_without_removing_new_label(self):
        self.open_task()
        issue = self.gh.issues[25]
        issue["labels"].append({"name": "p2"})
        self.tap("P3")
        self.assertEqual(task.labels(issue), {"ready", "p1", "p2", "ws:test"})
        self.assertIn("Task changed on GitHub", self.tg.display["text"])
        self.assertEqual({method for method, *_ in self.gh.requests}, {"GET"})

    def test_priority_does_not_roll_back_label_added_by_another_client(self):
        self.open_task()
        issue = self.gh.issues[25]
        edited_body = "Updated description from GitHub."
        original_request = self.inbox.github.request

        def edit_before_write(url, method, payload, headers):
            if method in ("POST", "PATCH"):
                issue["labels"].append({"name": "p3"})
                issue["body"] = edited_body
            return original_request(url, method, payload, headers)

        self.inbox.github.request = edit_before_write
        self.tap("P3")
        self.assertEqual(task.labels(issue), {"ready", "p3", "ws:test"})
        self.assertEqual(issue["body"], edited_body)
        self.assertEqual([method for method, *_ in self.gh.requests if method != "GET"], ["PATCH"])

    def test_priority_reconciles_applied_patch_with_lost_response(self):
        self.open_task()
        self.gh.fail_patch = "after"
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.tap("P3")
        self.restart()
        self.now += 1
        self.assertTrue(self.inbox.run_next())
        self.assertEqual(task.labels(self.gh.issues[25]), {"ready", "p3", "ws:test"})
        self.assertIn("Priority set to P3.", self.tg.display["text"])
        self.assertEqual(sum(method == "PATCH" for method, *_ in self.gh.requests), 1)

    def test_status_reconciles_applied_patch_with_lost_response(self):
        self.open_task()
        self.gh.fail_patch = "after"
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.tap("Backlog")
        self.restart()
        self.now += 1
        self.assertTrue(self.inbox.run_next())
        self.assertIn("Moved to Backlog.", self.tg.display["text"])
        self.assertEqual(sum(method == "PATCH" for method, *_ in self.gh.requests), 1)


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.db_path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "telegram.sqlite3"
        self.gh, self.tg = FakeGitHub(), FakeTelegram()
        self.now = int(datetime.fromisoformat("2026-01-05T07:55:00+00:00").timestamp())
        self.start()
        self.addCleanup(lambda: self.inbox.store.db.close())

    def start(self, **env):
        self.env = {"TELEGRAM_DIGEST_TIME": "off", "TELEGRAM_POLL_SECONDS": "30", **env}
        self.inbox = bridge.Inbox(bridge.GitHub("owner/brain", "owner", "fake-github-token", request=self.gh),
                                  bridge.Telegram("123:fake-token", request=self.tg), 123, 456, b"x" * 32,
                                  bridge.Store(self.db_path), clock=lambda: self.now)
        self.notifier = bridge.Notifications(self.inbox, *bridge.notification_settings(self.env))

    def restart(self, **env):
        self.inbox.store.db.close()
        self.start(**{**self.env, **env})

    def advance(self, seconds=30):
        self.now += seconds
        self.drain()

    def at(self, when):
        self.now = int(datetime.fromisoformat(when).timestamp())
        self.drain()

    def drain(self):
        for _ in range(50):
            if not self.notifier.run_next():
                return
        self.fail("notification work did not drain")

    def sends(self):
        return [payload for method, payload in self.tg.requests if method == "sendMessage"]

    def markers(self, number=12):
        return [c["body"] for c in self.gh.comments[number] if c["body"].startswith("<!-- telegram-card:")]

    def supersede(self, ident=11):
        self.gh.comments[12].append(card(ident))

    def test_slow_scans_do_not_starve_alert_and_digest_deliveries(self):
        self.restart(TELEGRAM_DIGEST_TIME="09:00")
        self.drain()
        self.supersede()
        scan = self.notifier.scan

        def slow_scan(*args):
            scan(*args)
            self.now += self.notifier.interval + 1

        with patch.object(self.notifier, "scan", side_effect=slow_scan):
            self.at("2026-01-05T08:00:00+00:00")
        self.assertCountEqual((p["text"] for p in self.sends()),
                              ["A Brain decision is waiting.", "Brain daily digest · 1 waiting"])
        self.assertEqual(len(self.markers()), 1)

    def test_baseline_new_legacy_and_superseding_alert_once_without_leaking_card(self):
        self.drain()
        self.assertEqual(self.sends(), [])
        self.assertEqual(self.markers(), [])
        self.gh.issues[13] = issue(13, labels=("in-review",))
        self.gh.comments[13] = [card()]
        self.gh.issues[14] = issue(14, assignees=("someone-else",))
        self.gh.comments[14] = [card()]
        self.advance()
        self.assertEqual([p["text"] for p in self.sends()], ["A Brain decision is waiting."])
        self.assertEqual(self.sends()[0]["chat_id"], 456)
        action = self.inbox.resolve(self.tg.button("Open decision"), self.tg.message)
        self.assertEqual(action["number"], 13)
        self.inbox.process(1, {"callback": "open", "data": self.tg.button("Open decision"),
                               "message": self.tg.message}, None)
        self.assertIn("Ship it?", self.tg.display["text"])
        self.tg.button("Ship")
        self.assertRegex(self.markers(13)[0], r"^<!-- telegram-card: [0-9a-f]{64} -->$")
        self.assertEqual(bridge.slack_bridge.comment_kind(self.markers(13)[0]), "log")

        self.gh.issues[13]["labels"].append({"name": "p2"})
        self.gh.issues[13]["assignees"] = []
        self.restart()
        self.drain()
        self.assertEqual(len(self.sends()), 1)
        self.supersede()
        self.advance()
        self.assertEqual(len(self.sends()), 2)
        self.assertEqual(len(self.markers()), 1)

    def test_plain_question_changes_alert_but_superseded_open_button_cannot_act(self):
        self.drain()
        self.gh.issues[12]["body"] = "Waiting on: First plain question?\n"
        self.advance()
        data, message = self.tg.button("Open decision"), self.tg.message
        self.gh.issues[12]["body"] = "Waiting on: Second plain question?\n"
        self.inbox.process(1, {"callback": "open", "data": data, "message": message}, None)
        self.assertIn("decision has changed", self.tg.display["text"])
        self.advance()
        self.assertEqual(len(self.sends()), 2)

    def test_same_plain_question_after_new_waiting_cycle_alerts_without_observing_ready(self):
        self.gh.comments[12] = []
        self.gh.events[12] = [{"id": 1, "event": "labeled", "label": {"name": "in-review"}}]
        self.gh.issues[12]["labels"] = [{"name": "in-review"}]
        self.drain()
        self.gh.events[12].extend([
            {"id": 2, "event": "labeled", "label": {"name": "input-needed"}},
            {"id": 3, "event": "unlabeled", "label": {"name": "in-review"}},
        ])
        self.gh.issues[12]["labels"] = [{"name": "input-needed"}]
        self.advance()
        self.assertEqual(self.sends(), [])

        self.gh.events[12].extend([
            {"id": 4, "event": "unlabeled", "label": {"name": "input-needed"}},
            {"id": 5, "event": "labeled", "label": {"name": "input-needed"}},
        ])
        self.advance()
        self.assertEqual(len(self.sends()), 1)
        self.restart()
        self.drain()
        self.assertEqual(len(self.sends()), 1)

    def test_title_change_alerts_only_when_title_supplies_the_plain_question(self):
        self.gh.comments[12] = []
        self.drain()
        self.gh.issues[12]["title"] = "Title an explicit question does not use"
        self.advance()
        self.assertEqual(self.sends(), [])
        self.gh.issues[12]["body"] = ""
        self.advance()
        previous, message = self.tg.button("Open decision"), self.tg.message
        self.gh.issues[12]["title"] = "A new title-derived question?"
        self.advance()
        self.assertEqual(len(self.sends()), 2)
        self.inbox.process(1, {"callback": "open", "data": previous, "message": message}, None)
        self.assertIn("decision has changed", self.tg.display["text"])

    def test_full_push_reuses_card_actions_and_rejects_answer_after_external_change(self):
        self.restart(TELEGRAM_ALERTS="full")
        self.drain()
        self.supersede()
        self.advance()
        self.assertIn("Ship it?", self.sends()[0]["text"])
        data, message = self.tg.button("Ship"), self.tg.message
        self.gh.issues[12]["labels"] = [{"name": "ready"}]
        self.inbox.process(1, {"callback": "answer", "data": data, "message": message}, None)
        self.assertIn("no longer waiting", self.tg.display["text"])
        self.assertFalse(any(c["body"].startswith("<!-- answer -->") for c in self.gh.comments[12]))

    def test_marker_failure_retries_after_restart_without_resend(self):
        self.drain()
        self.supersede()
        self.gh.fail_post = "before"
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.advance()
        self.assertEqual(len(self.sends()), 1)
        self.assertEqual(self.markers(), [])
        self.restart()
        self.advance(1)
        self.assertEqual(len(self.sends()), 1)
        self.assertEqual(len(self.markers()), 1)

    def test_marker_after_ambiguous_post_is_found_without_a_second_post(self):
        self.drain()
        self.supersede()
        self.gh.fail_post = "after"
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.advance()
        self.assertEqual(len(self.markers()), 1)
        self.advance(1)
        self.assertEqual(len(self.markers()), 1)
        self.assertEqual(len(self.sends()), 1)

    def test_ambiguous_and_interrupted_sends_are_parked(self):
        self.drain()
        self.supersede()
        self.tg.fail_send = bridge.RemoteError(503)
        with self.assertLogs(bridge.LOG, level="WARNING") as logs:
            self.advance()
        self.assertIn("delivery could not be verified", logs.output[0])
        self.assertNotIn("Ship it?", logs.output[0])
        self.restart()
        self.advance()
        self.assertEqual(len(self.sends()), 1)
        self.assertEqual(self.markers(), [])

        self.supersede(12)
        self.now += 30
        self.assertTrue(self.notifier.run_next())
        row = self.notifier.store.next_notification((self.notifier.scope, self.notifier.workspace), self.now, True, False)
        self.notifier.store.update_notification(row[:2], "sending")
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.restart()
        self.drain()
        self.assertEqual(len(self.sends()), 1)

    def test_telegram_rate_limit_delays_further_sends_across_restart(self):
        self.drain()
        self.supersede()
        self.gh.issues[13] = issue(13)
        self.gh.comments[13] = [card()]
        self.tg.fail_send = bridge.RemoteError(429, retry_after=75)
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.advance()
        self.assertEqual(len(self.sends()), 1)
        self.restart()
        self.advance(74)
        self.assertEqual(len(self.sends()), 1)
        self.advance(1)
        self.assertEqual(len(self.sends()), 3)
        self.assertEqual(len(self.markers()), 1)
        self.assertEqual(len(self.markers(13)), 1)

    def test_github_rate_limit_does_not_baseline_partial_results(self):
        self.gh.fail_list = bridge.RemoteError(403, retry_after=90)
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.drain()
        self.assertEqual(self.notifier.store.notification_schedule(self.notifier.scope), (0, self.now + 90))
        self.gh.fail_list = False
        self.restart()
        self.advance(89)
        self.assertEqual(self.notifier.store.notification_schedule(self.notifier.scope)[0], 0)
        self.advance(1)
        self.assertEqual(self.notifier.store.notification_schedule(self.notifier.scope)[0], 1)
        self.assertEqual(self.sends(), [])
        self.supersede()
        self.advance()
        self.assertEqual(len(self.sends()), 1)

    def test_digest_is_count_only_once_per_workspace_local_day(self):
        self.restart(TELEGRAM_DIGEST_TIME="09:00")
        self.drain()
        self.assertEqual(self.sends(), [])
        self.at("2026-01-05T08:00:00+00:00")
        self.assertEqual([p["text"] for p in self.sends()], ["Brain daily digest · 1 waiting"])
        button = self.tg.button("Open inbox")
        self.assertEqual(self.inbox.resolve(button, self.tg.message), {"view": "inbox", "page": 0})
        self.restart()
        self.at("2026-01-05T17:00:00+00:00")
        self.assertEqual(len(self.sends()), 1)
        self.at("2026-01-06T08:00:00+00:00")
        self.assertEqual(len(self.sends()), 2)
        self.assertEqual(self.markers(), [])

    def test_digest_moves_past_spring_gap_and_dedupes_fall_repeat(self):
        self.restart(TELEGRAM_ALERTS="off", TELEGRAM_DIGEST_TIME="02:30", TELEGRAM_DIGEST_TZ="Europe/Vienna")
        self.at("2026-03-29T00:59:00+00:00")
        self.assertEqual(self.sends(), [])
        self.at("2026-03-29T01:00:00+00:00")
        self.assertEqual(len(self.sends()), 1)
        self.at("2026-10-25T00:30:00+00:00")
        self.assertEqual(len(self.sends()), 2)
        self.restart()
        self.at("2026-10-25T01:30:00+00:00")
        self.assertEqual(len(self.sends()), 2)

    def test_digest_retries_a_rejected_rate_limited_send_once(self):
        self.restart(TELEGRAM_ALERTS="off", TELEGRAM_DIGEST_TIME="09:00")
        self.tg.fail_send = bridge.RemoteError(429, retry_after=40)
        with self.assertLogs(bridge.LOG, level="WARNING"):
            self.at("2026-01-05T08:00:00+00:00")
        self.restart()
        self.advance(39)
        self.assertEqual(len(self.sends()), 1)
        self.advance(1)
        self.assertEqual(len(self.sends()), 2)
        self.tg.button("Open inbox")
        self.advance()
        self.assertEqual(len(self.sends()), 2)

    def test_skip_empty_and_disabled_scans(self):
        self.restart(TELEGRAM_ALERTS="off")
        self.drain()
        self.assertEqual(self.gh.requests, [])
        self.gh.issues.clear()
        self.restart(TELEGRAM_DIGEST_TIME="09:00")
        self.at("2026-01-05T08:00:00+00:00")
        self.gh.issues[12] = issue()
        self.advance()
        self.assertEqual(self.sends(), [])
        self.at("2026-01-06T08:00:00+00:00")
        self.assertEqual(len(self.sends()), 1)

    def test_notification_settings_defaults_and_validation(self):
        mode, interval, digest_time, zone = bridge.notification_settings({})
        self.assertEqual((mode, interval, digest_time, zone.key), ("generic", 300, (9, 0), "Europe/Vienna"))
        self.assertEqual(bridge.notification_settings({"TELEGRAM_DIGEST_TIME": "off"})[2:], (None, None))
        for name, value in [("TELEGRAM_ALERTS", "yes"), ("TELEGRAM_POLL_SECONDS", "29"),
                            ("TELEGRAM_DIGEST_TIME", "24:00"), ("TELEGRAM_DIGEST_TZ", "invalid/zone")]:
            with self.subTest(name=name), self.assertRaises((ValueError, bridge.ZoneInfoNotFoundError)):
                bridge.notification_settings({name: value})


class WebhookTests(unittest.TestCase):
    def test_whoami_prints_only_pairing_ids_using_only_the_bot_token(self):
        code = "a-private-pairing-code"
        message = {"text": f"/start {code}", "from": {"id": 123, "first_name": "Not printed"},
                   "chat": {"id": 456, "type": "private"}}
        with patch.object(bridge, "Telegram") as telegram, \
                patch.dict(bridge.os.environ, {"TELEGRAM_BOT_TOKEN": "123:fake-token"}, clear=True), \
                patch("sys.argv", ["telegram_bridge.py", "--whoami", code]), redirect_stdout(io.StringIO()) as out:
            telegram.return_value.call.return_value = [
                {"message": {**message, "text": "/start"}},
                {"message": {**message, "chat": {"id": -100, "type": "group"}}},
                {"message": message},
            ]
            bridge.main()
        telegram.return_value.call.assert_called_once_with("getUpdates", timeout=0, allowed_updates=["message"])
        self.assertEqual(out.getvalue(), "TELEGRAM_USER_ID=123\nTELEGRAM_CHAT_ID=456\n")

    def test_pairing_fails_closed_when_more_than_one_chat_matches(self):
        telegram = Mock()
        telegram.call.return_value = [
            {"message": {"text": "/start test-code", "from": {"id": n}, "chat": {"id": n, "type": "private"}}}
            for n in (123, 456)
        ]
        with self.assertRaisesRegex(ValueError, "exactly one chat must match"):
            bridge.private_chat_ids(telegram, "test-code")

    def test_http_path_secret_and_payload_limits(self):
        inbox = Mock()
        inbox.receive.return_value = 200
        with HTTPServer(("127.0.0.1", 0), bridge.handler_for(inbox, b"test-secret")) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()

            def send(body, secret=None, path="/telegram", method="POST"):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                headers = {"X-Telegram-Bot-Api-Secret-Token": secret} if secret is not None else {}
                try:
                    conn.request(method, path, body=body, headers=headers)
                    return conn.getresponse().status
                finally:
                    conn.close()

            try:
                self.assertEqual(send(None, path="/healthz", method="GET"), 200)
                self.assertEqual(send(None, method="GET"), 404)
                self.assertEqual(send(b"{}", path="/wrong"), 404)
                self.assertEqual(send(b"{}", path="/cos/reply"), 404)
                self.assertEqual(send(b"{}"), 403)
                self.assertEqual(send(b"{}", "wrong"), 403)
                self.assertEqual(send(b"bad json", "test-secret"), 400)
                self.assertEqual(send(b"x" * (bridge.MAX_UPDATE_BYTES + 1), "test-secret"), 413)
                inbox.receive.assert_not_called()
                self.assertEqual(send(b'{"update_id": 1}', "test-secret"), 200)
                inbox.receive.assert_called_once_with({"update_id": 1})
            finally:
                server.shutdown()
                thread.join()

    def test_private_reply_post_requires_independent_bearer_and_bounded_json(self):
        inbox = Mock()
        inbox.receive_relay_reply.return_value = 202
        relay = SimpleNamespace(reply_auth=b"Bearer " + b"r" * 32)
        with HTTPServer(("127.0.0.1", 0), bridge.handler_for(inbox, b"webhook", relay)) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()

            def post(path, body, headers, read_body=False):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                try:
                    conn.request("POST", path, body, headers)
                    response = conn.getresponse()
                    return (response.status, response.read()) if read_body else response.status
                finally:
                    conn.close()

            try:
                auth = {"Authorization": "Bearer " + "r" * 32}
                self.assertEqual(post("/cos/reply", b"{}", {"X-Telegram-Bot-Api-Secret-Token": "webhook"}), 403)
                self.assertEqual(post("/telegram", b"{}", auth), 403)
                self.assertEqual(post("/cos/reply", b"bad json", auth), 400)
                self.assertEqual(post("/cos/reply", b"x" * (bridge.MAX_UPDATE_BYTES + 1), auth), 413)
                self.assertEqual(post("/cos/reply", b'{"relay_id":"test","text":"reply"}', auth), 202)
                inbox.receive_relay_reply.assert_called_once_with({"relay_id": "test", "text": "reply"})
                inbox.receive.assert_not_called()
                inbox.receive_relay_reply.return_value = 422
                self.assertEqual(post("/cos/reply", b"{}", auth, read_body=True),
                                 (422, b"Reply text is too long; use at most 1800 characters."))
            finally:
                server.shutdown()
                thread.join()
