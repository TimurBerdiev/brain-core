# Boss

Android app and home-screen widget for your Brain's task queue: GitHub issues with status labels in your Brain repo and its task repos ([MANUAL.md](../MANUAL.md), "Tasks"). Answer decision cards, change statuses and watch your agents from the phone. No server: the app talks to the GitHub REST API with your own token.

- **Tabs:** Tasks keeps the queue and decision cards; Activity shows what your agents did; Usage shows agent subscription limits.
- **Ask AI:** Tasks, task details, Activity and Usage offer Claude / ChatGPT. The chooser previews a short
  task or screen reference (title, repository and GitHub source link when available). It shares text to the
  selected official Android app. If sharing is unavailable, Boss copies the reference and opens that app,
  or its official website if the app cannot open. Paste it there and choose what to ask. Boss never sends
  a prompt automatically; issue bodies, logs, usage measurements and credentials stay out of the handoff.
- **Activity:** every agent run (developer, product manager, release, test run, ...), newest first, from `runs/index.json`
  on the `runs` branch of home and every task repo (format below, "Run records"). On top, a summary of the chosen period
  (24 h / 3 days / 7 days, saved): runs per kind, agent time, tasks worked on, how many got done and how many now wait on you,
  and failed or lost runs. Each row: repo, kind and task number, when; what it was about (the task's title); status (Running,
  Passed, Failed, Blocked, Nothing to do, Finished, Error, Timed out, Stopped) with the task's status after the run; its one-line
  summary and how long it took. A run still running ten minutes past its deadline shows as Lost. Tap a run for its report: what
  the agent did (markdown), one line per check (✓ / ✗ / ! blocked / – skipped) with the deciding number, filed issues, and links
  to the task log, the evidence and the record itself. Runs recorded before records carried a title show the task's title
  from the tasks Boss has. A repo without a `runs` branch simply has no runs; one that fails to load keeps its saved runs with
  a warning. Same Contents permission as Usage; nothing is written.
- **Usage:** Antigravity / Claude Code / Codex cards read a sanitized `usage.json` from the home repo's `agent-state` branch
  (format below) with the same Contents permission. Something on your agent machine writes it (a scheduled collector);
  Refresh in the app re-reads that snapshot and never polls providers from the phone. Each window shows the remaining
  percentage, its reset in the phone's time zone and the measurement's age. After 30 minutes, a passed reset, incomplete
  data or a collection error, the card marks the measurement out of date. Missing quotas stay unknown, never 0% used.
  Without the branch the tab says so and nothing else changes.

- **Task repos:** the Brain repo in Settings (home) plus every `repos.yaml` entry there with
  `tasks: true` or `tasks: assigned`. The app re-reads that list on each sync and shows one queue.
  Tasks outside home use the name from `repos.yaml` in references such as `site#38` and in workstream filters. If a task repo
  is unavailable, Boss keeps its saved tasks and names the repo in the sync details. The home repo must answer to refresh the queue.
- **Check access:** Settings → Task repositories shows whether Boss can read issues and contents for each
  repository. It checks automatically on open and can check a token before you save it. If the registry
  can't be read, the screen marks the previously known list as cached. The check makes no writes.

- **Statuses** are labels: `backlog`, `ready` (agents), `input-needed` (someone has to answer: the assignee, else the owner;
  the old label `in-review` reads the same), `on-hold`; closed = done. A task an
  agent is working on (a fresh `claim/<n>` branch in the task's repo) shows as "in progress".
- **Whose tasks:** the queue and Completed section show tasks assigned to you (the `github:` login in
  home's `workspace.yaml`) or unassigned by default, including unassigned tasks in shared repos.
  Tasks → **Show everyone's tasks** includes collaborators' tasks and saves the choice for the widget too.
  Their `@login` labels stay visible; their decision cards appear under On hold. Until the owner login
  is known, all tasks stay visible. This view setting does not change which tasks agents pick.
- **Completed tasks:** a collapsible section below Backlog, newest updates first. Open a task to read its
  details and activity. It follows the workstream filter and excludes tasks closed as not planned.
  History loads when opened and has its own cache, so it doesn't delay the widget's open-task sync.
- **Quick search:** tap the search icon and type a number (`70` or `#70`), an exact task reference (`site#38` or
  `owner/site#38`), or part of a title or description.
  Results update as you type, across every assignee, workstream and status, including completed and dropped tasks.
  Search ignores the queue filters so collaborators' tasks remain discoverable.
  Exact issue numbers come first. Tap a result to open it; Back returns to the same search.
  All issue pages load when search opens, independently of widget sync; typing makes no new requests.
  Saved results remain searchable offline. Use the search refresh button to update the full history.
- **Widget:** what waits on you (`input-needed`), one line per task, plus counts of the other statuses.
- **Filter by workstream** (`ws:<name>` labels): chips above the list and in Settings. A tap cycles a chip:
  **only** this workstream (✓), **all except** it (✗, struck through), off. Several can be on at once, "All"
  resets. "Only" hides issues without a `ws:` label; "except" keeps them. The widget follows the same filter
  and names it in its header ("All except site").
- **Agents pick** (Settings): the same chips decide which ready tasks the agents take (`task.sh next`/`take`
  apply it, so Autopilot and any dispatcher follow it).
  It is the `filter:` line in the Brain's `workers.yaml` (same format: `name` / `-name`); Save commits it,
  so the token needs Contents: read and write for this one. If the file changed meanwhile, the app reloads
  it and keeps your edit to save again.
  Tap a task to open it or ↻ to request a refresh. Android runs the refresh as background work and schedules
  automatic refreshes about every 15 minutes. Temporary failures get up to three attempts for a manual refresh,
  including when only one task repo is unavailable. App and widget syncs run one at a time. The widget keeps
  showing the last full sync time alongside any pending refresh, retry, or GitHub access message.
- **Task screen:** the decision card (question, recommendation, evidence with images and links, answer
  buttons from its `Options:` line, Yes / No without one), a comment box, then the issue body and the Log,
  folded.
  - **Images** (on cards, in the body and the Log) open full screen on tap, whole at first: pinch or double-tap
    to zoom, drag to pan. ×, Back, or a tap while not zoomed returns to the task.
  - **Send** posts `<!-- answer -->` with the question quoted and moves the issue to `ready`.
  - **Ask instead** posts `<!-- question -->`; the agent answers with a new card and sets `input-needed` again.
  - **Move to…** (menu) changes the status to ready, on-hold (with Waiting on / Check after), backlog, done,
    or dropped. Use `task.sh` or GitHub to mark an issue `input-needed`. For a question without a card, Boss
    shows the `Waiting on:` line or the issue title and accepts a written answer.

## Install

1. Open <https://github.com/rawmahn/brain-core/releases/latest> on the phone, download `boss.apk`, allow installs
   from the browser, install. Every change to `boss/` on Brain Core's `main` makes a new release; install it over the old one.
2. Make a fine-grained token at <https://github.com/settings/personal-access-tokens/new>: repository access to your
   Brain repo and every task repo; permissions Issues read and write, Contents read and write (card images on the
   `cards` branch of each task repo, runs, usage; writing is only for the Agents pick filter, read-only works for
   everything else). In the app, enter the Brain repo (`owner/name`) and paste the token.
3. Long-press the home screen → Widgets → Boss.

## Formats the app reads

Besides the task system itself (labels, `Waiting on:` / `Check after:` lines, cards, `<!-- answer -->` /
`<!-- question -->` comments, `claim/<n>` branches, `repos.yaml`, `workspace.yaml`, the `filter:` line of
`workers.yaml`; all in [MANUAL.md](../MANUAL.md) and [`scripts/task.py`](../scripts/task.py)), two optional files:

### Run records

`runs/index.json` on the `runs` branch of any task repo, newest first, and one `runs/<id>.json` per run with the same
fields plus `report`, `checks`, `links` and `issues`. The agents own that branch; nobody builds on it.

```json
{"v": 1, "runs": [{"id": "release-20261122-024000-ab12", "kind": "release", "status": "passed",
  "started": "2026-11-22T02:40:00Z", "ended": "2026-11-22T03:31:00Z", "deadline": "2026-11-22T06:40:00Z",
  "title": "what the run was about", "task": "site#90", "task_status": "done",
  "summary": "one line a person reads in the list", "engine": "codex",
  "target": {"ref": "v1.4", "sha": "<40-char sha>", "env": "staging"},
  "checks": [{"name": "export", "result": "pass", "note": "the deciding number"}],
  "links": [{"label": "Log", "url": "https://..."}], "issues": ["site#90"]}]}
```

In `runs/<id>.json` only: `"report": "what the agent did, in markdown (up to 2,000 characters)"`.

- `title`, `task`, `task_status`, `report` are optional. `task` is the task a developer run worked on (`81` or
  `<repo>#81`), `task_status` its status after the run: `done`, `dropped`, `input-needed`, `on-hold`, `backlog` or `ready`.
  A kind ending in a number (`dev-81`) names that task too.
- `id`: lowercase letters, digits and dashes. `status`: `running`, `passed`, `failed`, `blocked`, `skipped`, `done`,
  `error`, `timeout` or `stopped`; a `running` run ten minutes past its `deadline` shows as lost.
- Check `result`: `pass`, `fail`, `blocked` or `skip`. Only `https://` links are shown.
- Never put logs, tokens or user data in a record: link to them.

### Usage snapshot

`usage.json` on the home repo's `agent-state` branch:

```json
{"schema_version": 1, "providers": [{"key": "codex", "observed_at": "2026-11-22T10:00:00Z", "source": "cli",
  "auth_state": "ok", "error": "", "quota_reached": false, "credits": null,
  "windows": [{"name": "Five-hour", "used_percent": 42.0, "window_minutes": 300, "resets_at": "2026-11-22T13:00:00Z"}]}]}
```

Provider keys: `antigravity`, `claude-code`, `codex`. `auth_state` `not_authenticated` shows "Sign-in required";
`used_percent: null` stays unknown.

## Develop

- Kotlin, Jetpack Compose (own palette and type scale in `Theme.kt`; the screens are stateless in `Screens.kt`), Glance
  for the widget, WorkManager for the background refresh, OkHttp against the GitHub REST API.
- In `boss/`: `./gradlew testDebugUnitTest assembleRelease` (JDK 17–21; an Android SDK through `local.properties`
  `sdk.dir` or `ANDROID_HOME`). The unit tests cover the card / status logic and the markdown parser; `ScreenshotTest`
  renders every screen, light and dark, and `WidgetRenderTest` the widget, to `app/build/screens/` (Robolectric, no
  device). Look at them for any UI change and add a case for a new screen. CI uploads them as the `screens` artifact.
- Dependencies come through Google's mirror of Maven Central first (`settings.gradle.kts`): Maven Central
  rate-limits shared cloud IPs with 429s.
- **The app mirrors `scripts/task.py`** (`Model.kt`: statuses, the card format, markers, task repos, the workstream
  filter's `matches`). Change both in the same commit. The cases in [`tests/fixtures/`](../tests/fixtures) (cards,
  statuses and `Waiting on:` lines, status changes, claims) are read by both `scripts/test_fixtures.py` and
  `FixturesTest.kt`, so a format change made on one side only fails a test; add a case there for a new rule.
- **Signing:** [`.github/workflows/boss.yml`](../.github/workflows/boss.yml) signs release APKs with the key in the repo
  secrets `BOSS_KEYSTORE_B64` (base64 of the keystore, alias `boss`) and `BOSS_KEYSTORE_PASSWORD`, so each release
  installs over the last. Without them (a fork, a PR, a local build) the APK is debug-signed and nothing is published.
  To ship your own build, set your own pair of secrets; a phone can't update between builds signed with different keys.
