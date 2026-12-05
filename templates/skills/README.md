# Sample skills

Starting points for the scheduled runs beyond `autopilot`, taken from a Brain that runs them every day. They are **not linked** by `init.sh`, so no agent loads them until you adopt one:

```bash
mkdir -p .claude/skills/<name> && cp core/templates/skills/<name>/SKILL.md .claude/skills/<name>/
```

Then replace every `<placeholder>` with your product's details (repos, environments, tools, accounts) and cut what doesn't apply. The copy is yours: edit it freely, `core.sh pull` won't touch it.

| Sample | What the run does |
|---|---|
| [release](release/SKILL.md) | Nightly release: freeze staging, test the candidate commit, deploy exactly that commit to production, smoke-test it, log. A failure becomes a task or a card |
| [product-manager](product-manager/SKILL.md) | Daily product-manager run: read product analytics and user feedback, file routine fixes straight to the developer queue and everything else as decision cards, then work one `agent:pm` task |
| [orchestrator-jobs](orchestrator-jobs/SKILL.md) | Not a run: your job kinds, engine flags and reserves for the [orchestrator](../../skills/orchestrator/SKILL.md) on Sprites ([SPRITES.md](../../SPRITES.md)) |
| [deep-test](deep-test/SKILL.md) | Acceptance run after a release: agents use each feature end to end as a test account, from a scenario catalog in the product repo; one task per broken feature |

The developer run is [autopilot](../../skills/autopilot/SKILL.md) itself. All three samples follow the manual: one chunk per run, cards for decisions, no notifications, nothing on production beyond what the skill says. **Release and deep test change production**: adopt them only with a written rule in your `CLAUDE.md` that authorizes exactly that.
