---
name: release-local
description: This workspace's part of the release block - the product, repos, commands, accounts and environment notes the release skill refers to. Read together with the release skill whenever it runs.
---

# Release: <product>

The [release](../release/SKILL.md) skill says how; this file says what is ours. Where they disagree, this file wins. Fill in every `<placeholder>`; cut what doesn't apply.

- **Product repo:** `<owner/repo>` (`repos/<repo>`); release tasks go to its task queue (`--ws <workstream>` or `<repo>#n`).
- **Smoke:** `<smoke command> <env> --out <dir>`: a deterministic check that the deployed app works (sign-in, the main API calls, one render or save). What to look at in its output: `<e.g. frames.jpg shows two scenes with readable text>`.
- **Main path:** `<what a real user does end to end, e.g. sign in → create → edit → export → download>`, on `<staging URL>` / `<production URL>`.
- **Release account:** `<test account>`, signed in with `<token command> <env> <out file>`; on production it works only in its own `<Release smoke>` project/data.
- **Freeze:** `<freeze | thaw | status command>`, or `none`.
- **Staging and production commits:** `<how to read the newest successful staging deploy and production deploy, e.g. two gh api calls on the deploy workflows>`.
- **Deploy:** `<e.g. gh api -X POST repos/<owner/repo>/actions/workflows/deploy.yml/dispatches -f ref=$TAG -f 'inputs[environment]=production'>`.
- **Log-only paths:** `<files whose changes alone don't need a release: the release log, PM log, ...>`.
- **Log:** `<repo>/release-log.md`. **Actions file:** `<repo>/release-actions.md`, or `none`.
- **Environment:** `<where it runs (a cloud session, an agent machine), how credentials are found there, test-dependency quirks>`.
- **Authorized by:** `<the CLAUDE.md rule and its date>`.
