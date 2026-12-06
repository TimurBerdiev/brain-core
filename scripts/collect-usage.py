#!/usr/bin/env python3
"""Measure the agent engines' subscription limits and publish a whitelist-only GitHub snapshot.

  collect-usage.py [--publish] [--repo owner/name] [--state-dir DIR]

Run it on the machine where the engines are signed in, with its login-shell environment.
It reads each engine in workers.yaml whose `cli` it knows (agy -> Antigravity, claude -> Claude
Code, codex -> Codex; all three when there is no workers.yaml), writes <state-dir>/usage.json and,
with --publish, `usage.json` on the `agent-state` branch of the home repo (the workspace's
`origin`), which the Boss app's Usage tab reads.

No credential exports, paid overages, or automatic account changes. Codex and Antigravity
are read without a model turn; Claude needs one tiny Haiku turn when its usage endpoint
refuses the machine's token. The state branch is separate from main.
See core/skills/agent-usage/SKILL.md for how and when.
"""
import argparse
import base64
import datetime as dt
import json
import os
import re
import fcntl
from pathlib import Path
import selectors
import subprocess
import time
import urllib.error
import urllib.request


def iso(value=None):
    return dt.datetime.fromtimestamp(value or time.time(), dt.timezone.utc).isoformat().replace("+00:00", "Z")


def number(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 100:
        return value
    return None


def codex():
    """Official app-server RPC; never starts a thread or a model turn."""
    p = subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    def send(obj):
        p.stdin.write((json.dumps(obj) + "\n").encode()); p.stdin.flush()
    selector = selectors.DefaultSelector()
    selector.register(p.stdout, selectors.EVENT_READ)
    buf = b""
    try:
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "boss-usage", "version": "1.0"}}})
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if not selector.select(timeout=1):
                continue
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                raise RuntimeError("Codex app-server ended before returning usage")
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                obj = json.loads(line)
                if obj.get("id") == 1:
                    if "error" in obj: raise RuntimeError("Codex app-server initialization failed")
                    send({"method": "initialized"})
                    send({"id": 2, "method": "account/rateLimits/read"})
                elif obj.get("id") == 2:
                    if "error" in obj: raise RuntimeError("Codex usage unavailable; check its sign-in on this machine")
                    return normalize_codex(obj["result"])
        raise TimeoutError("Codex usage request timed out")
    finally:
        selector.close()
        p.terminate()
        try: p.wait(timeout=5)
        except subprocess.TimeoutExpired: p.kill(); p.wait()


def normalize_codex(result):
    buckets = result.get("rateLimitsByLimitId") or {"codex": result.get("rateLimits") or {}}
    windows = []
    balances = []
    reached = result.get("ordinaryUsageAllowed") is False
    for key, bucket in buckets.items():
        reached = reached or bool(bucket.get("rateLimitReachedType")) or bucket.get("spendControlReached") is True
        for label in ("primary", "secondary"):
            w = bucket.get(label)
            if not isinstance(w, dict): continue
            minutes = w.get("windowDurationMins")
            windows.append({"name": str(bucket.get("limitName") or key)[:80] + " · " + label,
                            "used_percent": number(w.get("usedPercent")),
                            "window_minutes": minutes if isinstance(minutes, int) and minutes > 0 else None,
                            "resets_at": iso(w["resetsAt"]) if isinstance(w.get("resetsAt"), (int, float)) and w["resetsAt"] > 0 else ""})
        c = bucket.get("credits") or {}
        balance = c.get("balance")
        if c.get("unlimited"): balances.append("unlimited")
        elif balance is not None:
            try: balances.append(str(float(balance)))
            except (ValueError, TypeError): pass
    return {"source": "codex app-server account/rateLimits/read", "auth_state": "authenticated",
            "windows": windows, "credits": ", ".join(dict.fromkeys(balances)) or None, "quota_reached": reached}


def claude():
    """Use the same first-party OAuth usage endpoint as Claude Code's /usage command.

    setup-token credentials may lack the scope for this endpoint; report that honestly.
    """
    token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "")
    token_file = Path.home() / ".config/claude-code/oauth-token"
    if not token and token_file.is_file():
        # A profile may export it only to login shells; a remote exec is often not one.
        token = token_file.read_text().strip()
        if token: os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = token  # for the probe's `claude` too
    credentials = Path.home() / ".claude/.credentials.json"
    if credentials.exists():
        try: token = json.loads(credentials.read_text()).get("claudeAiOauth", {}).get("accessToken") or token
        except (ValueError, OSError): pass
    if not token:
        return {"auth_state": "not_authenticated", "source": "Claude Code /usage", "error": "Sign in to Claude Code on this machine to measure usage", "windows": []}
    try:
        return claude_usage_endpoint(token)
    except PermissionError:
        # A setup-token runs agents but may not read /usage: ask one tiny turn for its rate-limit event.
        return claude_probe()


def claude_usage_endpoint(token):
    request = urllib.request.Request("https://api.anthropic.com/api/oauth/usage", headers={
        "Authorization": "Bearer " + token, "anthropic-beta": "oauth-2025-04-20", "User-Agent": "boss-usage/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
    except urllib.error.HTTPError as e:
        # 401/403: the setup-token lacks the scope; 429: the endpoint throttles. Either way, probe instead.
        raise PermissionError("HTTP " + str(e.code)) from None
    return normalize_claude(data)


def normalize_claude(data):
    durations = {"five_hour": 300, "seven_day": 10080}
    windows = []
    for key, value in data.items():
        if not isinstance(value, dict) or "utilization" not in value: continue
        minutes = durations.get(key, 10080 if key.startswith("seven_day_") else None)
        windows.append({"name": key.replace("_", " "), "used_percent": number(value.get("utilization")),
                        "window_minutes": minutes, "resets_at": value.get("resets_at") or ""})
    return {"source": "Claude Code /usage", "auth_state": "authenticated", "windows": windows}


def claude_probe():
    """One Haiku turn; Claude Code reports the subscription windows in its rate_limit_event."""
    workdir = Path.home() / ".cache/boss-usage/claude"
    workdir.mkdir(parents=True, exist_ok=True)
    p = subprocess.run(["claude", "--model", "haiku", "-p", "Reply with: ok", "--output-format", "stream-json", "--verbose"],
                       cwd=workdir, capture_output=True, text=True, timeout=120)
    for line in p.stdout.splitlines():
        try: obj = json.loads(line)
        except ValueError: continue
        if obj.get("type") == "rate_limit_event" and isinstance(obj.get("rate_limit_info"), dict):
            return normalize_claude_event(obj["rate_limit_info"])
    raise RuntimeError("Claude Code returned no rate-limit event; check its sign-in on this machine")


def normalize_claude_event(info):
    durations = {"five_hour": 300, "seven_day": 10080}
    found = info.get("unifiedWindows") if isinstance(info.get("unifiedWindows"), dict) else {}
    if not found and info.get("rateLimitType"):
        found = {info["rateLimitType"]: info}
    windows, reached = [], False
    for key, w in found.items():
        if not isinstance(w, dict): continue
        util = w.get("utilization")
        used = number(round(util * 100, 1)) if isinstance(util, (int, float)) and not isinstance(util, bool) else None
        reset = w.get("resetsAt")
        reached = reached or w.get("status") not in (None, "allowed", "allowed_warning")
        windows.append({"name": str(key).replace("_", " ")[:80], "used_percent": used,
                        "window_minutes": durations.get(key, 10080 if str(key).startswith("seven_day") else None),
                        "resets_at": iso(reset) if isinstance(reset, (int, float)) and reset > 0 else ""})
    return {"source": "Claude Code rate_limit_event (one Haiku turn)", "auth_state": "authenticated",
            "windows": windows, "quota_reached": reached}


# Where a run launcher keeps its locks: `.lock-antigravity` is held while an agy run is going.
RUNS_DIR = Path(os.environ.get("AGENT_RUNS") or os.environ.get("SPRITE_RUNS") or Path.home() / "agent-runs")


def antigravity():
    """Read /usage in the agy TUI. Only one agy may run at a time (its file-based OAuth
    token can be corrupted), so take the run launcher's `antigravity` lock without waiting:
    when a run holds it, keep the last measurement rather than start a second agy."""
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    with (RUNS_DIR / ".lock-antigravity").open("w") as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise RuntimeError("Antigravity run in progress; kept the last measurement") from None
        # Holding the lock, any agy left in our private tmux server is an orphan of a killed
        # collector (e.g. a launcher's time limit); it would block every later reading.
        subprocess.run(["tmux", "-L", "boss-usage", "kill-server"], capture_output=True)
        for _ in range(10):  # agy can take a few seconds to exit after its tmux server goes
            if subprocess.run(["pgrep", "-x", "agy"], capture_output=True).returncode: break
            time.sleep(1)
        else:
            raise RuntimeError("Antigravity is running; kept the last measurement")
        (RUNS_DIR / ".lock-antigravity.owner").write_text("usage-collector\n")
        screen = agy_usage_screen()
    return parse_agy_usage(screen, time.time())


def agy_usage_screen(timeout=50):
    """Start agy in a private tmux server, type /usage, return the screen text (never exported)."""
    workdir = Path.home() / ".cache/boss-usage/agy"
    workdir.mkdir(parents=True, exist_ok=True)
    tmux = ["tmux", "-L", "boss-usage"]
    session = "usage-%d" % os.getpid()
    def screen():
        p = subprocess.run(tmux + ["capture-pane", "-p", "-t", session], capture_output=True, text=True)
        return p.stdout if p.returncode == 0 else ""
    def keys(*k): subprocess.run(tmux + ["send-keys", "-t", session, *k], capture_output=True)
    def wait(done, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            s = screen()
            if done(s): return s
            time.sleep(1)
        return ""
    subprocess.run(tmux + ["new-session", "-d", "-s", session, "-x", "200", "-y", "60", "-c", str(workdir), "agy"], check=True)
    try:
        s = wait(lambda s: "for shortcuts" in s or "Do you trust" in s, timeout)
        if "Do you trust" in s:  # first start in this folder: the highlighted answer is "Yes, I trust"
            keys("Enter"); s = wait(lambda s: "for shortcuts" in s, timeout)
        if not s: raise RuntimeError("Antigravity did not reach its prompt; check its sign-in on this machine")
        keys("/usage"); time.sleep(1); keys("Enter")
        ready = lambda s: "Models & Quota" in s and len(re.findall(r"Limit Remaining", s)) >= 2 and \
            len(re.findall(r"Refreshes in|Quota available|Quota exhausted", s)) >= len(re.findall(r"Limit Remaining", s))
        if not wait(ready, timeout): raise RuntimeError("Antigravity /usage did not show quotas")
        time.sleep(2)
        return screen()
    finally:
        keys("Escape"); time.sleep(1); keys("C-c"); time.sleep(1); keys("C-c"); time.sleep(2)
        subprocess.run(tmux + ["kill-server"], capture_output=True)


def duration_seconds(text):
    units = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(int(n) * units[u] for n, u in re.findall(r"(\d+)\s*([dhms])", text))


def group_name(heading):
    words = heading.split()[:-1]  # drop "MODELS"
    return " ".join("and" if w == "AND" else w if w in ("GPT", "AI") else w.capitalize() for w in words)


def parse_agy_usage(text, now):
    windows, group, current = [], None, None
    for raw in text.splitlines():
        line = raw.strip(" │┃└")
        if re.fullmatch(r"[A-Z0-9][A-Z0-9 &/.-]* MODELS", line):
            group = group_name(line); current = None
        elif group and (m := re.fullmatch(r"(Weekly|Five Hour) Limit Remaining", line)):
            current = {"name": group + " · " + ("weekly" if m.group(1) == "Weekly" else "5 hours"),
                       "used_percent": None, "window_minutes": 10080 if m.group(1) == "Weekly" else 300, "resets_at": ""}
            windows.append(current)
        elif current and (m := re.search(r"([\d.]+)%\s*$", line)) and current["used_percent"] is None:
            current["used_percent"] = number(round(100 - float(m.group(1)), 2))
        elif current and line.startswith("Refreshes in"):
            seconds = duration_seconds(line)
            current["resets_at"] = iso(now + seconds) if seconds else ""
    if not windows: raise RuntimeError("Antigravity /usage showed no quota windows")
    reached = any(w["used_percent"] is not None and w["used_percent"] >= 100 for w in windows)
    return {"source": "Antigravity /usage", "auth_state": "authenticated", "windows": windows, "credits": None, "quota_reached": reached}


ROOT = Path(__file__).resolve().parents[2]  # <workspace>/core/scripts/collect-usage.py
# cli -> (provider key the Boss app expects, reader below), in snapshot order
ENGINES = {"agy": ("antigravity", "antigravity"), "claude": ("claude-code", "claude"), "codex": ("codex", "codex")}


def engines(root=ROOT):
    """The CLIs to read: those in workers.yaml's `workers:` that have a reader (all, without the file)."""
    path = Path(root) / "workers.yaml"
    if not path.exists():
        return list(ENGINES)
    found, section = set(), None
    for line in path.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            section = line.split(":", 1)[0].strip()
        elif section == "workers" and (m := re.fullmatch(r"\s+cli:\s*['\"]?([\w.-]+)['\"]?\s*(#.*)?", line)):
            found.add(m.group(1))
    return [cli for cli in ENGINES if cli in found]


def collect(previous=None, root=ROOT):
    previous = {p["key"]: p for p in (previous or {}).get("providers", [])}
    providers = []
    for cli in engines(root):
        key, reader = ENGINES[cli]
        adapter = globals()[reader]
        old = previous.get(key, {})
        try:
            fresh = adapter()
            successful = bool(fresh.get("windows")) and not fresh.get("error")
            provider = {"key": key, **fresh, "observed_at": iso() if successful else old.get("observed_at", ""), "checked_at": iso()}
            if not successful and old.get("windows"):
                provider["windows"] = old["windows"]
        except Exception as error:
            # Exception text can carry URLs/tokens. Only controlled messages above are exported.
            message = str(error) if isinstance(error, (RuntimeError, TimeoutError)) else type(error).__name__ + ": quota refresh failed"
            provider = {"key": key, "source": old.get("source", key), "auth_state": old.get("auth_state", "unknown"),
                        "windows": old.get("windows", []), "observed_at": old.get("observed_at", ""), "checked_at": iso(), "error": message}
        providers.append(provider)
    return {"schema_version": 1, "generated_at": iso(), "providers": providers}


def api(repo, path, method="GET", data=None):
    cmd = ["gh", "api", "repos/" + repo + "/" + path, "--method", method]
    if data is not None: cmd += ["--input", "-"]
    p = subprocess.run(cmd, input=json.dumps(data) if data is not None else None,
                       text=True, capture_output=True, timeout=40)
    if p.returncode: raise RuntimeError("GitHub state request failed")
    return json.loads(p.stdout)


def home_repo(state_dir, root=ROOT):
    """The workspace's GitHub origin; else the repo this machine published to last (a copy of the
    script run outside the workspace, e.g. fetched by a CI job, still knows where to publish)."""
    url = subprocess.run(["git", "-C", str(root), "remote", "get-url", "origin"],
                         capture_output=True, text=True).stdout.strip()
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url)
    if m: return m.group(1)
    try: last = (Path(state_dir) / "repo").read_text().strip()
    except OSError: last = ""
    if re.fullmatch(r"[\w.-]+/[\w.-]+", last): return last
    raise RuntimeError("No GitHub origin for the workspace; pass --repo owner/name")


def publish(repo, snapshot):
    ref = "agent-state"
    # A new orphan branch contains only the sanitized snapshot, never workspace files.
    try:
        previous = api(repo, "contents/usage.json?ref=" + ref)
    except RuntimeError:
        # Only create after separately confirming the branch does not exist (404).
        check = subprocess.run(["gh", "api", "repos/" + repo + "/git/ref/heads/" + ref], capture_output=True, text=True, timeout=40)
        if check.returncode == 0: raise RuntimeError("Cannot read existing usage.json; refusing to replace state")
        if "404" not in check.stderr: raise RuntimeError("Cannot check state branch")
        tree = api(repo, "git/trees", "POST", {"tree": [{"path": "usage.json", "mode": "100644", "type": "blob", "content": json.dumps(snapshot, indent=2) + "\n"}]})
        commit = api(repo, "git/commits", "POST", {"message": "Initialize sanitized agent usage", "tree": tree["sha"], "parents": []})
        api(repo, "git/refs", "POST", {"ref": "refs/heads/" + ref, "sha": commit["sha"]})
        return
    api(repo, "contents/usage.json", "PUT", {"branch": ref, "sha": previous["sha"], "message": "Refresh agent subscription usage",
        "content": base64.b64encode((json.dumps(snapshot, indent=2) + "\n").encode()).decode()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=Path.home() / ".config/boss-usage")
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--repo", help="owner/name for --publish (default: the workspace's origin)")
    args = parser.parse_args()
    args.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (args.state_dir / "collector.lock").open("w") as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: return
        path = args.state_dir / "usage.json"
        try: old = json.loads(path.read_text())
        except (OSError, ValueError): old = {}
        snapshot = collect(old)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(snapshot, indent=2) + "\n"); temp.chmod(0o600); temp.replace(path)
        if args.publish:
            repo = args.repo or home_repo(args.state_dir)
            publish(repo, snapshot)
            (args.state_dir / "repo").write_text(repo + "\n")
        print(json.dumps({"providers": [{"key": p["key"], "windows": len(p["windows"]), "error": p.get("error", "")} for p in snapshot["providers"]]}))


if __name__ == "__main__":
    import signal
    def on_term(*_): raise SystemExit(124)  # a time limit's SIGTERM still runs agy_usage_screen()'s cleanup
    signal.signal(signal.SIGTERM, on_term)
    main()
