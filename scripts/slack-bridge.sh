#!/bin/bash
# Slack interface CLI for Brain Core: create prioritized tasks from Slack messages,
# render thread progress and native Block Kit decision cards, write answers back to
# GitHub Issues so agents resume, and generate the #brain work tracker canvas.
#
#   scripts/slack-bridge.sh parse-message --text "P1: Fix login"
#   scripts/slack-bridge.sh create --text "P1: Fix login" --channel C... --thread-ts 123.456 [--card-ts 123.456] [--permalink URL]
#   scripts/slack-bridge.sh create --text "Fix login today" --channel C... --thread-ts 123.456
#   scripts/slack-bridge.sh set-priority [<ref>] --priority 1|2|3 [--channel C... --thread-ts 123.456] [--mode display|interactive]
#   scripts/slack-bridge.sh link-card <ref> --channel C... --card-ts 123.456
#   scripts/slack-bridge.sh render-task-card <ref> [--agent devin] [--note "..."] [--mode display|interactive]
#   scripts/slack-bridge.sh render-update <ref> --event claimed|log|status|blocked|decision_answered|priority_changed|completed|dropped [--agent devin] [--note "..."]
#   scripts/slack-bridge.sh render-progress <ref> --event claimed --agent devin --note "..."
#   scripts/slack-bridge.sh render-card <ref> [--mode display|interactive]
#   scripts/slack-bridge.sh reply [<ref>] --text "Yes — ship it" [--channel C... --thread-ts 123.456] [--reply-ts 123.789]
#   scripts/slack-bridge.sh resolve-thread --channel C... --thread-ts 123.456
#   scripts/slack-bridge.sh render-tracker [--owner Timur]
#   scripts/slack-bridge.sh render-decisions-todo [--owner Timur] [--format markdown|json]
#   scripts/slack-bridge.sh sync-reminders [--due-in 86400] [--dry-run]   # one-way push to Slack To-dos (deduplicated via GitHub marker; manual check-off in Slack)
exec python3 "$( dirname "${BASH_SOURCE[0]}" )/slack_bridge.py" "$@"
