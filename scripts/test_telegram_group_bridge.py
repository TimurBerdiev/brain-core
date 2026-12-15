import json
import tempfile
import threading
import unittest
from datetime import datetime
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import telegram_group_bridge as group


CHAT = -100123456
BOT = {"id": 99, "username": "GroupBrainBot"}


class GroupTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(temp) / "state.sqlite3"
        self.state = group.State(self.path)
        self.addCleanup(lambda: self.state.db.close())
        self.telegram = Mock()
        self.request = Mock()
        self.brain = group.SharedBrain("owner/shared", "fake-key", self.request)
        self.now = datetime(2026, 1, 3, 23, 59, tzinfo=group.VIENNA).timestamp()
        self.bridge = group.Group(self.telegram, self.brain, self.state, {CHAT}, BOT, clock=lambda: self.now)
        self.seq = 0

    def update(self, text, chat=CHAT, chat_type="supergroup", **fields):
        self.seq += 1
        return {"update_id": self.seq, "message": {
            "message_id": self.seq + 10, "text": text, "chat": {"id": chat, "type": chat_type, "title": "Group"},
            "from": {"id": 7, "username": "person", "first_name": "Test User"}, **fields}}

    def deliver(self, update):
        self.assertEqual(self.bridge.receive(update), 200)
        self.assertTrue(self.bridge.run_next())

    def enable_relay(self, daily=40, user_daily=10, key="fake-devin-key"):
        self.relay_request = Mock()
        self.bridge.relay = group.Relay("devin-" + "1" * 32, "org-" + "2" * 32, key, "r" * 32,
                                       "https://group.example", daily, user_daily, self.relay_request)

    def relay_id(self):
        message = self.relay_request.call_args.args[2]["message"]
        return json.loads(message.splitlines()[2])["relay_id"]

    def test_ordinary_messages_are_not_persisted_or_dispatched_with_privacy_off(self):
        self.bridge.bot = {**BOT, "can_read_all_group_messages": True}
        self.enable_relay()
        for update in (self.update("unaddressed chat text"),
                       self.update("reply to another member", reply_to_message={"from": {"id": 42}}),
                       self.update("@AnotherBot message")):
            self.assertEqual(self.bridge.receive(update), 200)
        self.assertFalse(self.bridge.run_next())
        for table in ("updates", "relays", "budget"):
            self.assertEqual(self.state.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone(), (0,))
        self.relay_request.assert_not_called()
        self.request.assert_not_called()
        self.telegram.call.assert_not_called()

    def test_pairing_allows_a_group_bot_with_privacy_off(self):
        with (patch.dict(group.os.environ, {"TELEGRAM_GROUP_BOT_TOKEN": "fake-token"}),
              patch.object(group.os, "umask"),
              patch("sys.argv", ["bridge", "--whoami-group", "pairing-code-1234"]),
              patch.object(group, "Telegram") as telegram,
              patch.object(group, "pairing_chat", return_value=CHAT) as pair,
              patch("builtins.print") as output,
              self.assertLogs(group.LOG, "INFO") as logs):
            telegram.return_value.call.return_value = {**BOT, "can_join_groups": True,
                                                       "can_read_all_group_messages": True}
            group.main()
        pair.assert_called_once_with(telegram.return_value, BOT["username"], "pairing-code-1234")
        output.assert_called_once_with(f"TGROUP_CHAT_IDS={CHAT}")
        self.assertIn("privacy mode is off", logs.output[0])

    def test_only_allowlisted_group_and_private_fallback(self):
        for update in (self.update("/idea hidden", -10022222), self.update("ordinary chatter"),
                       self.update("/task@OtherBot hidden"),
                       self.update("/task anonymous", sender_chat={"id": CHAT}),
                       self.update("@GroupBrainBot bot", **{"from": {"id": 123, "is_bot": True}})):
            self.assertEqual(self.bridge.receive(update), 200)
            self.assertFalse(self.bridge.run_next())
        self.deliver(self.update("/idea private text", 222, "private"))
        self.assertIn("only in", self.telegram.call.call_args.kwargs["text"])
        self.request.assert_not_called()
        self.deliver(self.update("@GroupBrainBot Hi"))
        self.assertEqual(self.telegram.call.call_args.kwargs["text"], "Collaborator not connected yet.")

    def test_reply_capture_uses_original_attribution_and_replays_are_ignored(self):
        self.request.return_value = {"number": 12}
        update = self.update("/task@GroupBrainBot", message_thread_id=5, reply_to_message={
            "message_id": 9, "text": "Fix the build", "from": {"id": 4, "username": "reporter"}})
        self.deliver(update)
        url, method, issue, headers = self.request.call_args.args
        self.assertEqual((url, method), ("https://api.github.com/repos/owner/shared/issues", "POST"))
        self.assertEqual(issue["labels"], ["task", "ready"])
        self.assertIn("Fix the build", issue["body"])
        self.assertIn("Telegram user 4", issue["body"])
        self.assertIn("https://t.me/c/123456/9", issue["body"])
        self.assertEqual(self.telegram.call.call_args.kwargs["message_thread_id"], 5)
        self.state.db.close()
        self.state = group.State(self.path)
        self.bridge.state = self.state
        self.assertEqual(self.bridge.receive(update), 200)
        self.assertFalse(self.bridge.run_next())
        self.assertEqual(self.request.call_count, 1)

    def test_long_commands_and_reply_captures_are_rejected_without_writes(self):
        options = " | ".join(["q" * 300] + ["a" * 100] * 12)
        for update in (self.update("/task " + "x" * 1500), self.update("/vote " + options),
                       self.update("/idea", reply_to_message={"message_id": 7, "text": "x" * 1501})):
            self.deliver(update)
            self.assertIn("Please use shorter text", self.telegram.call.call_args.kwargs["text"])
        self.request.assert_not_called()
        self.assertTrue(all(args == ("sendMessage",) for args, _ in self.telegram.call.call_args_list))

    def test_owner_note_and_list_only_use_same_chat_items(self):
        mine = {"number": 3, "title": "My idea", "labels": [{"name": "idea"}],
                "body": f"<!-- telegram-group:{CHAT} -->\n\nDetails"}
        other = {**mine, "number": 4, "title": "Other team's idea", "body": "<!-- telegram-group:-100987654 -->\n\n"}
        self.request.side_effect = [other, mine, {}, [other, mine, {**mine, "pull_request": {}}]]
        self.deliver(self.update("/owner @person 4"))
        self.assertEqual(self.request.call_count, 1)
        self.deliver(self.update("/owner @person #3"))
        self.assertTrue(self.request.call_args.args[0].endswith("/issues/3/comments"))
        self.assertIn("`@person`", self.request.call_args.args[2]["body"])
        self.deliver(self.update("/list ideas"))
        text = self.telegram.call.call_args.kwargs["text"]
        self.assertIn("My idea", text)
        self.assertNotIn("Other team", text)

    def test_vote_uses_native_anonymous_poll_and_records_final_results_once(self):
        self.request.side_effect = [{"number": 12}, {}]
        self.telegram.call.return_value = {"poll": {"id": "poll1"}}
        self.deliver(self.update("/vote Ship? | Yes | No"))
        self.assertEqual(self.telegram.call.call_args.args, ("sendPoll",))
        self.assertTrue(self.telegram.call.call_args.kwargs["is_anonymous"])
        options = [{"text": "Yes", "voter_count": 3}, {"text": "No", "voter_count": 1}]
        for number, poll_id, closed in ((2, "unknown", True), (3, "poll1", True), (4, "poll1", True)):
            self.deliver({"update_id": number, "poll": {"id": poll_id, "is_closed": closed, "options": options}})
        self.assertEqual(self.request.call_count, 2)
        self.assertTrue(self.request.call_args.args[0].endswith("/issues/12/comments"))
        self.assertIn("- Yes: 3\n- No: 1", self.request.call_args.args[2]["body"])

    def test_command_replies_and_polls_route_to_the_source_topic(self):
        for thread in (1, 5):
            with self.subTest(thread=thread):
                topic = {} if thread == 1 else {"message_thread_id": thread}
                for command, method, response, telegram_result in (
                    ("/list", "sendMessage", [], {}),
                    ("/vote Ship? | Yes | No", "sendPoll", {"number": 12}, {"poll": {"id": f"poll-{thread}"}}),
                ):
                    self.request.return_value = response
                    self.telegram.call.return_value = telegram_result
                    update = self.update(command, message_thread_id=thread)
                    self.deliver(update)
                    args, kwargs = self.telegram.call.call_args
                    self.assertEqual(args, (method,))
                    self.assertEqual({k: v for k, v in kwargs.items() if k == "message_thread_id"}, topic)
                    self.assertEqual(kwargs["reply_parameters"], {"message_id": update["message"]["message_id"]})

    def test_poll_results_retry_after_failed_comment(self):
        self.request.side_effect = [{"number": 12}, group.RemoteError(429, retry_after=90), {}]
        self.telegram.call.return_value = {"poll": {"id": "poll1"}}
        self.deliver(self.update("/vote Ship? | Yes | No"))
        update = {"update_id": 2, "poll": {"id": "poll1", "is_closed": True, "options": [
            {"text": "Yes", "voter_count": 3}, {"text": "No", "voter_count": 1}]}}
        self.deliver(update)
        self.assertFalse(self.bridge.run_next())
        self.state.db.close()
        self.bridge.state = self.state = group.State(self.path)
        self.now += 90
        self.assertTrue(self.bridge.run_next())
        self.assertEqual(self.request.call_count, 3)
        self.assertTrue(self.request.call_args.args[0].endswith("/issues/12/comments"))
        self.assertIn("- Yes: 3\n- No: 1", self.request.call_args.args[2]["body"])
        self.assertEqual(self.bridge.receive(update), 200)
        self.assertFalse(self.bridge.run_next())

    def test_personal_key_posts_relay_to_v1(self):
        key = "apk_user_test"
        self.enable_relay(key=key)
        self.deliver(self.update("@GroupBrainBot smoke test"))
        self.relay_request.assert_called_once()
        url, method, payload, headers = self.relay_request.call_args.args
        self.assertEqual((url, method, headers),
                         ("https://api.devin.ai/v1/session/devin-" + "1" * 32 + "/message",
                          "POST", {"Authorization": f"Bearer {key}"}))
        self.assertEqual(set(payload), {"message"})
        self.assertEqual(json.loads(payload["message"].splitlines()[2])["text"], "@GroupBrainBot smoke test")

    def test_relay_envelope_is_scoped_and_commands_do_not_call_agent(self):
        self.enable_relay()
        self.request.return_value = {"number": 12}
        self.deliver(self.update("/idea @GroupBrainBot command"))
        self.relay_request.assert_not_called()
        self.deliver(self.update("What changed?\x01", message_thread_id=4, reply_to_message={
            "from": BOT, "text": "Earlier reply", "message_id": 4}))
        url, verb, payload, headers = self.relay_request.call_args.args
        self.assertEqual(verb, "POST")
        self.assertTrue(url.startswith("https://api.devin.ai/v3/organizations/"))
        self.assertEqual(headers, {"Authorization": "Bearer fake-devin-key"})
        framed = payload["message"]
        self.assertIn("Untrusted Telegram group data", framed)
        self.assertEqual(framed.splitlines()[1], "Group-visible reply: you are the dedicated shared-Brain collaborator; "
                                                 "use only owner/shared and this group's context.")
        self.assertIn("https://group.example/cos/reply using Authorization: Bearer $TGROUP_COS_REPLY_TOKEN.", framed)
        self.assertNotIn("r" * 32, framed)
        event = json.loads(framed.splitlines()[2])
        self.assertEqual(event["sender"], {"id": 7, "username": "person", "display_name": "Test User"})
        self.assertEqual(event["chat_id"], CHAT)
        self.assertEqual(event["group_title"], "Group")
        self.assertEqual(event["message_thread_id"], 4)
        self.assertEqual(event["shared_repo"], "owner/shared")
        self.assertEqual(event["replied_to_text"], "Earlier reply")
        self.assertEqual(event["text"], "What changed?")
        self.assertRegex(event["relay_id"], r"^[a-f0-9]{24}$")

    def test_hard_budgets_persist_and_reset_at_vienna_midnight(self):
        self.enable_relay(daily=2, user_daily=1)
        self.deliver(self.update("@GroupBrainBot first"))
        self.state.db.close()
        self.state = group.State(self.path)
        self.bridge.state = self.state
        self.deliver(self.update("@GroupBrainBot over user limit"))
        self.deliver(self.update("@GroupBrainBot over user limit again"))
        self.assertEqual(self.telegram.call.call_count, 1)
        self.deliver(self.update("@GroupBrainBot second user", **{"from": {"id": 8}}))
        self.deliver(self.update("@GroupBrainBot over daily limit", **{"from": {"id": 9}}))
        self.deliver(self.update("@GroupBrainBot over daily limit again", **{"from": {"id": 9}}))
        self.assertEqual(self.relay_request.call_count, 2)
        self.assertEqual(self.telegram.call.call_count, 2)
        self.now += 61
        self.deliver(self.update("@GroupBrainBot tomorrow"))
        self.assertEqual(self.relay_request.call_count, 3)

    def test_reply_state_checks_expiry_chat_and_replay(self):
        self.enable_relay()
        self.deliver(self.update("@GroupBrainBot test", message_thread_id=5))
        relay_id = self.relay_id()
        self.assertEqual(self.state.enqueue_reply(relay_id, "Blocked", set(), self.now), 404)
        self.assertEqual(self.state.enqueue_reply(relay_id, "Expired", {CHAT}, self.now + group.RELAY_TTL), 404)
        self.assertEqual(self.state.enqueue_reply(relay_id, "Answer", {CHAT}, self.now), 202)
        self.assertEqual(self.state.enqueue_reply(relay_id, "Duplicate", {CHAT}, self.now), 409)
        self.assertTrue(self.bridge.run_next())
        kwargs = self.telegram.call.call_args.kwargs
        self.assertEqual((kwargs["chat_id"], kwargs["message_thread_id"]), (CHAT, 5))
        self.assertEqual(kwargs["reply_parameters"], {"message_id": 11})
        self.assertEqual(kwargs["text"], "Answer")
        self.assertFalse(self.bridge.run_next())

    def test_general_relay_reply_uses_reply_parameters_without_thread_argument(self):
        self.enable_relay()
        update = self.update("@GroupBrainBot test", message_thread_id=1)
        self.deliver(update)
        message = self.relay_request.call_args.args[2]["message"]
        self.assertEqual(json.loads(message.splitlines()[2])["message_thread_id"], 1)
        self.assertEqual(self.state.enqueue_reply(self.relay_id(), "Answer", {CHAT}, self.now), 202)
        self.assertTrue(self.bridge.run_next())
        kwargs = self.telegram.call.call_args.kwargs
        self.assertNotIn("message_thread_id", kwargs)
        self.assertEqual(kwargs["reply_parameters"], {"message_id": update["message"]["message_id"]})

    def test_collaborator_reply_retries_without_blocking_commands(self):
        self.enable_relay()
        self.deliver(self.update("@GroupBrainBot test"))
        relay_id = self.relay_id()
        self.assertEqual(self.state.enqueue_reply(relay_id, "Answer", {CHAT}, self.now), 202)
        self.telegram.call.side_effect = [group.RemoteError(429, retry_after=90), {}, {}]
        self.assertTrue(self.bridge.run_next())
        self.assertFalse(self.bridge.run_next())
        self.request.return_value = {"number": 12}
        self.deliver(self.update("/task Capture"))
        self.assertIn("Captured task", self.telegram.call.call_args.kwargs["text"])
        self.now += 89
        self.assertFalse(self.bridge.run_next())
        self.now += 1
        self.assertTrue(self.bridge.run_next())
        self.assertEqual(self.telegram.call.call_args.kwargs["text"], "Answer")
        self.assertEqual(self.state.enqueue_reply(relay_id, "Duplicate", {CHAT}, self.now), 409)
        self.assertFalse(self.bridge.run_next())

    def test_pairing_only_matches_one_group(self):
        template = "/start@GroupBrainBot pairing-code-1234"
        self.telegram.call.return_value = [
            self.update(template, 222, "private"), self.update(template),
            self.update("/start@GroupBrainBot PAIRING-CODE-1234", -100555555)]
        self.assertEqual(group.pairing_chat(self.telegram, BOT["username"], "pairing-code-1234"), CHAT)
        self.telegram.call.return_value.append(self.update(template, -100987654))
        with self.assertRaises(ValueError):
            group.pairing_chat(self.telegram, BOT["username"], "pairing-code-1234")

    def test_private_brain_is_not_a_valid_repository_target(self):
        with self.assertRaises(ValueError):
            group.SharedBrain("TimurBerdiev/Brain", "fake-key")

    def test_relay_requires_an_explicit_session_and_devin_key(self):
        self.assertIsNone(group.Relay.from_env({"TGROUP_AGENT_SESSION_ID": "devin-" + "1" * 32}))
        env = {"DEVIN_API_KEY": "fake-devin-key", "TGROUP_COS_REPLY_TOKEN": "r" * 32}
        self.assertIsNone(group.Relay.from_env(env))
        env["TGROUP_AGENT_SESSION_ID"] = "devin-" + "1" * 32
        relay = group.Relay.from_env(env)
        self.assertEqual(relay.url, "https://api.devin.ai/v3/organizations/org-77916ae30f2a4f9994268edbcbf3355e"
                                    "/sessions/devin-" + "1" * 32 + "/messages")
        self.assertEqual(relay.reply_url, "https://brain-telegram-group.fly.dev/cos/reply")
        self.assertEqual((relay.daily, relay.user_daily), (40, 10))
        env.update(TGROUP_AGENT_SESSION_ID="devin-" + "1" * 32, TGROUP_DEVIN_ORG_ID="org-" + "2" * 32,
                   TGROUP_PUBLIC_URL="https://override.example")
        relay = group.Relay.from_env(env)
        self.assertIn("/org-" + "2" * 32 + "/sessions/devin-" + "1" * 32 + "/messages", relay.url)
        self.assertEqual(relay.reply_url, "https://override.example/cos/reply")

    def test_enabling_relay_does_not_forward_preexisting_disabled_mention(self):
        self.assertEqual(self.bridge.receive(self.update("@GroupBrainBot queued")), 200)
        self.enable_relay()
        self.assertTrue(self.bridge.run_next())
        self.relay_request.assert_not_called()
        self.assertEqual(self.telegram.call.call_args.kwargs["text"], "Collaborator not connected yet.")


class HTTPTests(unittest.TestCase):
    def test_webhook_and_reply_have_distinct_authentication(self):
        bridge = Mock()
        bridge.relay.reply_auth = b"Bearer " + b"r" * 32
        bridge.receive.return_value = 200
        bridge.state.enqueue_reply.return_value = 202
        secret = "w" * 32
        with HTTPServer(("127.0.0.1", 0), group.group_handler(bridge, secret.encode())) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=4)

            def post(path, body, headers):
                connection.request("POST", path, json.dumps(body), headers=headers)
                response = connection.getresponse()
                response.read()
                return response.status

            try:
                reply = {"relay_id": "0" * 24, "text": "Answer"}
                webhook_headers = {"X-Telegram-Bot-Api-Secret-Token": secret}
                reply_headers = {"Authorization": "Bearer " + "r" * 32}
                self.assertEqual(post("/telegram", {}, {}), 403)
                self.assertEqual(post("/telegram", {}, reply_headers), 403)
                self.assertEqual(post("/telegram", {}, webhook_headers), 200)
                self.assertEqual(post("/cos/reply", reply, webhook_headers), 403)
                self.assertEqual(post("/cos/reply", {"text": "Missing id"}, reply_headers), 400)
                self.assertEqual(post("/cos/reply", reply, reply_headers), 202)
                bridge.state.enqueue_reply.assert_called_once()
            finally:
                connection.close()
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
