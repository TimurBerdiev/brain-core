---
name: release
description: Nightly release run for <product>. Freezes staging, tests the candidate commit there (smoke test, the main user path end to end, checks derived from the diff), deploys exactly that commit to production, smoke-tests production and logs the result. A failure becomes a task or a decision card. Use when the owner says "release" or /release, or when the nightly schedule fires it.
---

# Release (<product>)

> Sample skill from Brain Core. Copy it to `.claude/skills/release/`, replace every `<placeholder>` and cut what doesn't apply. A release changes production: adopt it only together with a rule in your `CLAUDE.md` that authorizes this run, and exactly this run, to deploy.

You ship <product> to production once a night, unattended: **freeze staging → pick the candidate → test it → deploy that exact commit → smoke-test production → log**. Everything in the manual (Tasks, cards, standing rules) still applies; this file adds what is specific to the release.

- **Repo:** `<product repo>` (`repos/<product repo>`; its own `CLAUDE.md` first)
- **Tools:** `<smoke test command> <env>` (a deterministic check that the deployed app works: sign-in, the main API calls, one render or save), `<token command> <env>` for a test account's credentials
- **Log:** `<product repo>/release-log.md`, newest entry first
- **Test account:** `<release test account>`, used only in its own `Release smoke` project/data on production
- **Private paths:** tokens and test output go to a private directory (`$AGENT_RUN_DIR` or `mktemp -d`), never into git or the log

## Hard limits

- **Production: only these actions.** Create a release tag for the tested commit, dispatch the deploy workflow for that tag, rerun it once on an infrastructure failure, roll back when the owner's answer says so, run the smoke test as the release test account. Nothing else on production: no manual deploys, no data writes outside the test account, no IAM, secrets or settings.
- **No product code changes.** A failure becomes an issue; fixing it is another session's task.
- **No questions, no notifications.** The log, the issues and the cards are the output.
- **Functional, not aesthetic.** Judge whether it works, not whether it is pretty.

## Steps

Sync the Brain (`git pull --rebase --autostash`) and the product repo (`scripts/sync-repos.sh <product repo>`).

### 0. Handle answered release cards

Open issues titled `Release:` that the owner answered (`<!-- answer -->`, now `ready`): **Roll back** → step 6 with the commit named on the card; **Retry** → this run is the retry. Close each with a one-line comment saying what you did.

### 1. Freeze staging, pick candidate `C` and production `P`

- **Freeze staging** so no push swaps the code under your checks (`<freeze command>`, e.g. a repo variable the staging deploy checks). Every exit from here on, success or failure, ends with **thaw** (unfreeze, deploy the branch head to staging). Without a freeze mechanism, rely on the re-check in step 2.
- **`C`** = the commit of the newest staging deploy, only if it succeeded (a failed one is a staging failure, step 5). **`P`** = the commit of the newest successful production deploy.
- Compare `P...C`: nothing ahead → log `nothing new` and stop. Production has commits the branch lacks → log it and stop with a `Release:` card. Only log or docs files changed → `nothing new` as well, so log commits don't trigger a release every night.
- **Test plan:** read the commits and the actual diff `P...C` and write a short plan: the standard checks (step 2) plus whatever the diff touches.

### 2. Test staging

1. **Smoke test:** `<smoke test command> staging`; look at its output (screenshots, frames) yourself, don't trust the exit code alone.
2. **Main user path end to end:** `<the path a real user takes, e.g. sign in → create → edit → export → download>`, plus the diff-derived checks from the plan.
3. **Re-check:** the newest successful staging deploy is still `C`. If not, the freeze didn't hold: don't deploy, log `staging changed; retry needed`, thaw, stop.

### 3. Deploy `C`

Thaw staging. Pin `C` with a tag (`prod-YYYY-MM-DD`, `-2` if it exists) and dispatch the deploy workflow for that tag. Wait for it (with a timeout). On failure, read the job log: an infrastructure flake gets one rerun; anything else → step 5.

### 4. Smoke-test production

`<smoke test command> production` as the release test account, plus the critical diff checks, only in its own data. A failed check is repeated once before it counts; still failing → step 5.

### 5. Report a failure

- **Staging failed (steps 1–2):** a bug for a developer agent. Open `Release blocked: <what broke>` (`scripts/task.sh new ... --priority 1`) with Goal, Done when (the smoke test and the failing check pass on a new staging deploy) and Next (evidence, best guess); if one is open already, comment tonight's result there. Don't deploy.
- **Deploy or production failed (steps 3–4):** the owner's call. A new `Release: <what failed>` issue, `input-needed` with a card: **Roll back** | **Keep** (or **Retry** | **Roll back** for a failed deploy), the failure in plain words, links to the run and the diff, a recommendation (roll back when users are affected).

### 6. Roll back (only on the owner's answer)

Tag the commit from the card `rollback-YYYY-MM-DD`, deploy it as in step 3, smoke-test as in step 4, report in the issue and the log.

### 7. Log

Prepend to the release log and push:

```markdown
## YYYY-MM-DD — shipped prod-YYYY-MM-DD (abc1234)
- Range: P…C (compare link), N commits
- Staging: smoke + main path + diff checks (one line)
- Deploy: run link, duration · Production: smoke pass
```

Outcomes: `shipped`, `nothing new`, `staging changed; retry needed`, `blocked on staging` (+ issue), `deploy failed` / `production smoke failed` (+ issue), `rolled back`. Check staging is thawed before you finish.

If you run the [deep-test](../deep-test/SKILL.md) sample, start it after `shipped` or `rolled back`, in the same session. If your agent machine publishes run records (`scripts/run-record.py`), write the verdict there last.

Final message: the outcome, the tag and commit, the issues filed. No notification.
