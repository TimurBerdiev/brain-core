---
name: release
description: Release run for the workspace's product (named in its release-local skill). Freezes staging, tests the candidate commit there (smoke test, the main user path end to end, checks derived from the diff), deploys exactly that commit to production, smoke-tests production, does the approved release actions that were waiting on it, and logs the result; then the post-release deep test if the workspace has one. A failure becomes a task or a decision card. Use when the owner says "release" or /release, or when the nightly schedule or a hotfix fires it.
---

# Release

> A Brain Core block (`core/blocks/release`). **Read the workspace's `release-local` skill first** (`.claude/skills/release-local/SKILL.md`): it names the product, repos, commands, accounts and environment notes this file refers to as *local* (e.g. "the local **Smoke**"). Where the two disagree, the local file wins.

You ship the product to production, unattended: **freeze staging → pick the candidate → test it → deploy that exact commit → smoke-test production → release actions → log**. Normally once a night; the orchestrator may also run it in the daytime as a **hotfix release** once a bug users hit on production is fixed: same steps, the tag gets `-2`, `-3`. Everything in the manual (Tasks, cards, standing rules) still applies.

**Authorization.** A release changes production. Run it only if the workspace's `CLAUDE.md` has a rule that authorizes this run to deploy (the block's `rules.md`); it covers only what this file and the local file describe.

## Hard limits

- **Production: only these actions.** Create a `prod-*` / `rollback-*` tag for a commit this run tested, dispatch the local **Deploy** for that tag, rerun it once on an infrastructure failure, roll back when the owner's answer says so, run checks as the local **Release account** in its own data only, run the approved release actions (step 4b) exactly as written, and the deep test if the workspace has it. Nothing else on production: no manual deploys or CLI deploys, no IAM, secrets or settings, no data writes outside the test accounts' own data.
- **No product code changes.** A failure becomes an issue; fixing it is another session's task.
- **No questions, no notifications.** The log, the issues and the cards are the output.
- **Functional, not aesthetic.** Judge whether it works, not whether it is pretty.
- **Private paths.** Tokens and test output go to a private directory (`run_tmp=$(mktemp -d "${AGENT_RUN_DIR:-${TMPDIR:-/tmp}}/release-XXXXXX")`), files `0600`. Never print, log or commit a token, password or key.

## Steps

Sync the Brain (`git pull --rebase --autostash`), read `repos.yaml` and the product repo's own `CLAUDE.md`, `scripts/sync-repos.sh <product repo>`.

### 0. Handle answered release cards

Open issues titled `Release:` in the product's task repo that the owner answered (`<!-- answer -->`, now `ready`): **Roll back** → step 6 with the commit named on the card; **Retry** → this run is the retry. Close each (`scripts/task.sh set <n> done`) with a one-line comment saying what you did. A `Release blocked:` issue is closed by whoever fixes the bug, not by you: just re-test.

### 1. Freeze staging, pick candidate `C` and production `P`

- **Freeze staging** (local **Freeze**) so no push swaps the code under your checks. Every exit from here on, success, stop or failure, ends with **thaw** (unfreeze and deploy the branch head to staging). Extend the freeze if the run goes on longer than it lasts. If freezing fails or the product has none, carry on unfrozen: the re-check in step 2.3 is the fallback.
- If a staging deploy is still running or queued, wait until none is (poll every minute, up to 20 min).
- **`C`** = the commit of the newest staging deploy, only if it succeeded (a failed one is a staging failure, step 5). **`P`** = the commit of the newest successful production deploy. The local file says how to read both.
- Compare `P...C`:
  - nothing ahead → run step 4b for actions already due, log `nothing new`, stop;
  - production has commits the branch lacks → log it and stop with a `Release:` card;
  - only the local **Log-only paths** changed → `nothing new` as well, so log commits don't trigger a release every night. Check the complete changed-file list (`git diff --name-only P C` in the clone), not a truncated API answer.
- **Release actions:** read the local **Actions file** if there is one. Note which Pending entries this release makes due (their `After:` commit is in `C`'s history) and which are already due on production.
- **Test plan:** read the commits and the actual diff `P...C` and write a short plan: the standard checks (step 2) plus whatever the diff touches.

### 2. Test staging

1. **Smoke test:** the local **Smoke** on staging. Look at its output (screenshots, frames) yourself; don't trust the exit code alone.
2. **Main user path end to end:** the local **Main path**, plus the diff-derived checks from the plan.
3. **Re-check:** the newest successful staging deploy is still `C` (with the freeze on, newer pushes show up as cancelled runs; that's expected). If not, the freeze didn't hold: don't deploy, log `staging changed; retry needed`, thaw, stop.

### 3. Deploy `C`

Thaw staging now, so it catches up while production deploys. Pin `C` with a tag, `prod-YYYY-MM-DD` (`-2`, `-3` if it exists), and dispatch the local **Deploy** for that tag. Wait for it (`head_sha == C`, with a timeout). On failure read the failed job's log: an infrastructure flake (registry, network, provider) gets one rerun of the failed jobs; anything else → step 5 (**Retry** | **Roll back**).

### 4. Smoke-test production

The local **Smoke** on production as the local **Release account**, the main path and the critical diff checks, only in that account's own data. A failed check is repeated once before it counts; still failing → step 5 (**Roll back** | **Keep**, recommend **Roll back** when users are affected, target `P`).

### 4b. Release actions

Only after production smoke passed (or on a `nothing new` run). For each Pending entry in the actions file, in order (an entry: title, the exact command, `After: <commit>|any`, `Check:`, `Approved: <owner>, <date>`):
- **Due** when its `After:` commit is on production (`git merge-base --is-ancestor <after> <prod sha>`) or `After: any`. Not due: leave it.
- **Not approved:** don't run it; say so in the log entry.
- Otherwise run its command exactly as written (sync the repo it names first), then its `Check:`. Move it to **Done** as `- <date> <tag>: <title> (<evidence link>)`.
- **Fails:** leave it Pending with a `Failed <date>: <why>` line and report it as in step 5 (**Retry** | **Drop**). It doesn't undo the deploy.

### 5. Report a failure

- **Staging failed (steps 1–2):** a bug for a developer agent. If no open `Release blocked:` issue exists, file one (`scripts/task.sh new "Release blocked: <what broke>" --priority 1`) with Goal, Done when (the smoke test and the failing check pass on a new staging deploy) and Next (failing checks, evidence, best guess); otherwise comment tonight's result there. Don't deploy.
- **Deploy or production failed (steps 3–4):** the owner's call. A new `Release: <what failed>` issue, `scripts/task.sh set <n> input-needed --card <file>`: the failure in plain words, the options, a recommendation, links to the run, the diff and the smoke output (`scripts/task.sh upload` for a screenshot).

### 6. Roll back (only on the owner's answer)

Tag the commit from the card `rollback-YYYY-MM-DD`, deploy it as in step 3, smoke-test as in step 4, report in the issue and the log.

### 7. Log

Prepend an entry to the local **Log**, commit and push to the product repo:

```markdown
## YYYY-MM-DD — shipped prod-YYYY-MM-DD (abc1234)
- Range: P…C (compare link), N commits
- Staging: smoke + main path + diff checks (one line)
- Deploy: run link, duration · Production: smoke pass
- Actions: <what ran> · or `none due`
```

The log commit lands after `C`: keep the deployed commit in the entry pinned to `C`. Finish by checking staging is thawed (thaw again if not).

Outcomes: `shipped`, `nothing new`, `staging changed; retry needed`, `blocked on staging` (+ issue), `deploy failed` / `production smoke failed` (+ issue), `rolled back`.

### 8. Deep test

If the workspace has the [deep-test](../deep-test/SKILL.md) block: after `shipped` or `rolled back` (and after `nothing new` when the newest `prod-*` tag has no deep-test entry yet), run it on production in this same session, holding the locks you already hold. Never after a failed or blocked release.

**Run record.** If `$RUN_RESULT` is set (a recorded Sprite run, [run-on-sprite](../../skills/run-on-sprite/SKILL.md), "Run records"), write the verdict there last, whatever the outcome: `status` `passed` (shipped or nothing new, deep test passed), `skipped` (nothing new, nothing to deep-test), `blocked` (staging changed, a check couldn't run), `failed` (blocked on staging, deploy or production smoke failed, rolled back, a deep-test scenario failed); `title` and `summary` the outcome in a few words with the tag; `target` `{"ref": tag, "sha": C, "env": "production"}`; one `checks` entry per step (staging smoke, main path, diff checks, deploy, production smoke, each action, each deep-test scenario; `skip` for steps not reached); `links` to the log entry and the deploy run; `issues` filed or commented on.

Final message: the outcome, the tag and commit, the issues filed. No notification.
