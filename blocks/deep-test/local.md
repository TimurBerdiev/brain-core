---
name: deep-test-local
description: This workspace's part of the deep-test block - the product repo, scenario catalog, helpers, test account, evidence store and how a scheduled run is launched. Read together with the deep-test skill whenever it runs.
---

# Deep test: <product>

The [deep-test](../deep-test/SKILL.md) skill says how; this file says what is ours. Where they disagree, this file wins. Fill in every `<placeholder>`; cut what doesn't apply.

- **Product repo:** `<owner/repo>` (`repos/<repo>`); failures go to its task queue.
- **Catalog:** `<repo>/acceptance/` (one file per scenario, README with the helpers). **Helpers:** `<scripts/acceptance/*>`, incl. the cleanup: `<cleanup command> --env <env> --prefix "Deep test <run id>"`.
- **Test account:** `<test account>`, a dedicated account that holds nothing but test data (exempt from plan limits if the product has them). Sign in: `<token command> <env>`.
- **Staging commit / freeze:** `<how to read what staging runs, and the release's freeze status command>`.
- **Time budget:** `<e.g. 90 min>`.
- **Log:** `<repo>/deep-test-log.md`. **Evidence store:** `<private bucket or folder, and the link to show>`.
- **Launch:** `<how the scheduled run starts (e.g. by the release run, step 8, or the orchestrator), engine and time limit>`.
- **Helper quirks:** `<anything a run needs to know about the helpers or the product's media>`.
- **Authorized by:** `<the CLAUDE.md rule and its date>`.
