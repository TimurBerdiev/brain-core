#!/usr/bin/env python3
"""Run one Brain decision card round trip in a dedicated Rex block."""

import argparse
import base64
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import slack_bridge
import task

APP = "brain-rex"
QUESTION = "Should the Rex demo record approval?"
OUTCOMES = {"Yes": "Approval recorded", "No": "Approval declined"}


def report(state, message="", *, kind=""):
    fields = [f"state={state}", f"app={APP}"]
    if kind:
        fields.append(f"kind={kind}")
    if message:
        fields.append("msg=" + base64.b64encode(message.encode()).decode())
    print("\x1b]7501;" + ":".join(fields) + "\x1b\\", end="", flush=True)


def demo_pane(ref):
    print(f"Brain task {ref}", flush=True)
    report("blocked", QUESTION, kind="question")
    choice = input(f"{QUESTION} (Yes / No) ").strip()
    if choice not in OUTCOMES:
        report("error", "Expected Yes or No")
        return 1
    print(OUTCOMES[choice], flush=True)
    report("done", OUTCOMES[choice])
    return 0


class Rex:
    def __init__(self, session):
        self.session = session

    def call(self, *args):
        return subprocess.run(
            ["rex", *args], check=True,
            capture_output=True, text=True, timeout=15,
        ).stdout

    def start(self, ref):
        result = self.call(
            "run", "-s", self.session, "--json", "--keep-open", "--shell=none", "--",
            sys.executable, str(Path(__file__).resolve()), "_pane", ref,
        )
        block, = json.loads(result)["block_ids"]
        if not isinstance(block, str) or not re.fullmatch(r"block:[a-zA-Z0-9-]+", block):
            raise RuntimeError("Rex did not return a block ID")
        return block

    def status(self, block):
        result = self.call("block", "call", "-s", self.session, "-b", block, "program_status")
        records = json.loads(result)["records"]
        return next((r for r in records if r.get("app") == APP), {})

    def send(self, block, choice):
        self.call("send", "-s", self.session, "-b", block, "--submit", choice)


def wait_for(probe, deadline):
    while time.monotonic() < deadline:
        result = probe()
        if result:
            return result
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    raise TimeoutError("Rex decision round trip timed out")


def ready_task(issue):
    return (issue["state"] == "open" and "pull_request" not in issue
            and task.mine(issue) and task.agent(issue) == "dev"
            and task.status(issue, {}) == "ready"
            and not ({label for label in task.labels(issue) if label.startswith("worker:")}
                     - {"worker:rex"}))


def answer(ref, card_id, question, authors):
    if not ready_task(task.iapi(ref)):
        return None
    decisions = []
    for comment in reversed(slack_bridge.issue_comments(ref)):
        body = comment.get("body") or ""
        kind = slack_bridge.comment_kind(body)
        if kind == "log":
            continue
        decisions.append((kind, comment))
        if len(decisions) == 2:
            break
    if [kind for kind, _ in decisions] != ["answer", "card"] or decisions[1][1]["id"] != card_id:
        return None
    _, comment = decisions[0]
    author = (comment.get("user") or {}).get("login", "").lower()
    lines = comment["body"].lstrip().splitlines()
    if author not in authors or lines[:3] != [slack_bridge.ANSWER, slack_bridge.ANSWER_CHOICE, f"> {question}"]:
        return None
    selected = next((line.strip() for line in lines[3:] if line.strip()), None)
    return {"**Yes**": "Yes", "**No**": "No"}.get(selected)


def require_claim(ref, who):
    claims = task.claims()
    if not task.active_claim(ref, claims) or claims[ref][2] != who:
        raise RuntimeError("Brain claim is no longer current")


def run_demo(ref, rex, timeout, authors):
    issue = task.iapi(ref)
    if not ready_task(issue):
        raise RuntimeError("Choose an open, ready developer task owned by this workspace")
    who = task.default_who()
    task.assignment_guard(ref, who, issue)
    error = task.try_claim(ref, who)
    if error:
        raise RuntimeError(error)
    deadline = time.monotonic() + timeout
    block = None
    try:
        if not ready_task(task.iapi(ref)):
            raise RuntimeError("Brain task changed during claim")
        block = rex.start(task.ref(ref))
        print(f"Rex block: {block}", flush=True)

        def blocked():
            status = rex.status(block)
            if status.get("state") in ("done", "error"):
                raise RuntimeError("Rex demo pane finished before a decision was sent")
            if (status.get("state"), status.get("kind"), status.get("msg")) == ("blocked", "question", QUESTION):
                return status["msg"]
            return None

        question = wait_for(blocked, deadline)
        question = f"{question} (run {block[-12:]})"
        card = (f"### {question}\nOptions: Yes | No\n"
                "Recommend: Yes, to try the round trip\n\n"
                "- This records your choice in the task log. It doesn't change anything outside the demo.")
        question, card = task.validate_card(card)
        require_claim(ref, who)
        if not ready_task(task.iapi(ref)):
            raise RuntimeError("Brain task is no longer ready for the card")
        card_id = task.iapi(ref, "/comments", "POST", {"body": f"{task.CARD}\n{card}"})["id"]
        issue = task.iapi(ref)
        if not ready_task(issue):
            raise RuntimeError("Brain task changed while posting the card")
        task.set_status(issue, "input-needed", waiting_on=question)
        task.sync_slack_todo(ref)

        def waiting_for_answer():
            if not blocked():
                raise RuntimeError("Rex demo pane is no longer waiting for this decision")
            return answer(ref, card_id, question, authors)

        choice = wait_for(waiting_for_answer, deadline)
        require_claim(ref, who)
        if not blocked():
            raise RuntimeError("Rex demo pane is no longer waiting for this decision")
        rex.send(block, choice)

        def outcome():
            status = rex.status(block)
            if status.get("state") == "error":
                raise RuntimeError("Rex demo pane reported an error")
            if status.get("state") == "done":
                if status.get("msg") != OUTCOMES[choice]:
                    raise RuntimeError("Rex demo pane reported an unexpected outcome")
                return status["msg"]
            return None

        result = wait_for(outcome, deadline)
        task.iapi(ref, "/comments", "POST", {"body": f"Rex demo: **{choice}** — {result}."})
        print(f"Rex demo: {result}")
    except (Exception, SystemExit, KeyboardInterrupt):
        if block:
            try:
                task.iapi(ref, "/comments", "POST", {"body": (
                    "Rex demo stopped before confirming the round trip. "
                    f"Check Rex block `{block}` before retrying."
                )})
            except (Exception, SystemExit) as error:
                print(f"Could not log Rex demo failure: {error}", file=sys.stderr)
        raise
    finally:
        # Release only this lease; leave the current issue status and card intact.
        tip = task.claims().get(ref)
        if tip and tip[1:3] == ("claim", who) and not task.push_state(ref, "release", who, tip[0]):
            print("Rex demo claim moved; check task.sh list", file=sys.stderr)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "_pane":
        return demo_pane(sys.argv[2])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("issue", type=task.parse_ref)
    parser.add_argument("--session", required=True, help="existing Rex session ID or label")
    parser.add_argument("--timeout", type=int, default=600, help="seconds to wait (1–3600; default 600)")
    parser.add_argument("--answer-author", action="append", default=[],
                        help="extra trusted GitHub login that writes bridge answers (repeatable)")
    args = parser.parse_args()
    if not 1 <= args.timeout <= 3600:
        parser.error("--timeout must be between 1 and 3600 seconds")
    authors = {login.lower() for login in args.answer_author}
    if owner := task.me():
        authors.add(owner)
    if not authors:
        parser.error("configure the Brain owner in workspace.yaml or sign in with gh")
    try:
        run_demo(args.issue, Rex(args.session), args.timeout, authors)
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"brain-rex: {error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
