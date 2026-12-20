# Brain Core

![Brain Core in 10 seconds: agents work a shared queue, you answer a decision card on your phone, the agent ships](docs/demo.gif)

[![Watch the 74-second video: a GitHub issue, an agent on its own machine, a decision card on your phone, the change ships](docs/demo-video.png)](docs/demo.mp4)  
**▶ [The whole loop in 74 seconds](docs/demo.mp4)** (with narration)

**The open-source core for your personal AI Brain.** One private Git repo (your **Brain**, or command center) that remembers for you, knows all your projects, and runs your AI agents as a team that comes to you only when a decision is really yours. For code and for everything else: a move, a side project, paperwork, a trip.

**Not a SaaS.** Brain Core is completely open source and runs on your own Git repo. Git is the only thing you need: no account, no server, no subscription.

- **All your projects in one place.** Your Brain knows every repo you work on, each with its own branch, rules and way of landing changes, and one task queue spans them all.
- **Your rules, your way.** The shared manual is only the base: your own `CLAUDE.md` overrides any part of it, and your own skills and scripts sit next to the shared ones. It bends to how you work.
- **Not just for code.** Coding agents are where it started, but your Brain holds any work an agent can help with: notes, plans, documents, research, decisions, each in its own workstream next to your code projects.
- **Completely free.** MIT-licensed. No subscription, no account, no server to host.
- **Zero AI vendor lock-in.** Your working memory, rules, and task queue live in your Git repo—not trapped inside one AI company's app. Switch between **Claude Code, Codex, Antigravity**, or whatever comes next without losing a thing.
- **Pure Git.** Plain files, commits, and GitHub issues. No database, no SaaS, no extra app: clone the repo and you have everything.
- **Makes your life easier.** Stop re-explaining your setup in every session. Every agent reads the same manual and works from the same queue, and you get short decision cards you can answer at a glance, even from your phone.

## The idea

Your **Brain** (command center) is one private repository where everything comes together: part memory, part knowledge base, part project office. **Brain Core** is the shared, open-source engine mounted inside it at `core/`.

- **Just talk to it.** Open a session (Claude Code, Codex, Antigravity, ...) in your Brain and start on any of your projects right away. The agent has already read the manual and knows your repos, your rules and where things stand. You don't re-explain anything.
- **It keeps notes so you don't have to.** As you talk, the agent writes down what matters: decisions, your own takes, gotchas, notes on people, a daily log. You don't have to track every conversation, because the next session picks up from the files. What already lives in a ticket, PR or doc gets a link, not a copy.
- **The real work happens elsewhere.** Code stays in its own repos. Your Brain knows all of them, sends changes into them, hands tasks to agents and checks what comes back.
- **Dead simple.** Plain Markdown files, plain Git, plain GitHub issues. No app to install, nothing to buy, no extra service. If you can clone a repo, you have the whole thing.

On top of that sits the agent team: a shared task queue that agents pick up on their own, and short decision cards when they need you.

## Switch agents, keep your brain

Every AI lab wants your memory, custom instructions, projects, and task history locked inside *their* app. It's convenient—until a better model or coding agent shows up and moving means leaving your context behind and starting from scratch.

Brain Core flips that. Your working memory, rules, skills, and task queue already live in your own Git repo. Open your Brain in **Claude Code**, **Codex**, **Antigravity**, or any agent that reads `CLAUDE.md`/`AGENTS.md` and can run a shell:

- **One shared memory.** Decisions, project state, gotchas, and notes stay in plain Markdown—not in a provider's proprietary memory store.
- **One shared task queue.** Issues, claims, and decision cards live in GitHub, so any agent picks up where the previous one stopped.
- **Zero switching cost.** Change harnesses mid-project, route different tasks to different models, or jump when the next flagship drops. Nothing has to be exported, and nothing gets lost.

## What's inside

A personal Brain (command center) for working with AI agents (Claude Code, Codex, Antigravity, others), on code and on everything else: one private Git repo that sits above all your code repos and holds your notes, your repo registry, and a task queue that agents pick up on their own.

- **A manual for agents** ([MANUAL.md](MANUAL.md)): how your Brain is laid out, standing rules, how changes land in each repo.
- **A task queue on GitHub issues** (`scripts/task.sh`): statuses as labels, race-safe claims as commits on `claim/<n>` branches, decision cards when an agent needs your answer. One queue across your Brain repo and any repo marked `tasks: true`; in a repo shared with others (`tasks: assigned`) each person's agents take only the issues assigned to them.
- **Repo registry** (`repos.yaml` + `scripts/sync-repos.sh`): every repo with its working branch and `pr_policy`.
- **Skills**: `autopilot` (do the next task end to end, unattended), `help-human` (turn a fuzzy idea into a plan, one question at a time) `agent-usage` (how much of each agent subscription is left), and for [agents on Sprites](SPRITES.md) `run-on-sprite` and `orchestrator`.
- **Building blocks** ([blocks/](blocks/README.md), `core/init.sh --add <block>`): a nightly `release`, a daily `product-manager` run, a post-release `deep-test`, the `orchestrator`'s job table, and rules for your `CLAUDE.md` (staging free / production with your OK, collaborators' tasks read-only, fix the friction where it bites). A block's skill stays in core and keeps improving; your product's details go in a small `-local` file next to it.
- **Boss, the phone app** ([boss/](boss/README.md)): an Android app and widget for the same queue. Answer decision cards with one tap, move tasks, see what your agents did and their subscription usage. It talks to GitHub with your own token; no server. On the machine your agents run on, `scripts/run-record.py` publishes each run for its Activity tab and `scripts/collect-usage.py` the quota snapshot for its Usage tab. Install the APK from [Releases](https://github.com/rawmahn/brain-core/releases/latest).
- **[Brain × Rex demo](docs/brain-rex.md):** start a Brain task in a Rex terminal block, answer its decision card on your phone, and send the choice back to the block while GitHub keeps the record.
- **Slack interface** (`scripts/slack-bridge.sh`): use a Slack channel (e.g. `#brain`) as a daily interface while keeping GitHub Issues as the source of truth—[create prioritized tasks from messages](#slack-task-intake), keep one live Block Kit task card updated in place while appending only meaningful milestones (`claimed`, `blocked`, `decision_answered`, `priority_changed`, `completed`, `dropped`) in its thread, render native decision cards (question, recommendation, evidence, Yes/No/Ask), write answers back to GitHub so agents resume, sync pending Boss decision cards into the channel's Slack Canvas to-do checklist and work tracker, and push open decisions one-way into Slack's native Later / To-dos tab via `sync-reminders` (`SLACK_USER_TOKEN`; deduplicated with a marker on the GitHub issue, checked off manually in Slack); `task.sh set|release ... input-needed --card` runs it automatically for the new card whenever `SLACK_USER_TOKEN` is set.

Your Brain mounts this repo at `core/` as a [git subtree](https://github.com/git/git/blob/master/contrib/subtree/git-subtree.adoc), so every clone, cloud session and CI job has it with no extra step. Your own notes and rules stay in your Brain; `core/` stays shared.

## Slack task intake

```sh
scripts/slack-bridge.sh create --text "Fix login today" --channel CHANNEL_ID --thread-ts MESSAGE_TS
scripts/slack-bridge.sh set-priority '#123' --priority 2
scripts/slack-bridge.sh set-priority --channel CHANNEL_ID --thread-ts MESSAGE_TS --priority 3
```

An explicit priority (for example, `P1: Fix login` or `--priority 1`) keeps the existing behavior. Otherwise, `create` suggests and applies P1 for urgency cues (`urgent`, `asap`, `today`, `blocker`), P3 for deferral cues (`someday`, `maybe`, `later`, `idea`), or P2 if neither is found; urgency wins if both match.

For Slack clients that cannot post buttons, use `create --mode display` to show only the suggestion and reply instructions. On subsequent card renders, use `render-update --mode interactive` if buttons are supported.

The Slack caller posts `live_card.message` from `create` and records its timestamp with `link-card`. For suggested priorities, the card shows the reason, an accept button and two alternatives, and instructions to reply `P1`, `P2`, or `P3`. Route `brain_priority_1` through `brain_priority_3` button actions (JSON `value` with `ref` and numeric `priority`) or those thread replies from the task owner to `set-priority`. Apply the returned `live_card` to clear the confirmation controls. A change updates the GitHub priority label and returns a `priority_changed` milestone in `thread_reply`; accepting the existing priority returns no milestone.

## Telegram decision inbox

For a separate, allowlisted group bot with its own shared repository, see the
[Shared Telegram Brain runbook](deploy/telegram-group/README.md).

Send `/inbox` to your private bot, open a pending decision, and tap an option. The bot records the answer on the GitHub issue, moves it to `ready` for your usual worker, and replaces the buttons with a receipt. Plain questions, notes and Ask go through the GitHub link.

Send `/tasks` to browse open tasks in **Ready**, **On hold**, or **Backlog**, ordered by priority. Open a task to move it, set its priority, or view it in GitHub. To put a task on hold, reply to the bot's prompt with the condition it is waiting on. Changes are saved to GitHub and shown on the original task card. Waiting decisions stay in `/inbox`. If an issue changed since you opened it, review the refreshed card before trying again.

The optional [private Chief of Staff relay](deploy/telegram/README.md#optional-private-chief-of-staff-relay)
forwards ordinary text from the paired private chat without changing the inbox or tasks.
For setup, follow the [Fly deployment and pairing runbook](deploy/telegram/README.md).

1. Create a dedicated bot with [@BotFather](https://t.me/BotFather), disable group joins and leave inline mode off. Start it in your private chat. Before registering a webhook, verify your numeric user and private chat IDs from that update using Telegram's official Bot API on a trusted machine; do not use third-party ID lookup bots or log the Bot API URL. Using the inbox sends selected private issue text to Telegram's cloud; only enable it if that is acceptable.
2. Inject these **secrets** using your host's secret manager (never commit them or paste them into shell arguments):
   - `TELEGRAM_BOT_TOKEN`: the token issued by @BotFather.
   - `TELEGRAM_WEBHOOK_SECRET`: an independent random secret of 32–256 ASCII letters, digits, underscores or hyphens, used as Telegram's webhook `secret_token`.
   - `TELEGRAM_CALLBACK_SIGNING_KEY`: a different random key of at least 32 bytes; 32 random bytes encoded as hex work.
   - `BRAIN_GITHUB_TOKEN`: an expiring fine-grained GitHub PAT limited to your Brain **home** repo (for example `TimurBerdiev/brain`), with **Issues: Read and write** and implicit Metadata read. No Contents permission is needed.
3. Set `BRAIN_GITHUB_REPO` (owner/name), `BRAIN_GITHUB_OWNER` (workspace GitHub login), `TELEGRAM_USER_ID`, `TELEGRAM_CHAT_ID`, and `TELEGRAM_STATE_DB` (absolute path in a private, persistent directory). Run one supervised instance of `python3 scripts/telegram_bridge.py` on an always-on Linux/POSIX host. It listens on loopback port 8787 (`--port` to change it). Put a TLS reverse proxy in front, forwarding `POST /telegram` with its secret header and, only if enabling the relay, `POST /cos/reply` with its authorization header. Keep request bodies and headers out of proxy logs.
4. Register with `python3 scripts/telegram_bridge.py --set-webhook https://YOUR_HOST/telegram`, then try `/inbox`. SQLite stores transient delivery/replay state, not the task queue. Preserve the database across restarts; if an answer's outcome is uncertain, verify the GitHub issue before resolving manually. GitHub does not provide an atomic answer-and-status update across clients, so avoid answering the same card from multiple surfaces simultaneously. To disable the integration, stop the service and remove the webhook with Telegram's Bot API; rotate or revoke credentials as needed.

Notifications use the same private chat and process. The first successful alert scan silently baselines the existing queue; later decisions get a generic **Open decision** alert. The daily digest is count-only with an **Open inbox** button. It runs on the first successful scan at or after the configured local time, once per local date, and skips empty queues. Delivery state survives a restart on the same SQLite volume. Confirmed alerts also write an opaque receipt comment to the issue; a failed receipt write never resends the alert. If Telegram delivery is uncertain, the bot logs a redacted warning and does not send a duplicate; use `/inbox` to check the queue.

| Optional environment variable | Default | Accepted values |
|---|---|---|
| `TELEGRAM_ALERTS` | `generic` | `generic`, `off`, or `full`. Full pushes send private card text without a tap and may expose it in lock-screen previews; enable only if acceptable. |
| `TELEGRAM_POLL_SECONDS` | `300` | Whole seconds, at least `30`. |
| `TELEGRAM_DIGEST_TIME` | `09:00` | Local 24-hour `HH:MM`, or `off`. |
| `TELEGRAM_DIGEST_TZ` | `Europe/Vienna` | IANA time-zone name; self-hosted Linux needs the system time-zone database. |

## Start a workspace

**Guided:** tell your agent (Claude Code, Codex, Antigravity, ...)

> Set up Brain Core for me using https://raw.githubusercontent.com/rawmahn/brain-core/main/SETUP.md

It checks the prerequisites, runs every command, and sets up your rules, repos and a first task with you, one question at a time ([SETUP.md](SETUP.md)).

**By hand:** needs `git`, `python3` (PyYAML recommended), and [`gh`](https://cli.github.com) signed in.

```bash
mkdir my-brain && cd my-brain && git init -b main
git commit --allow-empty -m "Start brain"
git subtree add --prefix=core https://github.com/rawmahn/brain-core.git main --squash
core/init.sh --owner "Your Name" --github your-account
git add -A && git commit -m "Set up brain with Brain Core"
gh repo create my-brain --private --source . --push
```

`init.sh` creates `CLAUDE.md` (your own manual, which reads `core/MANUAL.md` first), `workspace.yaml`, `repos.yaml`, the folders, and links `scripts/` and `.claude/skills/` into `core/`. Then:

1. Add your repos to `repos.yaml` (`tasks: true` on the ones whose issues should be tasks) and run `scripts/sync-repos.sh`.
2. Create the task labels: `scripts/task.sh setup` (and `scripts/task.sh setup <repo>` for each task repo).
3. Open your Brain in your agent and try `scripts/task.sh new "First task"`, then `/autopilot`.

## Running agents autonomously

You don't need a custom orchestrator, database, or always-on server to run autonomous agents. Everything an agent needs — the manual, linked skills, `scripts/task.sh`, and `repos.yaml` — already lives inside your Brain repo.

**Cloud scheduled task (easiest, zero infrastructure):** point a **Claude Code scheduled task** (Claude Code on the web) or similar cloud agent routine at your Brain repo with `/autopilot` as the prompt (or `/autopilot <workstream>` to scope it). On each run, the agent:

1. Reads `CLAUDE.md` and `core/MANUAL.md`.
2. Syncs your code repos with `scripts/sync-repos.sh`.
3. Re-checks `on-hold` tasks (`scripts/task.sh holds`) and picks the next `ready` task it can finish in that session.
4. Claims the issue on a `claim/<n>` branch (`gh api` REST only — no GraphQL needed, and non-force pushes prevent two runs from colliding).
5. Implements, tests, pushes per `pr_policy`, logs what happened, and releases (`--done`, `--to input-needed --card ...` for a decision card, or `--to on-hold`).

Your computer can be off, and multiple scheduled runs or interactive sessions won't step on each other.

**Good to know for cloud runs:**

- **Repo access:** connect any code repos from `repos.yaml` that the scheduled task should edit so the cloud environment can clone and push to them. If a repo or credential isn't reachable in a cloud session, `/autopilot` skips tasks that require it and moves to the next qualifying task.
- **Branch cleanup:** releasing never deletes `claim/<n>` branches (some cloud sandboxes block deleting refs); run `scripts/task.sh prune` occasionally from a local machine to clean up closed claims.
- **Local / VM option:** if a task needs local tools, private keys, or specific environments, you can run the exact same `/autopilot` prompt via `cron` / `launchd` (e.g. `claude -p "/autopilot"`) or on a dedicated VM.

**Agents on Sprites (a team of agents, around the clock):** run one agent per [Sprite](https://sprites.dev) (a small persistent VM on Fly.io), kept awake while it works, with an hourly orchestrator that hands them tasks by quota, watches every run and repairs what breaks. Setup and cost: [SPRITES.md](SPRITES.md).

## Updating

```bash
scripts/core.sh pull
```

Customize in your own `CLAUDE.md`, skills and scripts rather than inside `core/`, so pulls merge cleanly.

## Contributing

Fork this repo, port the change into a fresh branch of your fork (rather than pushing your Brain's history, which carries your private commits) and open a PR here. Maintainers who edit `core/` inside their Brain use `scripts/core.sh push`, described in [MANUAL.md](MANUAL.md#core).

Tests: `python3 -m unittest discover -s scripts -p 'test_*.py'`.

## License

[MIT](LICENSE)
