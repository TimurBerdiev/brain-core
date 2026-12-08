---
name: deep-test
description: Acceptance run for the workspace's product after a release (named in its deep-test-local skill). Agents use the product feature by feature, end to end, as a customer would, from the scenario catalog in the product repo, signed in as a dedicated test account; each broken feature becomes a task. Use when the owner says "deep test" or /deep-test, or after the release run. One run = one release tag (or one staging commit).
---

# Deep test

> A Brain Core block (`core/blocks/deep-test`). **Read the workspace's `deep-test-local` skill first** (`.claude/skills/deep-test-local/SKILL.md`): it names the product repo, catalog, helpers, test account and evidence store this file refers to as *local*. Where the two disagree, the local file wins.

The release proves production is up; this run proves the features work. Everything in the manual (Tasks, cards, standing rules) still applies.

**Authorization.** On production this run creates, changes and deletes the test account's own data. Run it there only if the workspace's `CLAUDE.md` has a rule that authorizes exactly that (the block's `rules.md`).

## The catalog

A scenario is a short Markdown file in the local **Catalog** that a fresh agent can act on alone:

```markdown
# Export a video
Priority: core | normal
Specs: <spec ids this covers, to match against the release diff>
Needs: <another scenario whose project this one uses, if any>

## Act
<what the user (or their agent) does, step by step, through the product only>

## Expect
- <a measurable result: "the download is an MP4 of 30–40 s", "the page shows 3 scenes">
```

The catalog's README lists the **helpers** that do the measuring: a client for the product's API, a browser probe for the UI, a media check, a cleanup script that deletes the run's projects by name prefix.

## Hard limits

- **Production: only the test account's own data, through the product.** Create, change and delete its projects, uploads and exports. Nothing else: no deploys, no other accounts' data, no IAM, secrets or settings, no billing.
- **No product code changes.** A failure becomes an issue. A small bug in a helper may be fixed in the same run.
- **No questions, no notifications.** The log and the issues are the output.
- **Functional, not aesthetic.** Whether a feature works, not how good the result looks.
- **Private paths.** `export AGENT_RUN_DIR=${AGENT_RUN_DIR:-$(mktemp -d)}`; tokens, passwords, screenshots and downloads go there, never into git or the log. Read a password once into a `0600` file, pass it through the helpers' environment, delete it with the tokens.

## Steps

Sync the Brain and `scripts/sync-repos.sh <product repo>`; read the product repo's `CLAUDE.md` and the catalog README.

### 1. Pick what to test

- **production:** the newest release tag (`git tag -l 'prod-*' --sort=-creatordate | head -1`) with no entry in the local **Log**. None → stop with one line.
- **staging:** the commit staging runs now. Skip while a release has staging frozen: it changes under you otherwise.

Run id: `YYYYMMDD-HHMM` (UTC). Every project the run makes is named `Deep test <run id> <scenario>`, so cleanup finds them.

If an earlier run stopped before reporting, look at its preserved run directory and log first: resume that run id, check the evidence of its finished scenarios yourself, finish the rest, and write one log entry.

### 2. Plan

All `core` scenarios; those whose `Specs:` the release diff touches (the range the release used, from its log); then `normal` ones, the longest-unrun first (from the log), within the local **Time budget**. Order by `Needs:`.

### 3. Run

Sign in as the local **Test account** (refresh the token before it runs out). Give each scenario to its own subagent, at most 3 at a time, a `Needs:` scenario only after the one it needs. The brief holds the scenario text, the run id, the environment, a needed project's id, the helper list and `AGENT_RUN_DIR=<run dir>/<scenario>`, plus these rules: act as the scenario says, only through the product (no reading its code or prompts); measure with the helpers, not by eye; finish with `pass | fail | blocked`, one line per Expect bullet (met or not, with the number), the evidence paths, and for a failure the steps and expected vs seen. **No hints about known bugs.**

- **Check each result yourself:** open its key evidence (a screenshot, the helper's JSON) before you accept a pass or a fail.
- A failure is retried once with a fresh subagent and a fresh project; only a second failure counts (note the flake).
- `blocked` = couldn't run for a reason outside the feature (a limit, a token, a helper bug); say what, and fix a small helper bug in the same run.
- **Shared resources get a lock, every lock a deadline.** One browser on one machine: serialize browser measurements with a `flock` in the run directory, including the setup that changes the measured project; release it between independent probes. Read-only API calls and server-only scenarios don't need it. Wrap every command under a lock in `timeout` with a kill deadline (`flock <lock> timeout --kill-after=30s 10m <cmd>`); in an interactive terminal use `timeout --foreground`, or job control can stop both the probe and its timeout while the lock stays held. A hung probe holding a lock stalls every queued check.
- **Bounded waits that test the parsed field.** A shell loop waiting for a status has a limit and compares the parsed value (`jq -r .status` is `done`), never a substring: `grep '"busy"'` also matches `"busy":0` and spins.

### 4. Clean up

The cleanup helper with the run's prefix (`--dry-run` first). Fixtures stay. Delete the tokens and password files.

### 5. Report

In this order, so a slow upload can't cost the log:
- **Log:** a new entry at the top of the local **Log**: run id, environment, tag or commit, account, one row per scenario (result, the number that matters, evidence link), flakes and blocked ones with why. Commit, `git pull --rebase`, push.
- **Failures:** each becomes `Deep test: <feature>: <what broke>` in the product's task queue (`scripts/task.sh new ... --priority 1` for a `core` scenario) with Goal, Done when (the scenario's Expect passes again), steps, expected vs seen, evidence links. An open issue with the same feature and symptom gets a comment instead.
- **Rollback (production only):** a broken `core` path real users hit → a `Release:` card on a new issue (**Roll back** | **Keep**, the failure in plain words, a recommendation), `input-needed`; the [release](../release/SKILL.md) block's step 0 acts on the answer.
- **Evidence:** upload each scenario's evidence to the local **Evidence store** and link it. Scrub authentication tokens first (browser and network captures, saved local storage); never upload passwords, token files or browser profiles. Run the upload under `timeout`; if it stalls, upload the rest later rather than wait.
- **Run record:** if `$RUN_RESULT` is set (a recorded Sprite run, [run-on-sprite](../../skills/run-on-sprite/SKILL.md), "Run records"): `status` `failed` if any scenario failed, else `blocked` if any was blocked, else `passed`; `summary` like "4 scenarios: 3 pass, 1 blocked (export: plan cap)"; `target` the tag (or `null`), the full commit and `env`; one `checks` entry per scenario with the deciding number or symptom as `note`; `links` to the log entry and the evidence; `issues` filed or commented on.

Final message: the tag or commit, pass/fail/blocked per scenario, the issues filed. No notification.
