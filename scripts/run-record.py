#!/usr/bin/env python3
"""Publish an agent run's record to the `runs` branch of the repo it belongs to.

  run-record.py start  <run-dir> --repo owner/name
  run-record.py finish <run-dir> --repo owner/name

Called by the workspace's run launcher at the start and the end of a run it was asked to record
(format: core/boss/README.md, "Run records"). <run-dir> holds what the launcher wrote: `cmd`
(NUL-separated argv), `started`, `timeout`, `title` (optional), and at the end `exit`, `ended`, `stopped` (if stopped).
Writes runs/<id>.json and the newest-first runs/index.json that the Boss app lists, and on finish,
for a run that names the commit it tested, a commit status `agents/<kind>`. The agent's own verdict
comes from <run-dir>/result.json ($RUN_RESULT); only its known fields are kept, trimmed, so a record
never carries raw logs. A run for one task (AGENT_TASK_NUMBER in its environment, e.g. `81` or `app#81`, an
issue of --repo) gets that task's title, and at the end its new status; without a `report` from the agent,
the task's last comment written during the run (the agent's Log comment) is its report.
Publishing problems are reported and never fail the run.
"""
import argparse
import base64
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys

BRANCH = "runs"
INDEX_SIZE = 200
REPORT_LIMIT = 2000
RESULTS = {"passed", "failed", "blocked", "skipped"}
CHECK_RESULTS = {"pass", "fail", "blocked", "skip"}
COMMIT_STATE = {"passed": "success", "failed": "failure", "blocked": "error", "error": "error",
                "timeout": "error", "stopped": "error"}
ENGINES = {"agy": "antigravity", "codex": "codex", "claude": "claude-code"}


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read(run_dir, name):
    path = Path(run_dir) / name
    return path.read_text().strip() if path.exists() else ""


def text(value, limit):
    value = " ".join(str(value).split()) if value is not None else ""
    return value[:limit]


def report_text(value, limit=REPORT_LIMIT):
    """Markdown a person reads: line breaks kept, control characters and runs of blank lines dropped."""
    if not value:
        return ""
    value = re.sub(r"<!--.*?-->", "", str(value).replace("\r\n", "\n"), flags=re.S)
    value = re.sub(r"[^\S\n]+\n", "\n", re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", value))
    value = re.sub(r"\n{3,}", "\n\n", value).strip()
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def seconds(limit):
    """'210m' / '2h' / '150s' / '90' -> seconds (timeout(1) syntax), None if unreadable."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([smhd]?)", limit or "")
    if not m:
        return None
    return int(float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)])


def engine_of(argv):
    """The agent engine and model a command runs, if it is one of ours."""
    for i, arg in enumerate(argv):
        name = os.path.basename(arg)
        if name in ENGINES:
            model = None
            for j in range(i + 1, len(argv) - 1):
                if argv[j] in ("--model", "-m"):
                    model = argv[j + 1]
                    break
            return ENGINES[name], model
    return None, None


def clean_result(raw):
    """Keep only the documented fields of an agent's result.json, trimmed."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    if raw.get("status") in RESULTS:
        out["status"] = raw["status"]
    if raw.get("summary"):
        out["summary"] = text(raw["summary"], 200)
    if raw.get("title"):
        out["title"] = text(raw["title"], 120)
    if raw.get("report"):
        out["report"] = report_text(raw["report"])
    target = raw.get("target")
    if isinstance(target, dict):
        t = {k: text(target[k], 80) for k in ("ref", "sha", "env") if target.get(k)}
        if "sha" in t and not re.fullmatch(r"[0-9a-f]{7,40}", t["sha"]):
            del t["sha"]
        if t:
            out["target"] = t
    checks = []
    for c in raw.get("checks") or []:
        if isinstance(c, dict) and c.get("name") and c.get("result") in CHECK_RESULTS:
            item = {"name": text(c["name"], 80), "result": c["result"]}
            if c.get("note"):
                item["note"] = text(c["note"], 300)
            checks.append(item)
    if checks:
        out["checks"] = checks[:50]
    links = [{"label": text(l.get("label") or l["url"], 60), "url": text(l["url"], 500)}
             for l in raw.get("links") or []
             if isinstance(l, dict) and str(l.get("url", "")).startswith("https://")]
    if links:
        out["links"] = links[:10]
    issues = [text(i, 60) for i in raw.get("issues") or [] if re.fullmatch(r"[\w.-]*#\d+", str(i))]
    if issues:
        out["issues"] = issues[:20]
    return out


def final_status(exit_code, stopped, result):
    if stopped:
        return "stopped"
    if exit_code == "124":
        return "timeout"
    if result.get("status"):
        return result["status"]
    return "done" if exit_code == "0" else "error"


def build_record(run_dir, repo, phase, host=None):
    run_dir = Path(run_dir)
    run_id = run_dir.name
    argv = [a for a in (run_dir / "cmd").read_bytes().split(b"\0") if a] if (run_dir / "cmd").exists() else []
    argv = [a.decode(errors="replace") for a in argv]
    engine, model = engine_of(argv)
    started = read(run_dir, "started") or now()
    limit = read(run_dir, "timeout")
    rec = {"v": 1, "id": run_id, "kind": re.sub(r"-\d{8}-\d{6}-[0-9a-f]+$", "", run_id), "repo": repo,
           "status": "running", "started": started, "limit": limit, "host": host or os.uname().nodename}
    if seconds(limit):
        start = datetime.datetime.strptime(started, "%Y-%m-%dT%H:%M:%SZ")
        rec["deadline"] = (start + datetime.timedelta(seconds=seconds(limit))).strftime("%Y-%m-%dT%H:%M:%SZ")
    if engine:
        rec["engine"] = engine
    if model:
        rec["model"] = model
    for name, limit in (("task", 60), ("title", 120)):
        if read(run_dir, name):
            rec[name] = text(read(run_dir, name), limit)
    if phase == "finish":
        result = {}
        try:
            result = clean_result(json.loads(read(run_dir, "result.json") or "{}"))
        except ValueError:
            rec["note"] = "result.json was not valid JSON"
        exit_code = read(run_dir, "exit")
        rec.update(result)
        rec["status"] = final_status(exit_code, (run_dir / "stopped").exists(), result)
        rec["ended"] = read(run_dir, "ended") or now()
        if exit_code.isdigit():
            rec["exit"] = int(exit_code)
    return rec


def index_entry(rec):
    keep = ("id", "kind", "status", "started", "ended", "deadline", "title", "task", "task_status", "summary",
            "target", "engine")
    return {k: rec[k] for k in keep if k in rec}


def merge_index(index, rec):
    runs = [r for r in (index or {}).get("runs", []) if r.get("id") != rec["id"]]
    runs.insert(0, index_entry(rec))
    runs.sort(key=lambda r: r.get("started", ""), reverse=True)
    return {"v": 1, "updated": now(), "runs": runs[:INDEX_SIZE]}


# --- GitHub (through the `gh` CLI, signed in on the agent machine) ---

def gh(method, path, body=None, ok_missing=False):
    cmd = ["gh", "api", "-X", method, path]
    if body is not None:
        cmd += ["--input", "-"]
    p = subprocess.run(cmd, input=json.dumps(body) if body is not None else None,
                       capture_output=True, text=True)
    if p.returncode:
        if ok_missing and "404" in (p.stdout + p.stderr):
            return None
        raise RuntimeError(f"gh api {method} {path}: {(p.stdout + p.stderr).strip()[:300]}")
    return json.loads(p.stdout) if p.stdout.strip() else {}


def ensure_branch(repo):
    if gh("GET", f"repos/{repo}/branches/{BRANCH}", ok_missing=True) is not None:
        return
    readme = ("# Agent runs\n\nRecords of agent runs (release, deep test, ...), written by "
              "`scripts/run-record.py` (Brain Core) and listed by the Boss app. `runs/index.json` is the "
              "newest-first list; `runs/<id>.json` is one run. Don't build on or merge this branch.\n")
    blob = gh("POST", f"repos/{repo}/git/blobs", {"content": readme, "encoding": "utf-8"})
    tree = gh("POST", f"repos/{repo}/git/trees", {"tree": [{"path": "README.md", "mode": "100644",
                                                           "type": "blob", "sha": blob["sha"]}]})
    commit = gh("POST", f"repos/{repo}/git/commits", {"message": "Start the runs branch", "tree": tree["sha"],
                                                      "parents": []})
    gh("POST", f"repos/{repo}/git/refs", {"ref": f"refs/heads/{BRANCH}", "sha": commit["sha"]})


def get_file(repo, path):
    f = gh("GET", f"repos/{repo}/contents/{path}?ref={BRANCH}", ok_missing=True)
    if not f:
        return None, None
    return json.loads(base64.b64decode(f["content"])), f["sha"]


def put_file(repo, path, data, message, sha):
    body = {"message": message, "branch": BRANCH,
            "content": base64.b64encode((json.dumps(data, indent=1) + "\n").encode()).decode()}
    if sha:
        body["sha"] = sha
    gh("PUT", f"repos/{repo}/contents/{path}", body)


def task_number(ref):
    m = re.fullmatch(r"(?:[\w.-]*#)?(\d+)", ref or "")
    return m.group(1) if m else None


def task_status(issue):
    """The task's status after the run: done / dropped when closed, else its status label."""
    if issue.get("state") == "closed":
        return "dropped" if issue.get("state_reason") == "not_planned" else "done"
    labels = [l.get("name", "") for l in issue.get("labels") or []]
    for status in ("input-needed", "in-review", "on-hold", "backlog", "ready"):
        if status in labels:
            return "input-needed" if status == "in-review" else status
    return "ready"


def describe_task(run_dir, repo, ref):
    """At start: remember the task's ref and title in the run dir, so both phases' records carry them."""
    number = task_number(ref)
    if not number:
        return
    (Path(run_dir) / "task").write_text(ref)
    if not read(run_dir, "title"):
        issue = gh("GET", f"repos/{repo}/issues/{number}")
        (Path(run_dir) / "title").write_text(text(issue.get("title"), 120))


def task_outcome(repo, rec):
    """At the end of a task run: the task's new status, and its comment from the run window as the report."""
    number = task_number(rec.get("task"))
    if not number:
        return
    rec["task_status"] = task_status(gh("GET", f"repos/{repo}/issues/{number}"))
    if rec.get("report"):
        return
    comments = gh("GET", f"repos/{repo}/issues/{number}/comments?since={rec['started']}&per_page=100") or []
    mine = [c for c in comments if c.get("created_at", "") >= rec["started"]
            and not c.get("body", "").lstrip().startswith(("<!-- answer", "<!-- question"))]
    if mine:
        rec["report"] = report_text(mine[-1].get("body"))
        url = mine[-1].get("html_url", "")
        if url.startswith("https://"):
            rec["links"] = [{"label": "Task log", "url": url}] + (rec.get("links") or [])[:9]


def publish(repo, rec):
    ensure_branch(repo)
    _, sha = get_file(repo, f"runs/{rec['id']}.json")
    put_file(repo, f"runs/{rec['id']}.json", rec, f"{rec['id']}: {rec['status']}", sha)
    for attempt in range(5):   # index.json is shared by every run: re-read and retry on a race
        index, sha = get_file(repo, "runs/index.json")
        try:
            put_file(repo, "runs/index.json", merge_index(index, rec), f"index: {rec['id']} {rec['status']}", sha)
            return
        except RuntimeError as error:
            if attempt == 4 or not re.search(r"\b(409|422)\b|does not match", str(error)):
                raise


def commit_status(repo, rec):
    sha = (rec.get("target") or {}).get("sha")
    state = COMMIT_STATE.get(rec["status"])
    if not sha or not state or len(sha) < 40:
        return
    url = (rec.get("links") or [{}])[0].get("url") or f"https://github.com/{repo}/blob/{BRANCH}/runs/{rec['id']}.json"
    gh("POST", f"repos/{repo}/statuses/{sha}", {"state": state, "context": f"agents/{rec['kind']}", "target_url": url,
                                                "description": text(rec.get("summary") or rec["status"], 140)})


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=["start", "finish"])
    parser.add_argument("run_dir")
    parser.add_argument("--repo", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        sys.exit(f"bad repo: {args.repo}")
    ref = os.environ.get("AGENT_TASK_NUMBER", "")
    try:
        if args.phase == "start" and ref:
            describe_task(args.run_dir, args.repo, ref)
    except RuntimeError as error:
        print(f"run-record: task {ref}: {error}", file=sys.stderr)
    rec = build_record(args.run_dir, args.repo, args.phase)
    try:
        if args.phase == "finish":
            task_outcome(args.repo, rec)
    except RuntimeError as error:
        print(f"run-record: task {rec.get('task')}: {error}", file=sys.stderr)
    try:
        publish(args.repo, rec)
        if args.phase == "finish":
            commit_status(args.repo, rec)
    except RuntimeError as error:
        print(f"run-record: {error}", file=sys.stderr)
        sys.exit(1)
    print(f"run-record: {rec['id']} {rec['status']} -> {args.repo}@{BRANCH}")


if __name__ == "__main__":
    main()
