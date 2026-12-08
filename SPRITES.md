# Agents on Sprites

Run your agents around the clock on [Sprites](https://sprites.dev) (small persistent Linux VMs on Fly.io): **one agent per Sprite**, kept awake while it works, and an **hourly orchestrator** that hands them tasks from your queue by quota, watches every run and repairs what breaks. This is optional: a cloud scheduled task running `/autopilot` ([README](README.md#running-agents-autonomously)) needs none of it. Reach for Sprites when your agents need a real machine (browsers, emulators, long builds, CLIs signed in to your subscriptions) or several agents in parallel.

## What's in core

| Piece | What it does |
|---|---|
| `scripts/sprite-run.sh` | Launch long work detached on a Sprite with keep-awake, a time limit and locks (`--lock lane`: one agent per Sprite); status, log, stop; `--record` publishes the run for the Boss app's Activity tab |
| `scripts/sprite-agent.py` | Give every agent run its own clones (workspace + `repos.yaml` entries) and a private run dir, so parallel agents never share a checkout |
| `scripts/orchestrator.sh` | The orchestrator's lease (one at a time), its log, and a one-call look at a lane (`state`, `lane`) |
| `scripts/lane-clone.sh` | Copy the home lane's setup (CLIs, logins, browsers, apt packages) onto a new Sprite through an encrypted tarball in a bucket; `check` smoke-tests a lane |
| `scripts/sprite-config.py` | Reads the settings below from `workers.yaml` |
| [`skills/run-on-sprite`](skills/run-on-sprite/SKILL.md) | How agents reach a Sprite and launch, watch and stop work there |
| [`skills/orchestrator`](skills/orchestrator/SKILL.md) | The lane manager the hourly scheduled task runs |

## Setup

1. **Sprites.** Create an org and one Sprite (the **home lane**) with the [Sprites CLI](https://docs.sprites.dev). On it, install and sign in to what your agents use: `git`, `gh` (signed in, it is also the clones' credential helper), `python3` with PyYAML, `tmux`, and the engines' CLIs (`claude`, `codex`, `agy`). A Claude Code token for unattended runs goes in `~/.config/claude-code/oauth-token` (0600; `sprite-agent.py` loads it).
2. **The checkout.** Clone your Brain on the Sprite (e.g. `~/brain`) and leave it on its working branch: it is the clean checkout every launch starts from; agents work in their own clones.
3. **`workers.yaml`** in your Brain:
   ```yaml
   lanes:                       # one agent at a time on each; the first is the home lane
     - sprite: my-agents
     - sprite: my-agents-2
   jobs:                        # engine order per job kind; `engine:model` picks a model
     develop: [claude-code, codex]
   workers:
     claude-code: {name: Claude Code, cli: claude, model: <model id>}
     codex: {name: Codex, cli: codex, model: <model id>}
   sprites:
     org: my-org
     timezone: Europe/Berlin    # your clock: the orchestrator's schedule
     env_files:                 # more tokens loaded into agent runs from ~/.config when missing
       SOME_API_KEY: some-service/key
     lane_clone:
       bucket: gs://my-lane-clone   # private, with a lifecycle rule deleting objects after a day
       apt: [ffmpeg]
       checks: {ffmpeg: ffmpeg -version}
   ```
4. **More lanes** (optional): create the Sprites, then `scripts/lane-clone.sh pack` on the home lane and `unpack` on each new one (headers in the script), sign each in to Codex on its own, and add it to `lanes:` once `lane-clone.sh check` passes.
5. **The schedule.** One hourly scheduled task (e.g. a Claude Code scheduled task with the Sprites connector) on your Brain repo with the prompt `/orchestrator`. It is the only schedule: the orchestrator starts every other job.
6. **Your job kinds** (optional): anything beyond developer tasks (a nightly release, a daily PM run) goes in a skill of your own, `.claude/skills/orchestrator-jobs/SKILL.md`: when each job is due, its brief, time limit and record repo, plus your engine flags and quota reserves. `core/init.sh --add orchestrator` puts a starting point there ([blocks](blocks/README.md)).

## Cost

**A Sprite bills while it is awake.** It sleeps ~30 s after the last connection, and `sprite-run.sh` holds it awake only while a run is going (the hold expires 5 min after a killed run). So the bill follows the work: idle lanes cost storage only. The orchestrator itself runs in the cloud and wakes the lanes when it looks at them. A stuck hold is visible with `curl -s --unix-socket /.sprite/api.sock http://sprite/v1/tasks` ([run-on-sprite](skills/run-on-sprite/SKILL.md), "Keep-awake hygiene"). The engines' subscriptions are separate: the orchestrator picks the engine with quota left and never turns on paid overages.
