---
name: deep-test
description: Acceptance run for <product> after a release. Agents use the product feature by feature, end to end, as a customer would, from the scenario catalog in the product repo, signed in as a dedicated test account; each broken feature becomes a task. Use when the owner says "deep test" or /deep-test, or after the release run. One run = one release tag (or one staging commit).
---

# Deep test (<product>)

> Sample skill from Brain Core. Copy it to `.claude/skills/deep-test/`, replace every `<placeholder>` and cut what doesn't apply. On production it creates and deletes the test account's own data: adopt it only together with a rule in your `CLAUDE.md` that authorizes exactly that.

The release proves production is up; this run proves the features work. Everything in the manual (Tasks, cards, standing rules) still applies.

- **Repo:** `<product repo>`. **Catalog:** `<acceptance catalog path>` (e.g. `acceptance/`): one file per scenario, plus a README with the helpers. **Log:** `<product repo>/deep-test-log.md`, newest first.
- **Environment:** `production` (after a release) or `staging`, always as `<test account>`, a dedicated account that holds nothing but test data (exempt from plan limits if your product has them). Credentials: `<token command> <env>`.
- **Private paths:** tokens, screenshots and downloads go to `$AGENT_RUN_DIR` (or `mktemp -d`), never into git or the log.

## The catalog

A scenario is a short Markdown file a fresh agent can act on alone:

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

Helpers (`<helper scripts>`) do the measuring: a client for your API, a browser probe for the UI, a media check, a cleanup script that deletes the run's projects by name prefix.

## Hard limits

- **Production: only the test account's own data, through the product.** Create, change and delete its projects, uploads and exports. Nothing else: no deploys, no other accounts' data, no IAM, secrets or settings, no billing.
- **No product code changes.** A failure becomes an issue. A small bug in a helper may be fixed in the same run.
- **No questions, no notifications.** The log and the issues are the output.
- **Functional, not aesthetic.** Whether a feature works, not how good the result looks.

## Steps

Sync the Brain and `scripts/sync-repos.sh <product repo>`; read the catalog README.

### 1. Pick what to test

- **production:** the newest release tag with no entry in the log. None → stop with one line.
- **staging:** the commit staging runs now (skip while a release has staging frozen).

Run id: `YYYYMMDD-HHMM` (UTC). Every project the run makes is named `Deep test <run id> <scenario>`, so cleanup finds them.

### 2. Plan

All `core` scenarios; those whose `Specs:` the release diff touches; then `normal` ones, the longest-unrun first (from the log), within a time budget (`<e.g. 90 min>`). Order by `Needs:`.

### 3. Run

Give each scenario to its own subagent, a few at a time, a `Needs:` scenario only after the one it needs. The brief holds the scenario text, the run id, the environment, a needed project's id, the helper list and a private evidence directory, plus these rules: act as the scenario says, only through the product (no reading its code or prompts); measure with the helpers, not by eye; finish with `pass | fail | blocked`, one line per Expect bullet (met or not, with the number), the evidence paths, and for a failure the steps and expected vs seen. **No hints about known bugs.**

- Check each result yourself: open its key evidence before you accept a pass or a fail.
- A failure is retried once with a fresh subagent and a fresh project; only a second failure counts (note the flake).
- `blocked` = couldn't run for a reason outside the feature (a limit, a token, a helper bug); say what.
- Shared resources (one browser, one test account's quota) get a lock, and every command under a lock gets a timeout with a kill deadline: a hung probe holding a lock stalls the whole run.

### 4. Clean up

The cleanup helper with the run's prefix (dry run first). Fixtures stay. Delete the tokens.

### 5. Report

- **Evidence:** upload each scenario's evidence to `<private evidence store>` (scrub tokens first; no passwords, no browser profiles) and link it.
- **Log:** a new entry at the top of the log: run id, environment, tag or commit, account, one row per scenario (result, the number that matters, evidence link), flakes and blocked ones with why. Commit and push.
- **Failures:** each becomes `Deep test: <feature>: <what broke>` (`scripts/task.sh new ... --priority 1` for a `core` scenario) with Goal, Done when (the scenario's Expect passes again), steps, expected vs seen, evidence links. An open issue with the same feature and symptom gets a comment instead.
- **Rollback (production only):** a broken `core` path real users hit → a `Release:` card (**Roll back** | **Keep**, the failure in plain words, a recommendation), `input-needed`; the [release](../release/SKILL.md) sample's step 0 acts on the answer.

Final message: the tag or commit, pass/fail/blocked per scenario, the issues filed. No notification.
