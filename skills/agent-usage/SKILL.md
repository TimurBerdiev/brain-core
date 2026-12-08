---
name: agent-usage
description: Refresh the subscription limits of the agent engines (Antigravity, Claude Code, Codex) and publish them for the Boss app's Usage tab. Use after any run that used a model on the agent machine, when the owner asks how much quota is left, or before choosing an engine for a long run.
---

# Agent usage

`scripts/collect-usage.py` reads what is left of each engine's subscription on the machine where the engines are signed in (the agent machine) and writes a sanitized snapshot: `~/.config/boss-usage/usage.json` there, and with `--publish` `usage.json` on the home repo's `agent-state` branch, which the [Boss app](../../boss/README.md) reads ("Usage"). It reads the engines listed under `workers:` in `workers.yaml` whose `cli` it knows (`agy`, `claude`, `codex`), and publishes them under the keys Boss expects (`antigravity`, `claude-code`, `codex`). It takes about a minute (Antigravity is the slow part).

**When:** after every run that used a model on the agent machine, whenever someone asks about quota, and before a dispatcher picks an engine if the snapshot is old. Several runs ending together need one refresh.

## Run it

On the agent machine, from the workspace, with its login-shell environment:

```bash
python3 scripts/collect-usage.py --publish        # --repo owner/name to publish elsewhere than origin
```

A copy run outside the workspace (say, fetched by a CI job) has no origin to go by: it publishes to the repo this machine published to last (`~/.config/boss-usage/repo`), or needs `--repo`.

From a remote session, launch it the way the workspace launches anything that outlives one call (its run launcher, detached, with a ~5 min time limit), then read the last line of the log: each provider's window count and error. The full snapshot stays in `~/.config/boss-usage/usage.json`.

**Never run it under the launcher's `antigravity` lock.** The collector takes that lock itself (`$AGENT_RUNS/.lock-antigravity`, default `~/agent-runs`) without waiting; if the lock is held it treats Antigravity as busy and skips it.

## What each provider costs and shows

| Engine | How it is read | Cost | Windows |
|---|---|---|---|
| Codex | `codex app-server` `account/rateLimits/read` | none | 5 hours, weekly |
| Antigravity | `/usage` in the agy TUI, in a private tmux server (`tmux -L boss-usage`), from `~/.cache/boss-usage/agy` | none (no model turn) | per model group; weekly and 5 hours |
| Claude Code | the OAuth usage endpoint; if it refuses a `setup-token`, one `claude --model haiku -p 'Reply with: ok' --output-format stream-json --verbose` turn and its `rate_limit_event` | a tiny Haiku turn | 5 hours, 7 days |

## Rules

- **One agy at a time.** If `agy` is running or the `antigravity` lock is held, the collector does not start a second one. It keeps Antigravity's last measurement and says why in `error`. Re-run after that run ends.
- **Unknown is not zero.** A provider that could not be read keeps its last numbers and `observed_at`; Boss shows them as stale. Never fill in a number by hand, and never infer quota from an exit code.
- **Nothing private leaves the machine.** The agy screen (it shows the account email) and tokens are never printed or published; only the whitelisted fields go out.
- **No paid overages.** Never turn on paid overage or extra credits on any engine to make a run fit.
- If a reader breaks after a CLI update (the agy screen changes, or no `rate_limit_event` arrives), the provider shows an error. Look at the screen by hand, then fix the parser in `core/scripts/collect-usage.py` and its tests (`core/scripts/test_collect_usage.py`).
