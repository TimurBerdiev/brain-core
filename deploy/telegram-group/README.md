# Shared Telegram Brain

This is a separate bot, Fly app, volume and GitHub credential. Never reuse the
personal bot token, webhook secret, volume, GitHub token, app, or private
checkout. GitHub issues and their comments are the durable shared record;
SQLite contains transport dedup, pending operations, poll references, relay
references and usage counters. The bot does not append daily files on every
capture: the issue body records the source and owners/votes are issue comments.
The collaborator can write daily summaries under `activity/YYYY-MM-DD.md`.

## Commands in an approved group

- `/idea`, `/task`, `/decision` followed by text, or as a reply to a message:
  capture an issue with the source, attribution and a kind label. Tasks are
  `ready`; ideas and decisions are `backlog` for triage.
- `/owner @username <item#>`: record a Telegram owner note on a group item.
  It does not assume that a Telegram handle is a GitHub login.
- `/vote Question | Option A | Option B`: open an anonymous five-minute
  Telegram poll and record final tallies on its decision issue.
- `/list [ideas|tasks|decisions]`: list up to eight open items from this chat.

Address commands explicitly (for example `/task@YourGroupBot`) if the group has
multiple bots. Ordinary conversation is ignored. If the collaborator is not
connected, mentions delivered by Telegram and replies to the bot get a short
fallback. Telegram privacy mode limits which messages are delivered; a reply to
the bot is the reliable way to reach it without disabling privacy mode.
Unknown groups are ignored; private chats get a group-only notice.

## Provision the pilot

1. In @BotFather, create a **new** bot and allow groups. Keep privacy mode on
   for replies, or turn it off if Telegram must deliver bare mentions. The
   bridge does not store or forward unaddressed group text in either mode.
   Do not make it a group administrator. In the intended group, send
   `/start@YourGroupBot ONE_TIME_CODE` with a fresh 16–64 character code.
   Before setting a webhook, run `python3 scripts/telegram_group_bridge.py
   --whoami-group ONE_TIME_CODE` in a shell with the group bot token bound.
   Copy the printed `TGROUP_CHAT_IDS` (negative; comma-separated for more groups).
2. Create the private shared repo (default `TimurBerdiev/brain-shared`), with
   labels `idea`, `task`, `decision`, `ready`, `on-hold`, `backlog`, and
   `input-needed`. Create an expiring fine-grained PAT restricted to **Issues:
   Read and write on this repo only**. Contents permission is not needed by the bot.
3. Create the separate Fly app `brain-telegram-group` and one encrypted 1 GB
   `tgroup_data` volume in `fra`. For the pilot, reuse the existing app and
   volume. Import secret values through
   `fly secrets import --stage -a brain-telegram-group` over stdin:
   `TELEGRAM_GROUP_BOT_TOKEN`, independent random `TGROUP_WEBHOOK_SECRET` (32–256
   Telegram-compatible characters), `BRAIN_SHARED_GITHUB_TOKEN`, and the paired
   `TGROUP_CHAT_IDS` configuration. Do not put values in shell arguments, logs,
   or chat. `TGROUP_GITHUB_REPO` and `TGROUP_STATE_DB` are in the Fly config.
4. From the repository root, run
   `fly deploy --config deploy/telegram-group/fly.toml --ha=false --remote-only`.
   From inside the Machine, run `python3 scripts/telegram_group_bridge.py
   --set-webhook https://brain-telegram-group.fly.dev/telegram`.
   Check `/healthz`, Telegram webhook registration, and that only the intended
   private group can capture items. Check GitHub before manually retrying a
   failed command. The worker retries failed final poll comments and accepted
   collaborator replies (until the relay expires for replies). A timeout after
   a remote write succeeds can result in a duplicate.

   Fly stops the group bot when idle and starts it on the next incoming webhook.
   Queued poll and collaborator reply retries wait for the machine to wake;
   collaborator replies still expire after 24 hours.

## Optional collaborator

The relay stays off unless both `DEVIN_API_KEY` and `TGROUP_AGENT_SESSION_ID` are
set. Create a fresh, dedicated Devin session with no inherited private
conversation, shared memory, checkouts, connectors or credentials. Limit its
GitHub access to `TimurBerdiev/brain-shared` and install the
[collaborator instructions](../../scripts/telegram_group_collaborator_prompt.md).
Give the session its own `BRAIN_SHARED_GITHUB_TOKEN` scoped to Issues and
Contents read/write on that repo only; the bridge's token still requires Issues
access only. Provisioning isolation is required: the relay prompt cannot enforce
the remote session's access independently.

- `TGROUP_AGENT_SESSION_ID`: explicit ID of the dedicated collaborator session; no default.
- `TGROUP_DEVIN_ORG_ID`: paying Devin org; defaults to Timur's organization.
- `DEVIN_API_KEY`: session API credential, separate from GitHub and Telegram.
  Personal keys (`apk_user_` prefix) use Devin API v1; all other keys use the organization-scoped v3 endpoint.
- `TGROUP_COS_REPLY_TOKEN`: independent 32–256 character bearer token. Give it
  to the bridge and the dedicated collaborator via their secret stores, not in a prompt.
- `TGROUP_PUBLIC_URL`: HTTPS origin without a trailing slash; defaults to
  `https://brain-telegram-group.fly.dev`.
- `TGROUP_RELAY_DAILY_LIMIT` / `TGROUP_RELAY_USER_DAILY_LIMIT`: hard caps of 40
  relays per bot and 10 per user respectively, per Europe/Vienna calendar day,
  persisted across restarts. Failed attempts count; commands never do. The bot
  warns once per exhausted quota each day. These are request limits, not a
  monetary cap; apply an organization-side usage budget as well.

The relay forwards capped, untrusted message and reply text, group/sender
metadata, shared repo name and an opaque reference. The collaborator can post
one reply to `POST /cos/reply` within 24 hours using the reply bearer token and
JSON `{"relay_id":"…","text":"…"}`. The bridge binds the reply to the original
chat, message and thread and does not accept a caller-supplied destination.
To disable the pilot, remove the webhook with `--delete-webhook`, stop its
Machine, and revoke the dedicated credentials if appropriate.
