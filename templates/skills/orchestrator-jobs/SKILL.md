---
name: orchestrator-jobs
description: This workspace's own part of the orchestrator: its job kinds beyond developer tasks (when each is due, brief, time limit, record repo), its engine flags and quota reserves. Read with the orchestrator skill whenever it runs or work is dispatched to the Sprites.
---

# Orchestrator jobs (<workspace>)

> Sample skill from Brain Core. Copy it to `.claude/skills/orchestrator-jobs/`, replace every `<placeholder>` and cut what doesn't apply. The core `orchestrator` skill reads it at the start of every session; where they disagree, this file wins.

Lanes: `lanes:` in `workers.yaml` (org `<org>`; home lane `<sprite>`). Checkout on each lane: `~/<workspace>`. Clock: `sprites.timezone`.

## Jobs, by priority

| # | Job | Due when | Run |
|---|---|---|---|
| 1 | **Release** | once a night, <03:00–07:00>, and no `release-*` run since <03:00> today | `release`, 4h, `--record <owner/product repo>`, `--repo <product repo>`, brief: `Read CLAUDE.md and execute .claude/skills/release/SKILL.md.` |
| 2 | **PM** | once a day after the release (or from <07:00> if there was none); no `pm-*` run today | `pm`, 90m, `--record <owner/product repo>`, brief: `Read CLAUDE.md and execute .claude/skills/product-manager/SKILL.md.` |
| 3 | **Develop** | the core skill's rule | the core skill's run |

- **Keep a lane for the release:** from <01:00>, a develop run on the last free lane gets a `--timeout` that ends it by <03:00>.

## Engines

| Engine | Flags beyond the core's command |
|---|---|
| `claude-code` | `--model <model>` |
| `codex` | `-m <model> -c 'model_reasoning_effort="high"'`; at most <2> Codex runs at once |
| `antigravity` | `--model <model>` (release: `<model>`) |

**Reserves:** develop on `<engine>` only while its weekly window is below <80>% used: the release needs it.
