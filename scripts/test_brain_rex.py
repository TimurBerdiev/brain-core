"""Offline Brain issue → Rex block → Brain decision → Rex result."""

import base64
import contextlib
import importlib
import io
import json
import re
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import slack_bridge
import task

brain_rex = importlib.import_module("brain-rex")
BLOCK = "block:01a10e00-729d-7c38-90f7-d6568611b1c4"


class BrainRexTests(unittest.TestCase):
    def test_round_trip(self):
        for choice, expected in (("Yes", "Approval recorded"), ("No", "Approval declined")):
            with self.subTest(choice=choice):
                self.round_trip(choice, expected)

    def round_trip(self, choice, expected):
        comments = []
        labels = {"ready"}
        issue_body = "Goal: Try the Rex demo."
        lease = {}
        pane = None
        record = {}
        real_run = subprocess.run

        def fake_rex(args, **kwargs):
            nonlocal pane, record
            self.assertEqual(args[0], "rex")
            if args[1] == "run":
                self.assertEqual(args[2:8], ["-s", "demo", "--json", "--keep-open", "--shell=none", "--"])
                pane = args[8:]
                self.assertEqual(Path(pane[1]).name, "brain-rex.py")
                self.assertEqual(pane[2:], ["_pane", "#7"])
                record = {"app": "brain-rex", "state": "blocked", "kind": "question",
                          "msg": "Should the Rex demo record approval?"}
                result = {"block_ids": [BLOCK]}
            elif args[1] == "block":
                self.assertEqual(args[2:], ["call", "-s", "demo", "-b", BLOCK, "program_status"])
                result = {"records": [record]}
            else:
                self.assertEqual(args[1:], ["send", "-s", "demo", "-b", BLOCK, "--submit", choice])
                self.assertEqual(labels, {"ready"})
                output = real_run(pane, input=choice + "\n", **kwargs).stdout
                reports = re.findall(r"\x1b\]7501;([^\x1b]+)\x1b\\", output)
                decoded = []
                for packet in reports:
                    fields = dict(pair.split("=", 1) for pair in packet.split(":"))
                    fields["msg"] = base64.b64decode(fields["msg"]).decode()
                    decoded.append(fields)
                initial, record = decoded
                self.assertEqual(initial, {"app": "brain-rex", "state": "blocked", "kind": "question",
                                           "msg": "Should the Rex demo record approval?"})
                result = None
            return subprocess.CompletedProcess(args, 0, json.dumps(result))

        def github(ref, sub="", method="GET", data=None):
            nonlocal issue_body
            self.assertEqual(ref, 7)
            if sub == "/comments" and method == "POST":
                comment = {"id": len(comments) + 1, "body": data["body"], "user": {"login": "owner"}}
                comments.append(comment)
                if data["body"].startswith(task.CARD):
                    issue_body += "\nNext: Keep this concurrent edit."
                return comment
            if sub == "/labels" and method == "POST":
                labels.update(data["labels"])
            elif sub.startswith("/labels/") and method == "DELETE":
                labels.remove(sub.removeprefix("/labels/"))
            elif not sub and method == "PATCH":
                issue_body = data["body"]
            else:
                self.assertEqual((method, sub), ("GET", ""))
                return {"number": 7, "state": "open", "body": issue_body,
                        "labels": [{"name": name} for name in labels]}

        def owner_answers(_):
            self.assertEqual(labels, {"input-needed"})
            self.assertEqual(lease[7][1], "claim")
            self.assertIn("Next: Keep this concurrent edit.", issue_body)
            card = slack_bridge.current_card(github(7), comments)
            self.assertEqual(card["options"], ["Yes", "No"])
            self.assertEqual(task.field(github(7), "Waiting on"), card["question"])
            card_id = comments[-1]["id"]
            task.set_status(github(7), "ready")
            comments.append({"user": {"login": "owner"}, "body": slack_bridge.format_reply_comment(
                "answer", f"{brain_rex.QUESTION} (run {'0' * 12})", "Yes", "",
            )})
            self.assertIsNone(brain_rex.answer(7, card_id, card["question"], {"owner"}))
            comments[-1]["body"] = slack_bridge.format_reply_comment(
                "answer", brain_rex.QUESTION, "Yes", "",
            )
            self.assertIsNone(brain_rex.answer(7, card_id, card["question"], {"owner"}))
            comments.pop()
            github(7, "/comments", "POST", {"body": slack_bridge.format_reply_comment(
                "answer", card["question"], choice, "This note stays on GitHub.",
            )})

        def update_lease(ref, verb, who, parent):
            self.assertEqual(parent, lease.get(ref, (None,))[0])
            lease[ref] = (verb + "-tip", verb, who, 0)
            return True

        with (patch.object(brain_rex.subprocess, "run", side_effect=fake_rex),
              patch.object(task, "iapi", side_effect=github),
              patch.object(task, "claims", return_value=lease),
              patch.object(task, "push_state", side_effect=update_lease),
              patch.object(task, "status_label", side_effect=lambda _, status: status),
              patch.object(task, "sync_slack_todo", side_effect=owner_answers),
              patch.object(slack_bridge, "issue_comments", return_value=comments),
              contextlib.redirect_stdout(io.StringIO())):
            brain_rex.run_demo(7, brain_rex.Rex("demo"), 10, {"owner"})

        self.assertEqual(comments[-1]["body"], f"Rex demo: **{choice}** — {expected}.")
        self.assertEqual(lease[7][1], "release")
        self.assertEqual(labels, {"ready"})

    def test_requires_current_card_and_trusted_button_answer(self):
        question = brain_rex.QUESTION
        card = {"id": 15, "body": f"<!-- card -->\n### {question}"}
        answer = {"body": f"<!-- answer -->\n<!-- choice -->\n> {question}\n\n**Yes**", "user": {"login": "owner"}}
        note = {"body": f"<!-- answer -->\n> {question}\n\n**Yes**", "user": {"login": "owner"}}
        issue = {"state": "open", "labels": [{"name": "ready"}]}
        with (patch.object(task, "iapi", return_value=issue),
              patch.object(slack_bridge, "issue_comments") as comments):
            comments.return_value = [card, answer]
            self.assertEqual(brain_rex.answer(7, 15, question, {"owner"}), "Yes")
            for messages in (
                [card],
                [answer, card],
                [{"id": 16, "body": card["body"]}, answer],
                [card, {**answer, "user": {"login": "other"}}],
                [card, note],
                [card, {**note, "body": f"{note['body']}\n\n<!-- choice -->"}],
                [card, {**answer, "body": f"<!-- answer -->\n> {question}\n\nFree-form note\n**Yes**"}],
                [card, answer, {"body": "<!-- question -->\nCould we wait?"}],
            ):
                with self.subTest(messages=messages):
                    comments.return_value = messages
                    self.assertIsNone(brain_rex.answer(7, 15, question, {"owner"}))
