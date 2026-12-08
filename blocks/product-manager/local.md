---
name: product-manager-local
description: This workspace's part of the product-manager block - the product, its repo and PM log, the data sources with how to reach them, and the internal accounts to exclude. Read together with the product-manager skill whenever it runs.
---

# Product manager: <product>

The [product-manager](../product-manager/SKILL.md) skill says how; this file says what is ours. Where they disagree, this file wins. Fill in every `<placeholder>`; cut what doesn't apply.

- **Product repo:** `<owner/repo>` (`repos/<repo>`); tasks go to `--ws <workstream>`, titled `<title prefix>`. Context: `<roadmap / strategy doc>`; private takes: `<workstream notes>`.
- **PM log:** `<repo>/pm-log.md`.
- **Funnel:** `<first visit → step → … → core outcome, as event names>`.
- **Internal accounts:** `<how to exclude them in a query: the analytics tool's test-account filter, ids of the release and deep-test accounts, localhost>`.

## Data

- **Analytics:** `<tool, project id, how the agent reaches it (MCP server, API key in a private file)>`. What is tracked: `<event catalog, or where it is documented>`.
- **Errors:** `<error tracking>`.
- **User feedback:** `<form / survey id, its fields, the tool to read it>`.
- **Agent feedback:** `<the event or endpoint agents' reports land in, and its fields>`.
- **Inbox:** `<the analytics tool's report inbox: how to list, read, suppress and resolve, and the note to leave>`, or `none`.
- **Costs:** `<billing export table and how to query it from the agent machine; credits and their expiry>`.
- **Production database:** `<read-only access, if any>`.
