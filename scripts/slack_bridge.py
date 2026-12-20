#!/usr/bin/env python3
"""Slack interface for Brain Core: keep GitHub Issues as the source of truth while
using a Slack channel (e.g. #brain) for task creation, thread progress, native
Block Kit decision cards, and writing answers back to GitHub so agents resume.

Uses `scripts/task.py` and `gh api` (REST); no server or extra dependencies.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import task  # noqa: E402

ANSWER = "<!-- answer -->"
ANSWER_CHOICE = "<!-- choice -->"
QUESTION = "<!-- question -->"
SLACK_THREAD_RE = re.compile(r"<!--\s*slack-thread:\s*channel=([^\s>]+)\s+ts=([^\s>]+)\s*-->")
SLACK_CARD_RE = re.compile(r"<!--\s*slack-card:\s*channel=([^\s>]+)\s+ts=([^\s>]+)\s*-->")
SLACK_REPLY_RE = re.compile(r"<!--\s*slack-reply:\s*ts=([^\s>]+)\s*-->")
SLACK_PRIORITY_RE = re.compile(r"(?m)^<!-- slack-priority: p([123]) ([^\n]+) -->$")
SLACK_REMINDER_RE = re.compile(
    r"<!--\s*slack-reminder:\s*user=([^\s>]+)\s+id=([^\s>]+)\s+hash=([0-9a-f]+)\s*-->"
)
_ISSUE_URL_REPO_RE = re.compile(r"^https?://[^/]+/([^/]+/[^/]+)/issues/(\d+)$")
HEADER_MAX = 150
SECTION_MAX = 3000
REMINDER_MAX = 500

MILESTONE_EVENTS = frozenset({"claimed", "blocked", "decision_answered", "priority_changed", "completed", "dropped"})
ROUTINE_EVENTS = frozenset({"created", "log", "status"})
ALL_EVENTS = MILESTONE_EVENTS | ROUTINE_EVENTS
PRIORITY_LABELS = {"p1", "p2", "p3"}
SLACK_PRIORITY_PENDING = "slack:priority-pending"

_YES_WORDS = ("yes", "approve", "approved", "lgtm", "ship it")
_NO_WORDS = ("no", "reject", "rejected", "decline", "declined")


def slack_thread_marker(channel, thread_ts):
    return f"<!-- slack-thread: channel={channel} ts={thread_ts} -->"


def slack_card_marker(channel, card_ts):
    return f"<!-- slack-card: channel={channel} ts={card_ts} -->"


def slack_reply_marker(reply_ts):
    return f"<!-- slack-reply: ts={reply_ts} -->"


def slack_reminder_marker(user_id, reminder_id, text_hash):
    return f"<!-- slack-reminder: user={user_id} id={reminder_id} hash={text_hash} -->"


def extract_slack_reminders(body):
    """Return {slack_user_id: (reminder_id, text_hash)} for all per-user reminder markers in an issue body."""
    out = {}
    for m in SLACK_REMINDER_RE.finditer(body or ""):
        out[m.group(1)] = (m.group(2), m.group(3))
    return out


def upsert_slack_reminder_marker(body, user_id, reminder_id, text_hash):
    """Insert or replace the durable per-user Slack reminder marker in a GitHub issue body."""
    marker = slack_reminder_marker(user_id, reminder_id, text_hash)
    text = body or ""
    user_re = re.compile(
        rf"<!--\s*slack-reminder:\s*user={re.escape(user_id)}\s+id=[^\s>]+\s+hash=[0-9a-f]+\s*-->"
    )
    if user_re.search(text):
        return user_re.sub(lambda _m: marker, text, count=1)
    last_reminder = None
    for m in SLACK_REMINDER_RE.finditer(text):
        last_reminder = m
    if last_reminder is not None:
        end = last_reminder.end()
        return text[:end] + "\n" + marker + text[end:]
    for pattern in (SLACK_CARD_RE, SLACK_THREAD_RE):
        m = pattern.search(text)
        if m:
            end = m.end()
            return text[:end] + "\n" + marker + text[end:]
    return f"{marker}\n\n{text}".strip() if text.strip() else marker


def extract_slack_thread(body):
    """Return (channel, thread_ts) from an issue body, or None."""
    m = SLACK_THREAD_RE.search(body or "")
    return (m.group(1), m.group(2)) if m else None


def extract_slack_card(body):
    """Return (channel, card_ts) of the live Slack task card from an issue body, or None."""
    m = SLACK_CARD_RE.search(body or "")
    return (m.group(1), m.group(2)) if m else None


def upsert_slack_card_marker(body, channel, card_ts):
    """Insert or replace the live Slack task card marker in a GitHub issue body."""
    marker = slack_card_marker(channel, card_ts)
    text = body or ""
    if SLACK_CARD_RE.search(text):
        return SLACK_CARD_RE.sub(lambda _m: marker, text, count=1)
    m_thread = SLACK_THREAD_RE.search(text)
    if m_thread:
        end = m_thread.end()
        return text[:end] + "\n" + marker + text[end:]
    return f"{marker}\n\n{text}".strip() if text.strip() else marker


def is_milestone_event(event):
    """Return True when an event should append a milestone reply in the Slack thread."""
    return event in MILESTONE_EVENTS


def effective_status(issue, *, claims=None, event=None):
    """Resolve an issue's display status, accounting for closed state and lifecycle events."""
    if event == "completed":
        return "done"
    if event == "dropped":
        return "dropped"
    if issue.get("state") == "closed":
        return "dropped" if issue.get("state_reason") == "not_planned" else "done"
    return task.status(issue, claims or {})


def truncate(text, limit):
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def md_to_mrkdwn(text):
    """Convert common Markdown (links, bold, headings, images) to Slack mrkdwn."""
    lines = []
    for line in (text or "").splitlines():
        # Convert standalone or inline Markdown images to links (images render in image blocks when standalone)
        s = re.sub(r"!\[([^\]]*)\]\((https?://[^)\s]+)\)", lambda m: f"<{m.group(2)}|{m.group(1) or 'image'}>", line)
        s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"<\2|\1>", s)
        s = re.sub(r"\*\*([^*]+)\*\*", r"*\1*", s)
        if s.startswith("### "):
            s = f"*{s[4:].strip()}*"
        elif s.startswith("## "):
            s = f"*{s[3:].strip()}*"
        elif re.match(r"^\s*[-*]\s+", s):
            s = re.sub(r"^\s*[-*]\s+", "• ", s)
        lines.append(s)
    return "\n".join(lines).strip()


def escape_reserved_lines(text):
    """Quote literal Waiting on: / Check after: lines so task.set_status never strips user text."""
    return re.sub(r"(?m)^(Waiting on|Check after):", r"> \1:", (text or "").strip())


def parse_slack_task(text, *, default_priority=2):
    """Parse a Slack message into Brain Core task fields.

    Supports leading @mentions, optional `task:` / `new task:` prefix, priority hints
    (`P1:`, `[P1]`, `(p3)`, `urgent:`, `low:`), `backlog:` / `[backlog]`,
    `ws:<name>`, and `repo:<name>`.
    """
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Slack message is empty; cannot create a task.")

    raw_lines = raw.splitlines()
    first = raw_lines[0].strip()
    rest_lines = raw_lines[1:]

    # Strip leading Slack mentions like <@U0123456>
    first = re.sub(r"^(?:<@[A-Z0-9]+>\s*)+", "", first).strip()
    # Strip optional command prefix
    first = re.sub(r"^(?:new\s+task|task)\s*:\s*", "", first, flags=re.IGNORECASE).strip()

    priority = default_priority
    backlog = False
    ws = []
    target_repo = None

    # Extract leading or bracketed priority / backlog / ws / repo tokens on the first line
    while True:
        changed = False
        m = re.match(
            r"^(?:\[(p[123]|urgent|high|medium|low|backlog)\](?:\s+|$)"
            r"|\((p[123]|urgent|high|medium|low|backlog)\)(?:\s+|$)"
            r"|(p[123]|urgent|backlog)(?:\s*:\s*|\s*-\s+|\s+|$)"
            r"|(low)(?:\s*:\s*|\s+-\s+|\s+|$))",
            first,
            flags=re.IGNORECASE,
        )
        if m:
            tok = (m.group(1) or m.group(2) or m.group(3) or m.group(4)).lower()
            if tok == "backlog":
                backlog = True
            elif tok in ("p1", "urgent", "high"):
                priority = 1
            elif tok in ("p2", "medium"):
                priority = 2
            elif tok in ("p3", "low"):
                priority = 3
            first = first[m.end():].strip()
            changed = True
            continue
        m = re.match(r"^(?:ws:([A-Za-z0-9._-]+)|repo:([A-Za-z0-9._/-]+))(?:\s+|$)", first, flags=re.IGNORECASE)
        if m:
            if m.group(1):
                ws.append(m.group(1).lower())
            elif m.group(2):
                target_repo = m.group(2)
            first = first[m.end():].strip()
            changed = True
            continue
        if not changed:
            break

    # Also collect inline ws:<name> or repo:<name> tags from the end of the first line
    def _pull_inline(line):
        nonlocal target_repo
        tokens = line.split()
        kept = []
        for tok in tokens:
            m_ws = re.fullmatch(r"ws:([A-Za-z0-9._-]+)", tok, flags=re.IGNORECASE)
            m_repo = re.fullmatch(r"repo:([A-Za-z0-9._/-]+)", tok, flags=re.IGNORECASE)
            m_prio = re.fullmatch(r"\[(p[123])\]", tok, flags=re.IGNORECASE)
            if m_ws:
                ws.append(m_ws.group(1).lower())
            elif m_repo and target_repo is None:
                target_repo = m_repo.group(1)
            elif m_prio:
                nonlocal priority
                priority = int(m_prio.group(1)[1])
            else:
                kept.append(tok)
        return " ".join(kept).strip()

    title = _pull_inline(first)
    while not title and rest_lines:
        title = rest_lines[0].strip()
        rest_lines = rest_lines[1:]
    if not title:
        raise ValueError("Task title is empty after removing Slack tags/prefixes.")
    if len(title) > 256:
        rest_lines = [title, *rest_lines]
        title = truncate(title, 120)

    description = "\n".join(rest_lines).strip()
    return {
        "title": title,
        "description": description,
        "priority": priority,
        "backlog": backlog,
        "ws": list(dict.fromkeys(ws)),
        "repo": target_repo,
    }


def build_task_body(description="", *, channel=None, thread_ts=None, card_ts=None, permalink=None):
    parts = []
    markers = []
    if channel and thread_ts:
        markers.append(slack_thread_marker(channel, thread_ts))
    if channel and card_ts:
        markers.append(slack_card_marker(channel, card_ts))
    if markers:
        parts.append("\n".join(markers))
    goal_lines = []
    escaped = escape_reserved_lines(description)
    if escaped:
        goal_lines.append(escaped)
    if permalink:
        goal_lines.append(f"Source: [Slack thread]({permalink})")
    goal = "\n\n".join(goal_lines)
    body_sections = f"## Goal\n\n{goal}\n\n## Done when\n\n## Plan\n\n## Next\n" if goal else task.BODY
    parts.append(body_sections)
    return "\n\n".join(parts)


def link_slack_card(task_ref, channel, card_ts, *, iapi=task.iapi):
    """Persist the live Slack task card (channel, card_ts) on the GitHub issue body."""
    k = task.parse_ref(task_ref)
    issue = iapi(k)
    old_body = issue.get("body") or ""
    new_body = upsert_slack_card_marker(old_body, channel, card_ts)
    updated = new_body != old_body
    if updated:
        iapi(k, "", "PATCH", {"body": new_body})
    return {
        "ref": task.ref(k),
        "number": issue["number"],
        "url": issue_url(issue),
        "slack_card": {"channel": channel, "ts": card_ts},
        "updated": updated,
    }


def find_issue_by_thread(channel, thread_ts, *, repo_name=None, api=task.api):
    """Find an existing issue linked to (channel, thread_ts) by thread or card marker in repo_name (or all task repos)."""
    thread_marker = slack_thread_marker(channel, thread_ts)
    card_marker = slack_card_marker(channel, thread_ts)
    repos_to_search = [repo_name] if repo_name is not None else task.task_repos()
    for r in repos_to_search:
        kw = {"repo_name": r} if r else {}
        items = api("issues?state=all&per_page=100", paginate=True, **kw)
        for item in items:
            body = item.get("body") or ""
            if "pull_request" not in item and (thread_marker in body or card_marker in body):
                item["_repo"] = r
                if task.mine(item):
                    return item
    return None


def issue_url(issue, repo_slug=None):
    if issue.get("html_url"):
        return issue["html_url"]
    slug = repo_slug or task.full(issue.get("_repo"))
    return f"https://github.com/{slug}/issues/{issue['number']}"


def suggest_priority(text):
    for priority, pattern, signal in (
        (1, r"\b(?:urgent|asap|today|blocker)\b", "Urgency"),
        (3, r"\b(?:someday|maybe|later|idea)\b", "Low-urgency"),
    ):
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return priority, f"{signal} cue: “{match[0]}”"
    return 2, "No explicit urgency or deferral cue"


def add_priority_confirmation(issue, message, *, mode):
    if SLACK_PRIORITY_PENDING not in task.labels(issue):
        return
    match = SLACK_PRIORITY_RE.search(issue.get("body") or "")
    if match is None:
        return
    priority, reason = int(match[1]), match[2]
    summary = f"Suggested priority: P{priority} ({reason})"
    instructions = "Reply P1/P2/P3 to accept or change it."
    message["text"] += f"\n{summary}\n{instructions}"
    message["blocks"].append(
        {"type": "section", "text": {"type": "mrkdwn", "text": f"{summary}\n{instructions}"}},
    )
    if mode != "interactive":
        return
    ref = task.ref(task.key(issue))
    message["blocks"].append(
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": f"Accept P{choice}" if choice == priority else f"P{choice}"},
                    "action_id": f"brain_priority_{choice}",
                    "value": json.dumps({"ref": ref, "priority": choice}),
                    **({"style": "primary"} if choice == priority else {}),
                }
                for choice in (1, 2, 3)
            ],
        },
    )


def ensure_task_labels(labels, repo_name, *, api):
    kw = {"repo_name": repo_name} if repo_name else {}
    existing_labels = {l["name"] for l in api("labels?per_page=100", paginate=True, **kw)}
    for name in labels:
        definition = (
            ("ededed", "Slack priority suggestion awaiting confirmation")
            if name == SLACK_PRIORITY_PENDING else task.LABELS.get(name)
        )
        if definition is not None and name not in existing_labels:
            color, desc = definition
            api("labels", "POST", {"name": name, "color": color, "description": desc}, **kw)


def create_task_from_slack(
    text,
    *,
    channel=None,
    thread_ts=None,
    card_ts=None,
    permalink=None,
    priority=None,
    ws=None,
    repo_name=None,
    assignee=None,
    backlog=False,
    dry_run=False,
    mode="interactive",
    api=task.api,
):
    parsed = parse_slack_task(text, default_priority=None)
    prio = priority if priority is not None else parsed["priority"]
    reason = None
    if prio is None:
        prio, reason = suggest_priority(f"{parsed['title']}\n{parsed['description']}")
    is_backlog = backlog or parsed["backlog"]
    workstreams = list(dict.fromkeys([*(ws or []), *parsed["ws"]]))
    target_repo = repo_name if repo_name is not None else parsed["repo"]

    reg = task.registry()
    r = target_repo
    if r is None:
        r = next((name for w in workstreams for name in reg if name.lower() == w.lower()), None)
    elif r not in reg:
        r = task.split(task.parse_ref(f"{r}#1"))[0]
    workstreams = [w for w in workstreams if not r or w.lower() != r.lower()]

    owner = assignee if assignee is not None else task.me()
    assignees = [owner] if owner else []
    status_name = "backlog" if is_backlog else "ready"
    labels = [status_name, f"p{prio}"] + [f"ws:{w}" for w in workstreams]
    body = build_task_body(parsed["description"], channel=channel, thread_ts=thread_ts, card_ts=card_ts, permalink=permalink)
    if reason is not None:
        labels.append(SLACK_PRIORITY_PENDING)
        body = f"<!-- slack-priority: p{prio} {reason} -->\n\n{body}"
    payload = {"title": parsed["title"], "body": body, "labels": labels, **({"assignees": assignees} if assignees else {})}

    if dry_run:
        fake_issue = {
            "number": 0,
            "title": parsed["title"],
            "body": body,
            "state": "open",
            "labels": [{"name": l} for l in labels],
            "assignees": [{"login": a} for a in assignees],
            "_repo": r,
            "html_url": f"https://github.com/{task.full(r)}/issues/0",
        }
        return {
            "created": False,
            "dry_run": True,
            "repo": task.full(r),
            "payload": payload,
            "live_card": render_hybrid_update(fake_issue, "created", mode=mode)["live_card"],
            "slack_message": render_progress_message(fake_issue, "created"),
        }

    if channel and thread_ts:
        existing = find_issue_by_thread(channel, thread_ts, repo_name=None, api=api)
        if existing is not None:
            k = task.key(existing)
            card_info = extract_slack_card(existing.get("body"))
            st = effective_status(existing)
            existing_comments = issue_comments(k, api=api) if st == "input-needed" else None
            return {
                "created": False,
                "duplicate": True,
                "ref": task.ref(k),
                "key": str(k),
                "number": existing["number"],
                "repo": task.full(existing.get("_repo")),
                "url": issue_url(existing),
                "title": existing["title"],
                "priority": task.prio(existing),
                "status": st,
                "assignees": task.assignees(existing),
                "slack_card": {"channel": card_info[0], "ts": card_info[1]} if card_info else None,
                "live_card": render_hybrid_update(
                    existing,
                    "created",
                    comments=existing_comments,
                    note="Already tracked from this thread.",
                    mode=mode,
                )["live_card"],
                "slack_message": render_progress_message(existing, "created", note="Already tracked from this thread."),
            }

    kw = {"repo_name": r} if r else {}
    ensure_task_labels(labels, r, api=api)
    created = api("issues", "POST", payload, **kw)
    created["_repo"] = r
    k = task.key(created)
    return {
        "created": True,
        "duplicate": False,
        "ref": task.ref(k),
        "key": str(k),
        "number": created["number"],
        "repo": task.full(r),
        "url": issue_url(created),
        "title": created["title"],
        "priority": prio,
        "status": status_name,
        "assignees": task.assignees(created),
        "slack_thread": {"channel": channel, "ts": thread_ts} if channel and thread_ts else None,
        "slack_card": {"channel": channel, "ts": card_ts} if channel and card_ts else None,
        "live_card": render_hybrid_update(created, "created", mode=mode)["live_card"],
        "slack_message": render_progress_message(created, "created"),
    }


def comment_kind(body):
    stripped = (body or "").lstrip()
    if stripped.startswith(task.CARD):
        return "card"
    if stripped.startswith(ANSWER):
        return "answer"
    if stripped.startswith(QUESTION):
        return "question"
    return "log"


def parse_card(text):
    """Parse a Brain Core decision card (matching tests/fixtures/cards.json and boss-web/model.js)."""
    cleaned = re.sub(r"^\s*<!--\s*card\s*-->\s*", "", text or "", count=1).strip()
    question, options, recommend = "", [], ""
    rest = []
    for line in cleaned.splitlines():
        t = line.strip()
        if not question and t.startswith("### "):
            question = t[4:].strip()
        elif not options and t.startswith("Options:"):
            options = [v.strip() for v in t[8:].split("|") if v.strip()]
        elif not recommend and t.startswith("Recommend:"):
            recommend = t[10:].strip()
        else:
            rest.append(line)
    rest_text = "\n".join(rest).strip()
    images = re.findall(r"!\[([^\]]*)\]\((https?://[^)\s]+)\)", rest_text)
    return {
        "question": question,
        "options": options,
        "recommend": recommend,
        "rest": rest_text,
        "images": [{"alt": alt, "url": url} for alt, url in images],
    }


def current_card(issue, comments):
    """Return the active decision card for an input-needed issue, matching boss-web/model.js."""
    if task.status(issue, {}) != "input-needed":
        return None
    for c in reversed(comments or []):
        body = c.get("body") or ""
        kind = comment_kind(body)
        if kind == "card":
            parsed = parse_card(body)
            parsed["from_card"] = True
            return parsed
        if kind != "log":
            break
    waiting = task.field(issue, "Waiting on").strip()
    return {
        "question": waiting or issue.get("title") or "",
        "options": [],
        "recommend": "",
        "rest": "",
        "images": [],
        "from_card": False,
    }


def render_progress_message(issue, event, *, agent=None, note=None):
    """Build a native Slack Block Kit message for task lifecycle events in a #brain thread."""
    k = task.key(issue)
    ref_str = task.ref(k)
    url = issue_url(issue)
    prio = f"P{task.prio(issue)}"
    st = effective_status(issue, event=event)
    owners = ", ".join(f"@{a}" for a in task.assignees(issue)) or "unassigned"

    titles = {
        "created": f"Task created · {ref_str} ({prio})",
        "claimed": f"In progress · {ref_str} ({prio})",
        "blocked": f"Blocked · {ref_str} ({st})",
        "decision_answered": f"Decision answered · {ref_str} ({prio})",
        "priority_changed": f"Priority changed · {ref_str} ({prio})",
        "status": f"Status updated · {ref_str} ({st})",
        "log": f"Progress update · {ref_str}",
        "completed": f"Completed · {ref_str} ({prio})",
        "dropped": f"Dropped · {ref_str}",
    }
    headline = titles.get(event, f"Update · {ref_str}")

    body_lines = [f"*<{url}|{ref_str} {issue.get('title', '')}>*"]
    meta_bits = [f"Status: `{st}`", f"Priority: `{prio}`", f"Owner: {owners}"]
    if agent:
        meta_bits.append(f"Agent: `{agent}`")
    body_lines.append(" · ".join(meta_bits))
    if note:
        body_lines.append("")
        body_lines.append(md_to_mrkdwn(note))

    blocks = [
        {"type": "section", "text": {"type": "mrkdwn", "text": truncate(f"*{headline}*\n" + "\n".join(body_lines), SECTION_MAX)}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": f"Brain Core source of truth · <{url}|Open in GitHub>"}]},
    ]
    fallback = f"{headline}: {issue.get('title', '')} ({url})"
    return {"text": fallback, "blocks": blocks}


def _latest_comment_note(comments):
    for c in reversed(comments or []):
        body = (c.get("body") or "").strip()
        if not body:
            continue
        kind = comment_kind(body)
        if kind == "card":
            continue
        cleaned = re.sub(r"^\s*<!--\s*(?:answer|question)\s*-->\s*", "", body, count=1)
        if kind == "answer":
            cleaned = cleaned.removeprefix(ANSWER_CHOICE + "\n")
        cleaned = SLACK_REPLY_RE.sub("", cleaned).strip()
        if cleaned:
            return cleaned
    return ""


def render_task_card(issue, *, comments=None, claims=None, event=None, agent=None, note=None, mode="display"):
    """Render the single live Slack Block Kit task card updated in place for a Brain Core issue."""
    if mode not in ("display", "interactive"):
        raise ValueError(f"Unsupported mode: {mode}")
    k = task.key(issue)
    ref_str = task.ref(k)
    url = issue_url(issue)
    prio = f"P{task.prio(issue)}"
    claims_map = claims or {}
    st = effective_status(issue, claims=claims_map, event=event)
    active_agent = agent or (claims_map[k][2] if task.active_claim(k, claims_map) else None)
    owners = ", ".join(f"@{a}" for a in task.assignees(issue)) or "unassigned"
    ws_labels = [l[3:] for l in task.labels(issue) if l.startswith("ws:")]

    if st == "done":
        header_text = f"Completed · {ref_str} ({prio})"
    elif st == "dropped":
        header_text = f"Dropped · {ref_str}"
    elif st == "input-needed":
        header_text = f"Decision needed · {ref_str} ({prio})"
    elif st == "on-hold":
        header_text = f"On hold · {ref_str} ({prio})"
    elif st == "backlog":
        header_text = f"Backlog · {ref_str} ({prio})"
    elif active_agent or event == "claimed":
        header_text = f"In progress · {ref_str} ({prio})"
    else:
        header_text = f"Ready · {ref_str} ({prio})"

    meta_bits = [f"Status: `{st}`", f"Priority: `{prio}`", f"Owner: {owners}"]
    if active_agent and st not in ("done", "dropped"):
        meta_bits.append(f"Agent: `{active_agent}`")
    if ws_labels:
        meta_bits.append("Workstream: " + ", ".join(f"`{w}`" for w in ws_labels))

    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": truncate(header_text, HEADER_MAX)}},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": truncate(f"*<{url}|{ref_str} {issue.get('title', '')}>*\n" + " · ".join(meta_bits), SECTION_MAX),
            },
        },
    ]

    if st == "input-needed":
        card = current_card(issue, comments)
        if card and card.get("question"):
            decision_lines = [f"*Decision needed:* {card['question']}"]
            if card.get("recommend"):
                decision_lines.append(f"*Recommendation:* {md_to_mrkdwn(card['recommend'])}")
            if card.get("rest"):
                decision_lines.append(f"*Evidence:*\n{md_to_mrkdwn(card['rest'])}")
            blocks.append({"type": "divider"})
            blocks.append({
                "type": "section",
                "text": {"type": "mrkdwn", "text": truncate("\n".join(decision_lines), SECTION_MAX)},
            })
            choices = card["options"] if card.get("options") else ["Yes", "No"]
            if mode == "interactive":
                rec_lower = (card.get("recommend") or "").lower()
                elements = []
                for idx, opt in enumerate(choices[:4]):
                    btn = {
                        "type": "button",
                        "text": {"type": "plain_text", "text": truncate(opt, 75)},
                        "action_id": f"brain_decision_{idx}",
                        "value": json.dumps({"ref": ref_str, "kind": "answer", "choice": opt}),
                    }
                    if opt.lower() == "yes" or (rec_lower and rec_lower.startswith(opt.lower())):
                        btn["style"] = "primary"
                    elif opt.lower() == "no":
                        btn["style"] = "danger"
                    elements.append(btn)
                elements.append({
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Ask"},
                    "action_id": "brain_decision_ask",
                    "value": json.dumps({"ref": ref_str, "kind": "question", "choice": "Ask"}),
                })
                blocks.append({"type": "actions", "elements": elements})
            else:
                option_pills = " · ".join(f"`{opt}`" for opt in choices) + " · `Ask: <question>`"
                blocks.append({
                    "type": "section",
                    "text": {"type": "mrkdwn", "text": f"*Respond in thread:* {option_pills}"},
                })
    elif st == "on-hold":
        waiting = task.field(issue, "Waiting on")
        check_after = task.field(issue, "Check after")
        wait_bits = []
        if waiting:
            wait_bits.append(f"*Waiting on:* {md_to_mrkdwn(waiting)}")
        if check_after:
            wait_bits.append(f"*Check after:* `{check_after}`")
        if wait_bits:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": truncate("\n".join(wait_bits), SECTION_MAX)}})

    latest_note = note if note is not None else (_latest_comment_note(comments) if st != "input-needed" else "")
    if latest_note:
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": truncate(f"*Latest update:*\n{md_to_mrkdwn(latest_note)}", SECTION_MAX)},
        })

    blocks.append({
        "type": "context",
        "elements": [{"type": "mrkdwn", "text": f"Live task card · Brain Core source of truth · <{url}|Open {ref_str} in GitHub>"}],
    })
    fallback = f"{header_text}: {issue.get('title', '')} ({url})"
    message = {"text": fallback, "blocks": blocks}
    if st not in ("done", "dropped"):
        add_priority_confirmation(issue, message, mode=mode)
    return message


def render_hybrid_update(issue, event, *, comments=None, claims=None, agent=None, note=None, mode="display"):
    """Build a hybrid Slack update: always refresh the live task card in place, and append a
    thread reply only for meaningful milestones.
    """
    if event not in ALL_EVENTS:
        raise ValueError(f"Unsupported event: {event}")
    k = task.key(issue)
    st = effective_status(issue, claims=claims, event=event)
    thread_info = extract_slack_thread(issue.get("body"))
    card_info = extract_slack_card(issue.get("body"))
    live_channel = card_info[0] if card_info else (thread_info[0] if thread_info else None)
    live_ts = card_info[1] if card_info else None
    thread_channel = thread_info[0] if thread_info else live_channel
    thread_ts = thread_info[1] if thread_info else live_ts

    live_card = {
        "action": "update" if live_ts else "post",
        "channel": live_channel,
        "ts": live_ts,
        "thread_ts": thread_ts,
        "message": render_task_card(issue, comments=comments, claims=claims, event=event, agent=agent, note=note, mode=mode),
    }

    thread_reply = None
    if is_milestone_event(event):
        if event == "blocked" and st == "input-needed":
            card = current_card(issue, comments)
            reply_msg = render_decision_card(issue, card, mode=mode) if card else render_progress_message(issue, "blocked", agent=agent, note=note)
        else:
            reply_msg = render_progress_message(issue, event, agent=agent, note=note)
        thread_reply = {
            "action": "post",
            "channel": thread_channel,
            "thread_ts": thread_ts,
            "message": reply_msg,
        }

    return {
        "ref": task.ref(k),
        "event": event,
        "is_milestone": is_milestone_event(event),
        "status": st,
        "live_card": live_card,
        "thread_reply": thread_reply,
    }


def render_decision_card(issue, card, *, mode="display"):
    """Render a Brain Core decision card as native Slack Block Kit blocks.

    mode="display": uses display-only Block Kit blocks accepted by Devin's Slack tool.
    mode="interactive": adds an `actions` block with native Yes/No/Ask or custom option buttons.
    """
    if mode not in ("display", "interactive"):
        raise ValueError(f"Unsupported mode: {mode}")
    k = task.key(issue)
    ref_str = task.ref(k)
    url = issue_url(issue)
    prio = f"P{task.prio(issue)}"
    owners = ", ".join(f"@{a}" for a in task.assignees(issue)) or "owner"
    choices = card["options"] if card.get("options") else ["Yes", "No"]

    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": truncate(f"Decision needed · {ref_str} ({prio})", HEADER_MAX)}},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": truncate(f"*{card['question']}*\nTask: <{url}|{ref_str} {issue.get('title', '')}> · Waiting on {owners}", SECTION_MAX),
            },
        },
    ]

    if card.get("recommend"):
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": truncate(f"*Recommendation:* {md_to_mrkdwn(card['recommend'])}", SECTION_MAX)},
        })

    if card.get("rest"):
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": truncate(f"*Evidence:*\n{md_to_mrkdwn(card['rest'])}", SECTION_MAX)},
        })

    blocks.append({"type": "divider"})

    if mode == "interactive":
        rec_lower = (card.get("recommend") or "").lower()
        elements = []
        for idx, opt in enumerate(choices[:4]):
            btn = {
                "type": "button",
                "text": {"type": "plain_text", "text": truncate(opt, 75)},
                "action_id": f"brain_decision_{idx}",
                "value": json.dumps({"ref": ref_str, "kind": "answer", "choice": opt}),
            }
            if opt.lower() == "yes" or (rec_lower and rec_lower.startswith(opt.lower())):
                btn["style"] = "primary"
            elif opt.lower() == "no":
                btn["style"] = "danger"
            elements.append(btn)
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": "Ask"},
            "action_id": "brain_decision_ask",
            "value": json.dumps({"ref": ref_str, "kind": "question", "choice": "Ask"}),
        })
        blocks.append({"type": "actions", "elements": elements})
    else:
        option_pills = " · ".join(f"`{opt}`" for opt in choices) + " · `Ask: <question>`"
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Respond in thread:* {option_pills}"},
        })

    blocks.append({
        "type": "context",
        "elements": [{"type": "mrkdwn", "text": f"Your reply writes back to GitHub and resumes the agent · <{url}|View issue {ref_str}>"}],
    })

    fallback = f"Decision needed ({ref_str}, {prio}): {card['question']} — Choices: {', '.join(choices)}, Ask"
    return {"text": fallback, "blocks": blocks}


def parse_slack_reply(text, options=None):
    """Parse a human reply in Slack into a Brain Core answer or follow-up question."""
    raw = (text or "").strip()
    raw = re.sub(r"^(?:<@[A-Z0-9]+>\s*)+", "", raw).strip()
    if not raw:
        raise ValueError("Reply text is empty.")

    # Check custom card options first (longest first so prefixes like "Ask Legal" win over Ask:)
    opts = list(options or [])
    for opt in sorted(opts, key=len, reverse=True):
        m = re.match(rf"^{re.escape(opt)}(?:\s*[:\-—,.]|\s+|$)(.*)$", raw, flags=re.IGNORECASE | re.DOTALL)
        if m:
            return {"kind": "answer", "choice": opt, "note": m.group(1).strip()}

    # Explicit Ask / follow-up question
    m_ask = re.match(r"^(?:ask\b\s*[:\-—,]?\s*|\?\s+)(.*)$", raw, flags=re.IGNORECASE | re.DOTALL)
    if m_ask:
        q_text = m_ask.group(1).strip()
        if not q_text:
            raise ValueError("Ask reply needs a question after 'Ask:'.")
        return {"kind": "question", "choice": "", "note": q_text}

    # Default Yes / No choices when no custom options override them
    if not opts:
        for word in _YES_WORDS:
            m = re.match(rf"^{re.escape(word)}(?:\s*[:\-—,.!]|\s+|$)(.*)$", raw, flags=re.IGNORECASE | re.DOTALL)
            if m:
                return {"kind": "answer", "choice": "Yes", "note": m.group(1).strip()}
        for word in _NO_WORDS:
            m = re.match(rf"^{re.escape(word)}(?:\s*[:\-—,.!]|\s+|$)(.*)$", raw, flags=re.IGNORECASE | re.DOTALL)
            if m:
                return {"kind": "answer", "choice": "No", "note": m.group(1).strip()}

    # Free-form answer note
    return {"kind": "answer", "choice": "", "note": raw}


def _quote(text):
    return "\n".join(f"> {line}" for line in (text or "").splitlines())


def format_reply_comment(kind, question, choice, note, *, reply_ts=None, user=None, permalink=None):
    """Format a Brain Core `<!-- answer -->` or `<!-- question -->` GitHub comment."""
    marker = QUESTION if kind == "question" else ANSWER
    parts = [marker, _quote(question)]
    if kind == "answer" and choice:
        parts.insert(1, ANSWER_CHOICE)
        parts.append(f"\n**{choice}**")
    if note:
        parts.append(f"\n{note.strip()}")
    footer_bits = []
    if user:
        footer_bits.append(f"via Slack ({user})")
    else:
        footer_bits.append("via Slack")
    if permalink:
        footer_bits.append(f"[Slack reply]({permalink})")
    if footer_bits:
        parts.append(f"\n_{' · '.join(footer_bits)}_")
    if reply_ts:
        parts.append(slack_reply_marker(reply_ts))
    return "\n".join(parts).strip()


def issue_comments(k, *, api=task.api):
    """Fetch all comments for task k across all pages."""
    r, n = task.split(k)
    kw = {"repo_name": r} if r else {}
    return api(f"issues/{n}/comments?per_page=100", paginate=True, **kw) or []


def set_task_priority(priority, *, task_ref=None, channel=None, thread_ts=None, mode="display",
                      api=task.api, iapi=task.iapi, claims=task.claims):
    if priority not in (1, 2, 3):
        raise ValueError("Priority must be 1, 2, or 3.")
    if task_ref is not None:
        k = task.parse_ref(task_ref)
        issue = iapi(k)
    elif channel and thread_ts:
        issue = find_issue_by_thread(channel, thread_ts, api=api)
        if issue is None:
            raise SystemExit(f"No Brain Core issue linked to Slack thread {channel}/{thread_ts}")
        k = task.key(issue)
    else:
        raise SystemExit("Provide a task ref or --channel and --thread-ts")

    ref = task.ref(k)
    if issue.get("state") != "open" or "pull_request" in issue or not task.mine(issue):
        raise SystemExit(f"{ref} is not an open task in the owner's queue.")

    claims_map = claims()
    priorities = task.labels(issue) & PRIORITY_LABELS
    previous_priority = task.prio(issue)
    label = f"p{priority}"
    label_ready = label in priorities
    for _ in range(3):
        if priorities == {label}:
            break
        if label not in priorities:
            if not label_ready:
                ensure_task_labels([label], task.split(k)[0], api=api)
                label_ready = True
            iapi(k, "/labels", "POST", {"labels": [label]})
            issue = iapi(k)
            priorities = task.labels(issue) & PRIORITY_LABELS
        obsolete = priorities - {label}
        if label in priorities and obsolete:
            for old_label in sorted(obsolete):
                iapi(k, f"/labels/{old_label}", "DELETE")
            issue = iapi(k)
            priorities = task.labels(issue) & PRIORITY_LABELS
    if priorities != {label}:
        raise SystemExit(f"Priority labels for {ref} changed concurrently; retry setting P{priority}.")

    if SLACK_PRIORITY_PENDING in task.labels(issue):
        iapi(k, f"/labels/{SLACK_PRIORITY_PENDING}", "DELETE")
        issue = iapi(k)
    comments = issue_comments(k, api=api)

    changed = priority != previous_priority
    note = f"Changed priority from P{previous_priority} to P{priority}." if changed else None
    return {
        "changed": changed,
        "priority": priority,
        **render_hybrid_update(
            issue, "priority_changed" if changed else "status",
            comments=comments, claims=claims_map, note=note, mode=mode,
        ),
    }


def write_reply_to_github(
    text,
    *,
    task_ref=None,
    channel=None,
    thread_ts=None,
    reply_ts=None,
    user=None,
    permalink=None,
    dry_run=False,
    api=task.api,
    iapi=task.iapi,
    set_status=task.set_status,
):
    if task_ref is not None:
        k = task.parse_ref(task_ref)
        issue = iapi(k)
    elif channel and thread_ts:
        issue = find_issue_by_thread(channel, thread_ts, api=api)
        if issue is None:
            raise SystemExit(f"No Brain Core issue linked to Slack thread {channel}/{thread_ts}")
        k = task.key(issue)
    else:
        raise SystemExit("Provide a task ref or --channel and --thread-ts")

    comments = issue_comments(k, api=api)
    if reply_ts:
        marker = slack_reply_marker(reply_ts)
        if any(marker in (c.get("body") or "") for c in comments):
            return {
                "recorded": False,
                "duplicate": True,
                "ref": task.ref(k),
                "url": issue_url(issue),
                "status": task.status(issue, {}),
            }

    if issue.get("state") != "open" or task.status(issue, {}) != "input-needed":
        st = issue.get("state") if issue.get("state") != "open" else task.status(issue, {})
        raise SystemExit(f"{task.ref(k)} is not waiting for a decision (status: {st})")

    card = current_card(issue, comments)
    question = (card["question"] if card else "") or task.field(issue, "Waiting on") or issue["title"]
    options = card["options"] if card else []
    parsed = parse_slack_reply(text, options=options)
    comment_body = format_reply_comment(
        parsed["kind"], question, parsed["choice"], parsed["note"],
        reply_ts=reply_ts, user=user, permalink=permalink,
    )

    if dry_run:
        return {
            "recorded": False,
            "dry_run": True,
            "ref": task.ref(k),
            "kind": parsed["kind"],
            "choice": parsed["choice"],
            "note": parsed["note"],
            "comment_body": comment_body,
            "next_status": "ready",
        }

    iapi(k, "/comments", "POST", {"body": comment_body})
    set_status(issue, "ready")

    summary_label = f"Question sent: {parsed['note']}" if parsed["kind"] == "question" else (
        f"Decision recorded: *{parsed['choice']}*" + (f" — {parsed['note']}" if parsed["note"] else "")
        if parsed["choice"] else f"Answer recorded: {parsed['note']}"
    )
    updated_issue = {
        **issue,
        "labels": [l for l in issue["labels"] if l["name"] not in set(task.OPEN) | set(task.LEGACY)] + [{"name": "ready"}],
    }
    reply_note = f"{summary_label}\nMoved back to `ready` in GitHub so an agent can resume."
    hybrid = render_hybrid_update(updated_issue, "decision_answered", note=reply_note)
    return {
        "recorded": True,
        "duplicate": False,
        "ref": task.ref(k),
        "number": issue["number"],
        "url": issue_url(issue),
        "kind": parsed["kind"],
        "choice": parsed["choice"],
        "note": parsed["note"],
        "next_status": "ready",
        "live_card": hybrid["live_card"],
        "thread_reply": hybrid["thread_reply"],
        "slack_message": hybrid["thread_reply"]["message"],
    }


def collect_decision_todos(all_issues, *, comments_by_key=None, api=None):
    """Collect open Boss/Brain Core decision cards as structured to-do items for Slack."""
    todos = []
    for i in sorted(all_issues, key=lambda x: (task.prio(x), x["number"])):
        if effective_status(i) != "input-needed":
            continue
        k = task.key(i)
        if comments_by_key is not None:
            comments = comments_by_key.get(k)
        elif api is not None:
            comments = issue_comments(k, api=api)
        else:
            comments = None
        card = current_card(i, comments)
        has_card = bool(card and card.get("from_card"))
        question = (card["question"] if card else "") or task.field(i, "Waiting on") or i["title"]
        recommend = card["recommend"] if card else ""
        if has_card:
            opts = card["options"] if card.get("options") else ["Yes", "No"]
            choices = [*opts, "Ask"]
        else:
            choices = []
        thread_info = extract_slack_thread(i.get("body"))
        card_info = extract_slack_card(i.get("body"))
        todos.append({
            "ref": task.ref(k),
            "key": str(k),
            "repo": task.full(i.get("_repo")),
            "number": i["number"],
            "url": issue_url(i),
            "title": i["title"],
            "priority": task.prio(i),
            "assignees": task.assignees(i),
            "question": question,
            "recommend": recommend,
            "choices": choices,
            "evidence": card["rest"] if card else "",
            "slack_thread": {"channel": thread_info[0], "ts": thread_info[1]} if thread_info else None,
            "slack_card": {"channel": card_info[0], "ts": card_info[1]} if card_info else None,
            "checked": False,
        })
    return todos


def format_decision_todo_line(item):
    """Format a decision card to-do item as a native Slack Canvas Markdown checklist item."""
    box = "x" if item.get("checked") else " "
    prio = f"P{item['priority']}"
    parts = [f"- [{box}] **[{prio}] [{item['ref']}]({item['url']}) — {item['question']}**"]
    if item.get("assignees"):
        owners = ", ".join(f"@{a}" for a in item["assignees"])
        parts.append(f"Owner: {owners}")
    if item.get("title") and item["title"].strip() != item["question"].strip():
        parts.append(f"Task: {item['title']}")
    if item.get("recommend"):
        parts.append(f"Recommend: {item['recommend']}")
    choices = item.get("choices") or []
    if choices:
        parts.append("Choices: " + " / ".join(f"`{c}`" for c in choices))
    return " · ".join(parts)


def render_decisions_todo_markdown(all_issues, *, owner="", comments_by_key=None, api=None):
    """Render all open Boss/Brain Core decision cards as a Slack Canvas to-do checklist."""
    todos = collect_decision_todos(all_issues, comments_by_key=comments_by_key, api=api)
    owner_heading = f"Waiting on {owner}" if owner else "Waiting on owner"
    lines = [format_decision_todo_line(t) for t in todos]
    sections = [
        "# Decisions to-do",
        f"## {owner_heading}",
        "\n".join(lines) if lines else "- No pending decision cards.",
    ]
    return "\n\n".join(sections) + "\n"


def render_tracker_markdown(all_issues, all_claims, *, owner="", comments_by_key=None, api=None):
    """Render Brain Core queue state as Markdown for the #brain Slack channel canvas,
    reflecting all open Boss decision cards as a native Slack Canvas to-do checklist."""
    decision_todos = collect_decision_todos(all_issues, comments_by_key=comments_by_key, api=api)
    waiting = [format_decision_todo_line(t) for t in decision_todos]
    in_flight = []
    ready = []
    on_hold = []

    for i in sorted(all_issues, key=lambda x: (task.prio(x), x["number"])):
        k = task.key(i)
        st = effective_status(i, claims=all_claims)
        ref_str = task.ref(k)
        url = issue_url(i)
        prio = f"P{task.prio(i)}"
        assignees = ", ".join(f"@{a}" for a in task.assignees(i)) or "unassigned"
        if st == "input-needed":
            continue
        elif task.active_claim(k, all_claims):
            who = all_claims[k][2]
            in_flight.append(f"- [{ref_str}]({url}) ({prio}, owner {assignees}): **{i['title']}** — claimed by `{who}`")
        elif st == "ready":
            ready.append(f"- [{ref_str}]({url}) ({prio}, {assignees}): {i['title']}")
        elif st == "on-hold":
            cond = task.field(i, "Waiting on") or "external condition"
            on_hold.append(f"- [{ref_str}]({url}) ({prio}, {assignees}): {i['title']} — waiting on {cond}")

    owner_heading = f"Waiting on {owner}" if owner else "Waiting on owner"
    sections = [
        "# Brain work tracker",
        f"## {owner_heading}",
        "\n".join(waiting) if waiting else "- Nothing waiting on a decision.",
        "## In flight",
        "\n".join(in_flight) if in_flight else "- No active agent claims.",
        "## Ready queue",
        "\n".join(ready) if ready else "- Queue is empty.",
    ]
    if on_hold:
        sections.extend(["## On hold", "\n".join(on_hold)])
    return "\n\n".join(sections) + "\n"


def reminder_key_for_item(item):
    """Return a globally unique `owner/repo#number` key for a decision reminder."""
    if item.get("repo") and item.get("number") is not None:
        return f"{item['repo']}#{item['number']}"
    m = _ISSUE_URL_REPO_RE.match((item.get("url") or "").strip())
    if m:
        return f"{m.group(1)}#{m.group(2)}"
    return item["ref"]


def format_decision_reminder_text(item):
    """Format a Brain Core decision to-do item as Slack Reminder text for the native Later/To-dos tab."""
    prio = f"P{item['priority']}"
    rkey = reminder_key_for_item(item)
    parts = [f"[Brain Core {rkey}] [{prio}] {item['question']}"]
    if item.get("assignees"):
        owners = ", ".join(f"@{a}" for a in item["assignees"])
        parts.append(f"Owner: {owners}")
    if item.get("recommend"):
        parts.append(f"Recommend: {item['recommend']}")
    choices = item.get("choices") or []
    if choices:
        parts.append("Choices: " + "/".join(choices))
    parts.append(item["url"])
    return truncate(" — ".join(parts), REMINDER_MAX)


def resolve_slack_user_token(token=None):
    """Resolve and validate the Slack User OAuth Token (`xoxp-...`) required for reminders.add."""
    tok = (token if token is not None else os.environ.get("SLACK_USER_TOKEN", "")).strip()
    if not tok:
        raise SystemExit(
            "Missing Slack user token: set SLACK_USER_TOKEN (xoxp-... with reminders:write scope)."
        )
    if tok.startswith("xoxb-"):
        raise SystemExit(
            "SLACK_USER_TOKEN must be a Slack User OAuth Token (xoxp-...), not a bot token (xoxb-...): "
            "Slack restricts reminders.* APIs to user tokens."
        )
    return tok


def slack_api_call(method, *, payload=None, token=None, timeout=15):
    """Call a Slack Web API method (e.g. reminders.add)."""
    tok = resolve_slack_user_token(token)
    url = f"https://slack.com/api/{method}"
    headers = {"Authorization": f"Bearer {tok}"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Slack API {method} HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(f"Slack API {method} network error: {exc.reason}") from exc
    if not body.get("ok"):
        raise SystemExit(f"Slack API {method} failed: {body.get('error', 'unknown_error')}")
    return body


def decision_reminder_hash(item):
    """Return a short stable hash of a decision's substance (repo#number, question, recommendation, choices).

    Excludes mutable metadata like priority or assignees so relabeling an open decision
    does not create a duplicate one-way Slack reminder.
    """
    payload = {
        "key": reminder_key_for_item(item).lower(),
        "question": (item.get("question") or "").strip(),
        "recommend": (item.get("recommend") or "").strip(),
        "choices": [c.strip() for c in (item.get("choices") or [])],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def sync_decision_reminders(
    all_issues,
    *,
    token=None,
    user_id=None,
    due_in=86400,
    now=None,
    dry_run=False,
    comments_by_key=None,
    api=None,
    iapi=task.iapi,
    slack_api=slack_api_call,
):
    """Push open Brain Core decision cards one-way into Slack's native Later / To-dos tab via `reminders.add`.

    Slack's public `reminders.list` / `reminders.complete` endpoints do not return or resolve
    reminders created for modern Slack To-dos, so this sync is intentionally one-way:
    - Creates each open `input-needed` decision reminder at most once per Slack user via `reminders.add`.
    - Deduplicates via a durable per-user `<!-- slack-reminder: user=... id=... hash=... -->` marker
      on the GitHub issue (rather than `reminders.list`), so repeated runs never create duplicates
      and multiple teammates syncing a shared decision each get their own reminder.
    - Creates a new reminder only if a follow-up decision card changes the decision substance hash.
    - Never claims automatic completion: GitHub Issues remain the source of truth, and reminders
      are checked off manually in Slack's To-dos tab once answered.
    """
    if due_in <= 0:
        raise ValueError("due_in must be a positive number of seconds")

    issues_by_rkey = {}
    for issue in all_issues:
        k = task.key(issue)
        rkey = f"{task.full(issue.get('_repo'))}#{issue['number']}"
        issues_by_rkey[rkey.lower()] = (k, issue)

    todos = collect_decision_todos(all_issues, comments_by_key=comments_by_key, api=api)

    resolved_user_id = user_id
    has_token = bool((token if token is not None else os.environ.get("SLACK_USER_TOKEN", "")).strip())
    if todos and not resolved_user_id and (not dry_run or has_token):
        auth = slack_api("auth.test", token=token)
        resolved_user_id = (auth.get("user_id") or "").strip()
        if not resolved_user_id:
            raise SystemExit("Slack API auth.test did not return a user_id for SLACK_USER_TOKEN.")

    def _match_existing(body, text_hash):
        if not resolved_user_id:
            return None
        entry = extract_slack_reminders(body).get(resolved_user_id)
        return entry if (entry and entry[1] == text_hash) else None

    base_now = time.time() if now is None else now
    due_ts = int(base_now + due_in)

    created = []
    skipped = []

    for t in todos:
        rkey = reminder_key_for_item(t)
        k, issue = issues_by_rkey[rkey.lower()]
        text = format_decision_reminder_text(t)
        text_hash = decision_reminder_hash(t)
        existing = _match_existing(issue.get("body"), text_hash)
        if existing:
            skipped.append({"ref": rkey, "id": existing[0], "hash": existing[1], "text": text})
            continue

        if dry_run:
            created.append({"ref": rkey, "id": None, "hash": text_hash, "text": text, "time": due_ts})
            continue

        # Re-read the latest issue body before creating a Slack reminder so concurrent runs
        # do not double-create.
        latest_issue = iapi(k)
        latest_body = (latest_issue or {}).get("body") or ""
        latest_existing = _match_existing(latest_body, text_hash)
        if latest_existing:
            skipped.append({"ref": rkey, "id": latest_existing[0], "hash": latest_existing[1], "text": text})
            continue

        res = slack_api("reminders.add", payload={"text": text, "time": due_ts}, token=token)
        reminder_id = (res.get("reminder") or {}).get("id") or "created"
        # Re-read after the Slack HTTP call so edits saved during reminders.add are preserved.
        post_add_issue = iapi(k)
        post_add_body = (post_add_issue or {}).get("body") or ""
        new_body = upsert_slack_reminder_marker(post_add_body, resolved_user_id, reminder_id, text_hash)
        if new_body != post_add_body:
            iapi(k, "", "PATCH", {"body": new_body})
        created.append({"ref": rkey, "id": reminder_id, "hash": text_hash, "text": text, "time": due_ts})

    return {
        "dry_run": dry_run,
        "mode": "one-way",
        "user_id": resolved_user_id,
        "open_decisions": len(todos),
        "created": created,
        "skipped": skipped,
        "manual_completion_required": True,
    }


def main():
    p = argparse.ArgumentParser(prog="slack-bridge.sh", description="Brain Core Slack interface CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    pm = sub.add_parser("parse-message", help="Parse a Slack message into task fields (JSON)")
    pm.add_argument("--text", required=True)

    cr = sub.add_parser("create", help="Create a Brain Core GitHub issue from Slack and suggest a priority if none is supplied")
    cr.add_argument("--text", required=True)
    cr.add_argument("--channel")
    cr.add_argument("--thread-ts")
    cr.add_argument("--card-ts")
    cr.add_argument("--permalink")
    cr.add_argument("--priority", type=int, choices=[1, 2, 3])
    cr.add_argument("--ws", action="append", default=[])
    cr.add_argument("--repo")
    cr.add_argument("--assignee")
    cr.add_argument("--backlog", action="store_true")
    cr.add_argument("--dry-run", action="store_true")
    cr.add_argument("--mode", choices=["display", "interactive"], default="interactive")

    sp = sub.add_parser("set-priority", help="Accept or change a task priority and render the Slack update")
    sp.add_argument("ref", nargs="?")
    sp.add_argument("--priority", type=int, choices=[1, 2, 3], required=True)
    sp.add_argument("--channel")
    sp.add_argument("--thread-ts")
    sp.add_argument("--mode", choices=["display", "interactive"], default="display")

    lc = sub.add_parser("link-card", help="Record the live Slack task card timestamp on a GitHub issue")
    lc.add_argument("ref")
    lc.add_argument("--channel", required=True)
    lc.add_argument("--card-ts", required=True)

    tc = sub.add_parser("render-task-card", help="Render the single live Slack Block Kit task card for an issue")
    tc.add_argument("ref")
    tc.add_argument("--event", choices=sorted(ALL_EVENTS))
    tc.add_argument("--agent")
    tc.add_argument("--note")
    tc.add_argument("--mode", choices=["display", "interactive"], default="display")

    ru = sub.add_parser("render-update", help="Render a hybrid update (in-place live card + milestone-only thread reply)")
    ru.add_argument("ref")
    ru.add_argument("--event", choices=sorted(ALL_EVENTS), required=True)
    ru.add_argument("--agent")
    ru.add_argument("--note")
    ru.add_argument("--mode", choices=["display", "interactive"], default="display")

    pr = sub.add_parser("render-progress", help="Render a Slack Block Kit progress update for an issue")
    pr.add_argument("ref")
    pr.add_argument("--event", choices=sorted(ALL_EVENTS), default="log")
    pr.add_argument("--agent")
    pr.add_argument("--note")

    rc = sub.add_parser("render-card", help="Render the active decision card as native Slack Block Kit JSON")
    rc.add_argument("ref")
    rc.add_argument("--mode", choices=["display", "interactive"], default="display")

    rp = sub.add_parser("reply", help="Write a Slack decision answer/question back to GitHub and resume the task")
    rp.add_argument("ref", nargs="?")
    rp.add_argument("--text", required=True)
    rp.add_argument("--channel")
    rp.add_argument("--thread-ts")
    rp.add_argument("--reply-ts")
    rp.add_argument("--user")
    rp.add_argument("--permalink")
    rp.add_argument("--dry-run", action="store_true")

    rt = sub.add_parser("resolve-thread", help="Look up the Brain Core issue linked to a Slack thread")
    rt.add_argument("--channel", required=True)
    rt.add_argument("--thread-ts", required=True)
    rt.add_argument("--repo")

    tr = sub.add_parser("render-tracker", help="Render the #brain channel work tracker canvas Markdown")
    tr.add_argument("--owner", default="")

    dt = sub.add_parser("render-decisions-todo", help="Render open Boss decision cards as a Slack Canvas to-do list")
    dt.add_argument("--owner", default="")
    dt.add_argument("--format", choices=["markdown", "json"], default="markdown")

    sr = sub.add_parser(
        "sync-reminders",
        help="One-way push of open Boss decision cards into Slack's native Later / To-dos tab via reminders.add (deduplicated on GitHub; check off manually in Slack)",
    )
    sr.add_argument("--due-in", type=int, default=86400, help="Seconds from now for newly created reminders (default: 86400)")
    sr.add_argument("--dry-run", action="store_true", help="Preview reminders to create without mutating Slack or GitHub")

    a = p.parse_args()
    if a.cmd == "parse-message":
        print(json.dumps(parse_slack_task(a.text), indent=2))
    elif a.cmd == "create":
        out = create_task_from_slack(
            a.text,
            channel=a.channel,
            thread_ts=a.thread_ts,
            card_ts=a.card_ts,
            permalink=a.permalink,
            priority=a.priority,
            ws=a.ws,
            repo_name=a.repo,
            assignee=a.assignee,
            backlog=a.backlog,
            dry_run=a.dry_run,
            mode=a.mode,
        )
        print(json.dumps(out, indent=2))
    elif a.cmd == "set-priority":
        print(json.dumps(set_task_priority(
            a.priority, task_ref=a.ref, channel=a.channel, thread_ts=a.thread_ts, mode=a.mode,
        ), indent=2))
    elif a.cmd == "link-card":
        print(json.dumps(link_slack_card(a.ref, a.channel, a.card_ts), indent=2))
    elif a.cmd == "render-task-card":
        k = task.parse_ref(a.ref)
        issue = task.iapi(k)
        comments = issue_comments(k)
        claims_map = task.claims()
        print(json.dumps(render_task_card(issue, comments=comments, claims=claims_map, event=a.event, agent=a.agent, note=a.note, mode=a.mode), indent=2))
    elif a.cmd == "render-update":
        k = task.parse_ref(a.ref)
        issue = task.iapi(k)
        comments = issue_comments(k)
        claims_map = task.claims()
        print(json.dumps(render_hybrid_update(issue, a.event, comments=comments, claims=claims_map, agent=a.agent, note=a.note, mode=a.mode), indent=2))
    elif a.cmd == "render-progress":
        k = task.parse_ref(a.ref)
        issue = task.iapi(k)
        print(json.dumps(render_progress_message(issue, a.event, agent=a.agent, note=a.note), indent=2))
    elif a.cmd == "render-card":
        k = task.parse_ref(a.ref)
        issue = task.iapi(k)
        comments = issue_comments(k)
        card = current_card(issue, comments)
        if card is None:
            raise SystemExit(f"{task.ref(k)} is not input-needed (status: {task.status(issue, {})})")
        print(json.dumps(render_decision_card(issue, card, mode=a.mode), indent=2))
    elif a.cmd == "reply":
        out = write_reply_to_github(
            a.text,
            task_ref=a.ref,
            channel=a.channel,
            thread_ts=a.thread_ts,
            reply_ts=a.reply_ts,
            user=a.user,
            permalink=a.permalink,
            dry_run=a.dry_run,
        )
        print(json.dumps(out, indent=2))
    elif a.cmd == "resolve-thread":
        issue = find_issue_by_thread(a.channel, a.thread_ts, repo_name=a.repo)
        if issue is None:
            raise SystemExit(f"No issue linked to {a.channel}/{a.thread_ts}")
        k = task.key(issue)
        thread_info = extract_slack_thread(issue.get("body"))
        card_info = extract_slack_card(issue.get("body"))
        print(json.dumps({
            "ref": task.ref(k),
            "number": issue["number"],
            "url": issue_url(issue),
            "title": issue["title"],
            "status": effective_status(issue),
            "slack_thread": {"channel": thread_info[0], "ts": thread_info[1]} if thread_info else None,
            "slack_card": {"channel": card_info[0], "ts": card_info[1]} if card_info else None,
        }, indent=2))
    elif a.cmd == "render-tracker":
        print(render_tracker_markdown(task.issues(), task.claims(), owner=a.owner, api=task.api))
    elif a.cmd == "render-decisions-todo":
        if a.format == "json":
            print(json.dumps(collect_decision_todos(task.issues(), api=task.api), indent=2))
        else:
            print(render_decisions_todo_markdown(task.issues(), owner=a.owner, api=task.api))
    elif a.cmd == "sync-reminders":
        out = sync_decision_reminders(
            task.issues(),
            due_in=a.due_in,
            dry_run=a.dry_run,
            api=task.api,
        )
        print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
