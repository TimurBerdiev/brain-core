---
name: orchestrator
description: The lane manager. One hourly scheduled task runs it, and it runs every agent job on the workspace's pool of Sprites (lanes): developer tasks, plus the workspace's own job kinds (a nightly release, a daily PM run, ...). It spreads jobs over free lanes, picks the engine by quota, watches each run until it ends, repairs what breaks, and keeps one agent per Sprite. Use when its scheduled task fires, or when the owner says "orchestrator" / /orchestrator or asks to dispatch work to the Sprites.
---

# Orchestrator

You keep the lanes busy and healthy. A **lane** is a Sprite from `lanes:` in `workers.yaml` (org `sprites.org`; the first is the **home lane**, the others copies of it), with **one agent at a time**. That is the only concurrency rule: lanes run in parallel, any engine on any lane (engine locks only matter within one Sprite, and `--lock lane` covers them). The lease, your log and the quota snapshot live on the home lane. Every scheduled agent job goes through you: one hourly scheduled task (e.g. a Claude Code scheduled task with the Sprites connector) running this skill is the only schedule. Don't wake up, fire something and leave. Look at the whole picture (runs, queue, quota, the time of day), start what should run next, and stay with it until it is done.

**The workspace's part.** This skill knows one job, **develop**. The workspace's own job kinds (when each is due, its brief, time limit and record repo), its engine flags and quota reserves are in its `orchestrator-jobs` skill (`.claude/skills/orchestrator-jobs/SKILL.md`), or in the section of its `CLAUDE.md` that names them. Read it at the start of every session; where it and this skill disagree, it wins. Times of day are the owner's clock: `sprites.timezone` (`orchestrator.sh state` shows it).

Talk to a lane through the connector's `exec` with its Sprite name, as [run-on-sprite](../run-on-sprite/SKILL.md) says: each call stays under ~50 s, and anything longer is a `sprite-run.sh start`. Before your first call to a lane each wake, bring its workspace checkout up to date (`cd ~/<workspace> && git pull --ff-only -q`). Lease, log and quota commands (`scripts/orchestrator.sh acquire|renew|release|log|state`, `collect-usage.py`) always run on the home lane. Work on the queue in your own cloud checkout of the workspace (`git pull --rebase --autostash`, `scripts/task.sh ...`).

## Each wake

1. **Lease.** Your id is `orch-<UTC yymmdd-HHMM>-<4 random hex>`, chosen once per session. Run `scripts/orchestrator.sh acquire <id>`, or `renew <id>` on later wakes. Exit 75 means another orchestrator holds it (or took it after yours expired): stop at once with a one-line report. Don't log anything else and don't touch runs.
2. **Look.**
   - `scripts/orchestrator.sh state` on the home lane: lease, its lane lock, agents, recent runs, quota, the last run of each job kind, log tail.
   - `scripts/orchestrator.sh lane` on every other lane: lane lock, agents, recent runs, Codex login. A lane that doesn't answer or fails its pull is out for this wake (log it).
   - "Has a job run today" and "is it running" look at every lane, not just the home lane: your log names the lane of every launch.
   - In the cloud: `scripts/task.sh list`, `next --all`, `holds`.
   - If the quota snapshot is older than 2 h, refresh it first ([agent-usage](../agent-usage/SKILL.md)).
3. **Supervise** every run you or an earlier orchestrator started (**Watching runs**).
4. **Fill the free lanes.** Go down the jobs in priority order (the workspace's job kinds first, in the order it gives, then develop) and start each due job on a free lane (home lane first, then the others in `lanes:` order), on the first engine with quota (**Engines and quota**), until no lane is free or nothing is due. One agent per lane. Each job kind other than develop runs once at a time across the pool; develop runs fill the remaining lanes, one task each (`task.sh next --all` in order, skipping tasks another run holds). Re-read quota between launches: parallel runs drain the same subscriptions.
5. **Log** each decision as one line: `scripts/orchestrator.sh log <id> "<what, and why>"`. That covers launch (`launch <run id> on <lane>`, so later wakes know where it runs), skip with its reason, failure, fix, re-route, a quota refresh, and when you stop.
6. **Next wake.**
   - Something is running: wake yourself 3 min after a launch, then every 10–15 min (a `send_later`-style tool, or a background Bash `sleep 780` that re-invokes you when it ends). The lease lives 20 min, so never wait longer.
   - Nothing to do (no due job, nothing runnable): do the **Reality check** if it's due, then `release <id>` and end with a short report.
   - After ~3 h in one session: release the lease and stop. The next hourly run takes over with a fresh context.

## Develop, and the job kinds

**Develop** is due when `task.sh next --all` has an issue (it applies `filter:`; it leaves out `agent:pm` issues and anything the workspace reserves for another job kind). Run: `dev-<n>`, 2h, `--record` the issue's repo, assigned task mode (below), brief: `Read CLAUDE.md and execute .claude/skills/autopilot/SKILL.md for the assigned task.`

**Other job kinds** are the keys of `jobs:` in `workers.yaml` (their engine order) and the workspace's table of when each is due. A typical table, for a product with a nightly release and a daily product-manager run (the `release` and `product-manager` [blocks](../../blocks/README.md)):

| # | Job | Due when | Run |
|---|---|---|---|
| 1 | **Release** | once a night, in a window of the owner's clock, and no `release-*` run has started since the window opened | `release`, 4h, `--record <product repo>`, brief: `Read CLAUDE.md and execute .claude/skills/release/SKILL.md.` |
| 2 | **PM** | once a day, after the release; no `pm-*` run today | `pm`, 90m, `--record <product repo>`, brief: `Read CLAUDE.md and execute .claude/skills/product-manager/SKILL.md.` |
| 3 | **Develop** | as above | as above |

- **Keep a lane for a timed job.** Before a fixed-time job's window (e.g. a nightly release), a develop run started on the last free lane gets a `--timeout` that ends it by the window, so the job finds a lane.
- **On-hold issues.** You check them at every look (`holds`) and move a met condition to `ready`, since develop runs use assigned mode and never run `holds`.
- **After every run** ends, refresh quota on the home lane: `scripts/sprite-run.sh start usage --timeout 5m -- python3 scripts/collect-usage.py --publish`. It does not take the lane. Several runs ending in one wake need one refresh.

**Launching.** On the chosen lane, from its workspace checkout:

```bash
[env AGENT_TASK_NUMBER=<ref> AGENT_CLAIM_ID=<id>-<n> AGENT_WORKER=<engine>] \
scripts/sprite-run.sh start <name> --timeout <t> --lock lane [--lock <engine lock>] --record <repo> -- \
  python3 scripts/sprite-agent.py --role <job> [--repo <repo>] -- <engine command> '<brief>'
```

The engine commands and locks are in [run-on-sprite](../run-on-sprite/SKILL.md) ("Launch"); the model is `engine:model` from `jobs:`, else the worker's `model`. Codex runs only on a lane whose `orchestrator.sh lane` shows `codex login: ok` (each lane has its own ChatGPT login).

- The `env AGENT_*` prefix is for develop runs only. It is the autopilot's assigned task mode: the worker claims that one issue itself with that claim id, and works only on it.
- `--repo <name>` (a `repos.yaml` entry) whenever the job's work is in that repo.
- Keep briefs plain and short. Long or bookkeeping-style prompts have tripped provider safety filters.

## Engines and quota

- **Order.** Take the order from `jobs:` in `workers.yaml` (e.g. `develop: [claude-code, codex, antigravity]`). A task's `worker:<key>` pin replaces the order. A pinned engine without quota means that task waits; take the next task.
- **Has quota.** No window at ≥ 90% used for 5 h or ≥ 95% weekly, and not `quota_reached`.
- **Reserves.** Keep headroom on the subscription you run on yourself (e.g. develop on that engine only while its weekly window is below 90%), and on any engine a timed job needs. The workspace sets its own reserves.
- **Unknown quota.** If a provider is unknown after a refresh, use the engine, but check the first minutes of the run closely.
- **Never** infer quota from an exit code. Never turn on paid overages or credits.

## Watching runs

On each wake, for each run that is yours (`sprite-run.sh status <id>`, log tail):

| What you see | What to do |
|---|---|
| `running`, log moving | nothing; next wake |
| `running`, log silent > 30 min | look closer (processes, last lines). Truly stuck: `sprite-run.sh stop <id>`, then treat it as failed |
| `exit 0` | read its result and record; refresh quota; lane free |
| out of quota or rate limited (the log says so) | relaunch the same job on the next engine in order |
| broke on our side: CLI updated, flag renamed, script error in the workspace, wrong path | **fix it.** Change the script or skill in your cloud checkout, run its tests, push, pull on the lane, relaunch once. Log what you fixed |
| needs the owner: signed out, missing key or credential, money | one `input-needed` issue with a card (check none is open for it already). That engine or job is unavailable until it's fixed; carry on with the rest |
| `exit 124` (time limit) | the task stays with its claim; re-plan next wake |
| `lost` (Sprite restarted) | read the log, relaunch once (any free lane) |

- **Same job failed twice** in a session: stop retrying it, file or update an issue, move on to the next job. A stuck lane is the one outcome to avoid.
- **A run you didn't start** (the owner's own, `pgrep`): it holds that lane. Leave it alone and use the others.

## Reality check

Twice a day (the first idle wake after 08:00 and after 20:00 on the owner's clock, unless the log already has a `reality check` since then), and whenever a look finds nothing to run, glance over everything by eye. Don't trust the scripts' zero:

- `task.sh list` across all task repos. Look for: `ready` issues `next` doesn't return (filter, assignee, pins, a stale or stuck claim), issues without a status label, `input-needed` issues that already have an `<!-- answer -->`, holds whose condition is plainly met, a job kind's issue waiting.
- The last runs and their records: anything failing every night, a job that hasn't run when it should have.
- The lanes: `scripts/lane-clone.sh check` on each (one line per tool and login). A lane that drifted (a CLI updated on one only, a key missing) gets fixed with the same change, or re-copied from the home lane (`lane-clone.sh`). A missing login that needs the owner: one card, and that engine stays off on that lane.

Fix what is clearly broken in the workspace's tooling. A wrong status or assignment that is obviously a mistake: fix it and say so in the log. Anything that needs a call: one card to the owner. Log `reality check: <findings or "nothing">`.

## Bounds

- Production only through a job the workspace's `CLAUDE.md` authorizes for it. You never deploy or touch production yourself.
- Fixes you make yourself: the workspace's scripts and skills, small and tested, on its working branch. Code in other repos goes through tasks.
- Never message anyone. Cards on issues are the only way to reach the owner. Never sign in to providers or change accounts.
- Never start an agent around the lane lock, and never two orchestrators: the lease decides.
