# Factory Slack formatting kit

One live task card, a short thread history, and a decision card when someone needs to answer. These files contain sample data only. They do not connect to Slack, require Brain Core, or assume a particular Factory connector or tracker.

## Start here

1. Copy this folder into your Factory workspace at `templates/slack/`. Paste [the agent rules](factory-agent-rules.md) into Factory’s project instructions (for example, `AGENTS.md` if your setup uses it).
2. Render these JSON payloads with your task data. For a visual preview, paste the `blocks` array as `{"blocks": [...]}` into [Slack’s Block Kit Builder](https://app.slack.com/block-kit-builder/); do not send the example payloads to a channel.
3. Connect the message operations to your existing, approved Slack integration. Start with thread replies instead of buttons. If the integration only posts text, send the rendered top-level `text`; if it cannot edit or thread, use the linked tracker as the live view rather than posting duplicate cards.

| Example | Use it for |
| --- | --- |
| [Live task](live-task.json) | One editable snapshot with status, priority, owner, latest update and a tracker link. |
| [Milestone](milestone.json) | One short reply for a meaningful change. |
| [Decision: reply](decision-reply.json) | Default: a question, recommendation, evidence and explicit reply codes. |
| [Decision: buttons](decision-buttons.json) | Same decision with functional buttons once an interaction handler is wired. |

All four are complete message bodies apart from routing fields such as channel and timestamp. Replace the fictional `FAC-042`, people, decision ID, links and text throughout both `text` and `blocks`. Render from structured task fields, not global string replacement against raw JSON. Keep top-level `text` useful on its own for notifications, screen readers and text-only delivery. Escape `&`, `<` and `>` in inserted Slack text, prevent formatting delimiters from leaking out of dynamic values, and construct link markup only from validated tracker URLs and safe labels. Keep channel-wide mentions out of generated text. Keep headers under 150 characters and section text under 3,000; trim dynamic fields before building links or formatting.

## Posting contract

| When | Slack operation |
| --- | --- |
| First card for a task | Post it at the top level. Save the returned `channel` and `ts` against the stable task ID. |
| Task state or latest note changes | Update that message with both `text` and `blocks`. Do not repost the card if editing is unavailable. |
| Meaningful milestone | Post a reply using the saved parent `ts` as `thread_ts`. Deduplicate by task and event ID. |
| Task needs a decision | Mark the live card `Decision needed` and name who it is waiting on. Post one decision reply instead of a separate blocked milestone. Save the decision message timestamp for later edits. |
| Decision recorded in the tracker | Replace the decision reply with a short resolved summary and no controls. Refresh the parent and post one decision-recorded milestone. If the edit fails, the handler must still reject stale actions. |

Use the same Slack app identity for posting and editing. An [incoming webhook](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/) alone does not return the posted timestamp or give you the edit flow. With the Slack Web API use [`chat.postMessage`](https://docs.slack.dev/reference/methods/chat.postMessage/) and [`chat.update`](https://docs.slack.dev/reference/methods/chat.update/). Persist the timestamps as strings; a thread reply goes to the parent, not to another reply.

## Decisions

- **Replies:** With an approved reply adapter, accept exact option codes such as `A` or `B` (case-insensitive), or `Ask: <question>` with nonempty text. Match the task thread to its one open decision and check the sender is allowed to answer. If there is no reply adapter, replace the reply instructions in both `text` and `blocks` with “Decide in the tracker” and link the decision there.
- **Buttons:** Enable [Slack Interactivity](https://docs.slack.dev/interactivity/handling-user-interaction/) on an approved app and route `block_actions` to its handler. The example IDs are `factory_decision_a`, `factory_decision_b` and `factory_decision_ask`; the values are example references such as `FAC-042:d-017:v1:A`. Resolve them against the current decision, message and workspace; check the actor’s Slack user ID and decision permissions. Verify [Slack’s request signature](https://docs.slack.dev/authentication/verifying-requests-from-slack/) and acknowledge a valid HTTP delivery within three seconds; process the tracker write idempotently. **Ask** prompts for a question; it never records a choice. Keep the visible reply or tracker alternative in the button version as well.
- **Source of truth:** A click or reply is not a recorded decision until the tracker write succeeds. If the write fails, keep the decision pending. Ignore duplicate deliveries, reject stale choices, and do not resume the agent on a question or unrecorded choice. If the decision is replaced or withdrawn, invalidate its controls and update the old reply.

Adapted from [Brain Core’s live card, milestone and decision renderers](https://github.com/TimurBerdiev/brain-core/blob/fd2c4301bf2ff6f7a9f52539387619d101abc4c8/scripts/slack_bridge.py#L564-L864).
