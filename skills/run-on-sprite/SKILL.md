---
name: run-on-sprite
description: Run commands and agents (Claude Code, Codex, Antigravity) on the workspace's Sprites (Fly.io; the lanes in workers.yaml) from a cloud session or scheduled task without the Sprite falling asleep mid-run. Use for anything launched on a Sprite that outlives one call (scheduled jobs, orchestrator workers, one-off jobs): launching detached with keep-awake and a time limit, one agent per Sprite, checking status and logs, stopping.
---

# Run on a Sprite

A [Sprite](https://sprites.dev) is a small persistent Linux VM on Fly.io. The workspace's Sprites are the `lanes:` in `workers.yaml` (org: `sprites.org`); the first is the **home lane**, the others are copies of it (`scripts/lane-clone.sh`). Everything here applies to each of them. The workspace's `CLAUDE.md` (or its `orchestrator-jobs` skill) adds what is its own: names, engines' flags, its scheduled jobs.

**A Sprite pauses about 30 s after its last connection closes, and everything on it freezes** until someone connects again; background processes, CPU use and output to a file don't count as activity. A detached run with nobody connected therefore just stops, for hours.

So anything that outlives your connection goes through `scripts/sprite-run.sh`. While the command runs, a heartbeat keeps a Sprite task registered (the Tasks API on `/.sprite/api.sock`), which holds the Sprite awake; it ends with the command, and expires 5 min after the last refresh if the run is killed. Never launch long work with a bare `nohup`/`setsid` or `&`.

## Reaching the Sprite

- **Cloud session or scheduled task:** the Sprites connector's `exec` with the lane's Sprite name. One call times out after ~60 s and its outcome is then unknown, so keep every call under ~50 s and check what happened before repeating one. To wait, use a bounded loop inside one call (`for i in $(seq 9); do ...; sleep 5; done`) or a few calls minutes apart, never one long call. A process the call starts (even `tmux new-session -d`) dies when the call ends, so anything that must outlive it goes through `sprite-run.sh start`.
- **Machine with the `sprite` CLI:** `sprite exec -o <org> -s <sprite> --no-stdin --dir <checkout> -- <command>`.
- Connector `exec` is not a login shell, so `~/.profile` is not read. `sprite-agent.py` loads the engines' tokens itself (`CLAUDE_CODE_OAUTH_TOKEN` from `~/.config/claude-code/oauth-token`, plus `sprites.env_files`); anything else that needs the login environment runs under `bash -lc`.
- **The checkout.** Each Sprite has a clean clone of the workspace on its working branch (the recovery checkout, e.g. `~/<workspace>`). Bring it up to date first and change nothing else there: `cd ~/<workspace> && git pull --ff-only -q`. Agents never work in it: `sprite-agent.py` gives each run its own clones.
- **Reading an interactive CLI's screen** (e.g. `/usage` in `agy` or `claude`): `sprite-run.sh start <name> --timeout 5m --lock <engine> --` a script that runs the CLI in a detached `tmux` session (`-x 200 -y 60`), types with `tmux send-keys`, waits, and prints `tmux capture-pane -p`; read its log in a later call. Run it in a folder the CLI already trusts, and start `claude --permission-mode default` (a bypass-mode confirmation defaults to exit).

## Launch

```bash
scripts/sprite-run.sh start <name> --timeout <limit> [--lock <key>]... [--record <owner/repo>] -- <command...>
```

It prints the run id (`<name>-<date>-<time>-<hex>`) and returns at once. `<name>` is lowercase letters, digits and dashes (`release`, `orchestrator`, `dev-81`). Always set a `--timeout` that fits the job (default 3h); the command gets TERM at the limit, KILL a minute later. `--lock <key>` refuses a second run with the same key while one is going (`busy: lock ... is held by run <id>`, exit 75). `--record <owner/repo>` lists the run in the Boss app (**Run records**, below): use it for every run whose result someone should see, with the repo the run is about.

Agents always run through `scripts/sprite-agent.py`, so each gets its own clones (the workspace plus `--repo` entries from `repos.yaml`) and a private `AGENT_RUN_DIR`/`TMPDIR`. Every agent run takes `--lock lane` (one agent per Sprite) plus its engine's lock where the engine needs one. Engines and models come from `workers.yaml` (`workers:`, `jobs:`); normally the [orchestrator](../orchestrator/SKILL.md) launches them:

| Engine (`cli`) | Locks | Command after `--` |
|---|---|---|
| Claude Code (`claude`) | `--lock lane --lock claude-code` | `python3 scripts/sprite-agent.py --role <role> [--repo <repo>] -- claude --model <model> --dangerously-skip-permissions -p '<brief>'` |
| Codex (`codex`) | `--lock lane` | `python3 scripts/sprite-agent.py --role <role> [--repo <repo>] -- codex exec -m <model> --dangerously-bypass-approvals-and-sandbox '<brief>'` |
| Antigravity (`agy`) | `--lock lane --lock antigravity` (two `agy` on one Sprite can corrupt its token file) | `python3 scripts/sprite-agent.py --role <role> [--repo <repo>] -- agy --model <model> --dangerously-skip-permissions --print-timeout <limit minus 10m> -p '<brief>'` |

Before an engine-locked run also check `pgrep -af <cli>`: a CLI started some other way holds no lock. Example, a developer run:

```bash
cd ~/<workspace> && git pull --ff-only -q && scripts/sprite-run.sh start dev-81 --timeout 2h --lock lane --lock claude-code --record <owner/repo> -- \
  python3 scripts/sprite-agent.py --role autopilot --repo <repo> -- \
  claude --model <model> --dangerously-skip-permissions \
  -p 'Read CLAUDE.md and execute .claude/skills/autopilot/SKILL.md for <repo>.'
```

## Check, wait, stop

- `scripts/sprite-run.sh status` lists recent runs; `status <id>` shows one with its log tail; `log <id> [lines]` the log only. Files: `~/agent-runs/<id>/` (`log`, `exit`, `started`, `ended`, `cmd`).
- States: `running`; `exit 0` (done); `exit 124` (hit its time limit, or stopped with `stop`); `exit 137` (stop had to kill it); `exit <other>` (the command failed: read the log); `lost` (no exit written and nothing running: the Sprite was restarted cold; read the log, then decide whether to relaunch).
- Right after launching, check once within a minute or two that it is still `running` and the log looks sane. If the engine stopped because its quota or rate limit ran out (the log says so; never infer quota from an exit code), don't relaunch on another model of the same provider if they share one quota: report it blocked or move to the next engine. Any other early failure (signed out, setup error): don't retry, report it.
- `scripts/sprite-run.sh stop <id>` ends a run (TERM, KILL after 20 s) and its keep-awake.
- A scheduled task that only launches work may end once the run is `running`: the run keeps the Sprite awake on its own and reports through its own outputs (logs, issues, commits).

## Run records (what the Boss app lists)

A run started with `--record <owner/repo>` is published to that repo's **`runs` branch** by `scripts/run-record.py`: `runs/<id>.json` per run and `runs/index.json`, the newest 200, which the Boss app's Activity tab reads (format: [boss/README.md](../../boss/README.md), "Run records"). It is written at start (`running`, with the deadline) and at the end. The branch belongs to the agents: don't build on, merge or edit it by hand.

The run's own verdict comes from **`$RUN_RESULT`**, a path every recorded command finds in its environment. A skill that runs this way writes, before it ends, a JSON object with these fields (anything else is dropped; texts are trimmed):

```json
{"status": "passed | failed | blocked | skipped",
 "title": "what the run was about, if not a task's title",
 "summary": "one line a person reads in the list",
 "report": "what you did, in short markdown: a few bullets (up to 2,000 characters)",
 "target": {"ref": "prod-2026-11-22", "sha": "<full 40-char sha it tested>", "env": "staging | production"},
 "checks": [{"name": "signup", "result": "pass | fail | blocked | skip", "note": "the number or symptom"}],
 "links": [{"label": "Log", "url": "https://..."}],
 "issues": ["app#90"]}
```

- The Boss app's Activity tab shows `title`, `summary` and, on a tap, `report`: write them for the owner, who reads them on a phone. A develop run (`AGENT_TASK_NUMBER` set) gets its task's title by itself and, at the end, the task's new status; without a `report` its last Log comment on the task becomes the report. `sprite-run.sh start --title <text>` names any other run.
- `passed`: everything it set out to check worked. `failed`: something is broken (the issues say what). `blocked`: it couldn't do its job for an outside reason (a token, a cap, a frozen environment). `skipped`: nothing to do ("nothing new").
- Without a verdict the record says `done` (exit 0) or `error`; a time limit makes it `timeout`, `stop` makes it `stopped`. The Boss app shows a `running` record past its deadline as `lost`.
- A verdict with a full `target.sha` also sets a commit status `agents/<kind>` on that commit (✓/✗ in GitHub).
- Never put logs, tokens or user data in it: links point at the log entry and the evidence instead.

## Quota refresh (agent-usage)

The [agent-usage](../agent-usage/SKILL.md) collector runs on the home lane, after each run that used a model:

```bash
cd ~/<workspace> && git pull --ff-only -q && \
  scripts/sprite-run.sh start usage --timeout 5m -- python3 scripts/collect-usage.py --publish
```

Then `scripts/sprite-run.sh log <run id>` in a later call. **Never pass `--lock antigravity`**: the collector takes that lock itself and would skip Antigravity.

## Inside other scripts

`scripts/sprite-run.sh awake [--name <n>] -- <command...>` runs a command in the foreground and keeps the Sprite awake until it ends. Use it inside a script that already detaches itself.

## Keep-awake hygiene

**A held Sprite keeps billing.** Runs release their hold when they end; to see what holds it now: `curl -s --unix-socket /.sprite/api.sock http://sprite/v1/tasks`. A `run-<id>` task whose run is no longer `running` can be dropped with `curl -s --unix-socket /.sprite/api.sock -X DELETE http://sprite/v1/tasks/<task>`.
