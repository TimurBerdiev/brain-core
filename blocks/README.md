# Building blocks

Parts to build a Brain from, taken from a Brain that runs them every day. Add the ones you need:

```bash
core/init.sh --add                          # list the blocks
core/init.sh --add release deep-test prod-access
```

A block has up to three parts, and `--add` puts each in place (it never overwrites anything):

| Part | What `--add` does | Who edits it |
|---|---|---|
| `SKILL.md`, the skill | links `.claude/skills/<block>` → `core/blocks/<block>` | nobody: it lives in core and improves with each `scripts/core.sh pull` |
| `local.md`, your part | copies it to `.claude/skills/<block>-local/SKILL.md` | you: your product, repos, commands, accounts, quirks. The skill reads it first; where they disagree, yours wins |
| `rules.md`, a rule | adds it to the **Rules** section of your `CLAUDE.md` (marked `<!-- block: <name> -->`) | you: fill in its `<placeholders>`, reword it as you like |

So the generic how-to stays shared and your specifics stay private. If you improve a block's skill in a way others would want, that's a change to core (`core/MANUAL.md`, "Core").

| Block | Parts | What it gives you |
|---|---|---|
| [release](release/SKILL.md) | skill, local, rule | Nightly release (and daytime hotfix): freeze staging, test the candidate commit, deploy exactly that commit to production, smoke-test it, run approved release actions, log. A failure becomes a task or a card |
| [deep-test](deep-test/SKILL.md) | skill, local, rule | Acceptance run after a release: agents use each feature end to end as a test account, from a scenario catalog in the product repo; one task per broken feature |
| [product-manager](product-manager/SKILL.md) | skill, local | Daily product-manager run: analytics, errors, user and agent feedback, cloud costs, the analytics tool's inbox; routine fixes straight to the developer queue, every real choice to you as a card; then one `agent:pm` task |
| [orchestrator](orchestrator/local.md) | local | Your job table for the [orchestrator](../skills/orchestrator/SKILL.md) on Sprites ([SPRITES.md](../SPRITES.md)): when the release, PM and hotfix runs are due, engine flags, quota reserves |
| [prod-access](prod-access/rules.md) | rule | Staging is the agents' to change freely; production needs your OK for each change, except runs a rule authorizes by name |
| [task-ownership](task-ownership/rules.md) | rule | In repos shared with collaborators: their tasks are read-only to your agents unless you ask about that specific task |
| [fix-friction](fix-friction/rules.md) | rule | When tooling cost an agent real time, it leaves the fix where the next agent will look |

The developer run is [autopilot](../skills/autopilot/SKILL.md), always linked. All runs follow the manual: one chunk per run, cards for decisions, no notifications. **Release and deep test change production:** their rule is the authorization; keep it only if you mean it.

**Had the old samples** (`core/templates/skills/`)? Move what you changed into the block's `-local` file, delete your copy of the skill, and `core/init.sh --add <block>` to link the core one.
