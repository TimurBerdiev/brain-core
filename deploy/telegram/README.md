# Run the private Brain Telegram pilot on Fly.io

This runs one always-on Machine in Frankfurt behind Fly's HTTPS proxy, with one persistent 1 GB SQLite volume. There is no shared database or second replica. Application ingress is authenticated `POST /telegram` and, when the private relay is enabled, separately authenticated `POST /cos/reply`. `GET /healthz` returns an empty liveness response. Do not publish port 8787 directly.

## 1. Create the Fly app and its volume

Install [flyctl](https://fly.io/docs/flyctl/install/) and create/sign into a [Fly.io account](https://fly.io/dashboard). Confirm the target organization and [Machine and volume charges](https://fly.io/docs/about/pricing/) before creating resources. From the root of this checkout:

```bash
APP=brain-telegram-timur
CONFIG=deploy/telegram/fly.toml
fly auth login
fly launch --config "$CONFIG" --name "$APP" --region fra --copy-config --no-deploy \
  --no-db --no-redis --no-object-storage --ha=false
fly volumes create telegram_data --app "$APP" --region fra --size 1
```

Use an available app name if the example is taken, and use the actual name in every command and webhook URL. Create the volume only once. There is nothing to start yet: without credentials the service intentionally fails to start.

## 2. Pair the bot and inject credentials

The owner creates a dedicated bot in [@BotFather](https://t.me/BotFather), disables group joins, and leaves inline mode off. Verify the bot's name, open a private chat, and send the pairing command produced below. Pair **before** registering a webhook. The pairing helper reads the official Telegram API and prints only the matched numeric IDs. Do not use a third-party bot to look them up.

On a trusted local machine, start a Bash subshell. Disable command tracing so neither the token nor the keys appear in logs. The variables below are never passed as credential arguments:

```bash
bash
set +x
APP=brain-telegram-timur
CONFIG=deploy/telegram/fly.toml
read -rs -p 'BotFather token: ' bot_token; printf '\n'
pairing_code=$(python3 -c 'import secrets; print(secrets.token_hex(12))')
printf 'Send privately to your bot: /start %s\n' "$pairing_code"
# After sending that message:
TELEGRAM_BOT_TOKEN="$bot_token" python3 scripts/telegram_bridge.py --whoami "$pairing_code"
```

In [GitHub token settings](https://github.com/settings/personal-access-tokens/new), create an expiring fine-grained token for **only** `TimurBerdiev/brain`, **Issues: Read and write** and implicit Metadata read; no Contents access. Opt in only if sending selected private issue content through Telegram's cloud is acceptable. Continue in the same subshell:

```bash
read -rs -p 'Brain GitHub token: ' github_token; printf '\n'
read -r -p 'Paired Telegram user ID: ' user_id
read -r -p 'Paired Telegram private chat ID: ' chat_id
webhook_secret=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
callback_key=$(python3 -c 'import secrets; print(secrets.token_hex(32))')

printf '%s=%s\n' \
  TELEGRAM_BOT_TOKEN "$bot_token" \
  TELEGRAM_WEBHOOK_SECRET "$webhook_secret" \
  TELEGRAM_CALLBACK_SIGNING_KEY "$callback_key" \
  BRAIN_GITHUB_TOKEN "$github_token" \
  TELEGRAM_USER_ID "$user_id" \
  TELEGRAM_CHAT_ID "$chat_id" |
  fly secrets import --stage --app "$APP"
```

`TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET` (Telegram's `secret_token`), `TELEGRAM_CALLBACK_SIGNING_KEY`, and `BRAIN_GITHUB_TOKEN` are the four credentials. The two IDs are private configuration, not credentials. Fly receives all six over standard input; don't put the values into chat, git, a dotenv file, or `fly secrets set NAME=value` arguments. Repo, owner, and volume path are set in `fly.toml`.

The pilot defaults to generic private alerts and a count-only digest at 09:00 Europe/Vienna. To override them, set the [notification environment variables](../../README.md#telegram-decision-inbox) in `fly.toml`'s `[env]`; no additional credentials are needed. Keep the same `/data` volume across deployments to preserve deduplication.

## 3. Deploy, register, and smoke test

From the same subshell and repo root (use a local Docker engine to build):

```bash
fly deploy --app "$APP" --config "$CONFIG" --ha=false --local-only
curl --fail --silent --show-error "https://$APP.fly.dev/healthz"
TELEGRAM_BOT_TOKEN="$bot_token" TELEGRAM_WEBHOOK_SECRET="$webhook_secret" \
  python3 scripts/telegram_bridge.py --set-webhook "https://$APP.fly.dev/telegram"
exit # discard the shell's credential variables
```

Check `fly status --app "$APP"` for one healthy Machine. Send `/inbox` in the paired private chat and use a disposable, non-sensitive decision issue for the first tap. Verify that GitHub contains one answer and the `ready` label, and that the Telegram card is replaced by a receipt. Do not edit or answer that issue in another client during the tap: GitHub's separate comment and issue writes do not provide cross-client atomicity. If a card's waiting text differs from its heading, use its GitHub link rather than assuming the visible card is current.

## Optional private Chief of Staff relay

The relay is off unless its credentials and explicit reply origin are set on
**this private Fly app**:

- `DEVIN_API_KEY`: Devin credential authorized to send messages to the private Chief of Staff session.
  Personal keys (`apk_user_` prefix) use Devin API v1; all other keys use the organization-scoped v3 endpoint.
- `TELEGRAM_AGENT_SESSION_ID`: explicit `devin-…` Chief of Staff session ID; there is no default. Do not use the group collaborator's ID or credentials.
- `TELEGRAM_COS_REPLY_TOKEN`: independent random 32–256 character bearer token; provision the same value to the Chief of Staff through its secret store. Never include the value in a prompt or reuse the group reply token.

Stage these via `fly secrets import --stage --app "$APP"` over stdin and redeploy.
Set `TELEGRAM_PUBLIC_URL` in `fly.toml` to the private app's HTTPS origin.
The pilot config sets it explicitly; the bridge has no fallback.
`TELEGRAM_DEVIN_ORG_ID` defaults to Timur's
organization. `TELEGRAM_RELAY_DAILY_LIMIT` defaults to 40 attempted relays per
Europe/Vienna calendar day, persisted on the volume. Commands and hold-reason
replies are not relayed and do not count against the cap.

The bridge forwards only non-command text from the paired private user and chat,
framed as untrusted data. Messages over 1,500 characters are rejected, not
forwarded. The Chief of Staff returns one private reply within
24 hours via `POST /cos/reply`, with JSON `{"relay_id":"…","text":"…"}` and
`Authorization: Bearer $TELEGRAM_COS_REPLY_TOKEN`. Reply text over 1,800
characters gets HTTP 422 with a request to shorten it. The destination is fixed by
the original message; callers cannot supply it. Accepted replies retry until
Telegram confirms delivery; a transport timeout after a successful send can
result in a duplicate. A retry after an unconfirmed Devin request can also
resubmit the same relay ID. Keep the group bot app and its isolated collaborator
unchanged.

## Pause, roll back, or rotate

- **Pause:** on the trusted local machine, set `TELEGRAM_BOT_TOKEN` via a hidden prompt as above and run `TELEGRAM_BOT_TOKEN="$bot_token" python3 scripts/telegram_bridge.py --delete-webhook`. This drops queued Telegram deliveries. Then run `fly scale count 0 --app "$APP"` and confirm the Machine is gone. Keep the volume for recovery unless you intend to discard its state; it can still incur charges.
- **Roll back:** deploy a previously recorded known-good image with `fly deploy --app "$APP" --config "$CONFIG" --ha=false --image PREVIOUS_IMAGE`. Keep the same volume and avoid starting a second instance. If an answer's outcome was unclear, inspect the GitHub issue before retrying or changing status manually.
- **Rotate:** stage replacements through `fly secrets import` and redeploy. Re-register the webhook if the bot token or webhook secret changes. Rotating the callback key invalidates old buttons; send `/inbox` again.
