#!/bin/bash
# Orchestrator helpers on the agent machines (.claude/skills/orchestrator). Every call returns in seconds.
#
#   orchestrator.sh acquire <owner> [--ttl 20m]   # take the lease; exit 75 if another owner holds a fresh one
#   orchestrator.sh renew <owner> [--ttl 20m]     # refresh it; exit 75 if it was lost (expired and taken)
#   orchestrator.sh release <owner>               # let go (only your own)
#   orchestrator.sh log <owner> <message...>      # one line in ~/agent-runs/.orchestrator/log
#   orchestrator.sh state                         # home lane: lease, agents running, recent runs, quota, last run per job, log tail
#   orchestrator.sh lane                          # any lane: lane lock, agents, runs going and recent, Codex login
#
# The lease, the log and the quota snapshot live on the home lane (the first of `lanes:` in workers.yaml);
# `lane` is the short look the orchestrator takes at every other lane. From workers.yaml: the engines'
# `cli` (agents running), the `jobs:` kinds (last run of each), `sprites.timezone` (the owner's clock).
#
# Only one orchestrator works at a time. The lease is a file (~/agent-runs/.orchestrator/lease: owner,
# epoch of the last renewal) changed under flock, so two instances racing get one winner. A lease not
# renewed within its TTL is free: a dead orchestrator is replaced by the next hourly run.
set -euo pipefail

ROOT=${SPRITE_RUNS:-$HOME/agent-runs}
DIR=$ROOT/.orchestrator   # hidden, so sprite-run.sh status doesn't list it as a run
LEASE=$DIR/lease
LOG=$DIR/log
mkdir -p "$DIR"; chmod 700 "$ROOT" "$DIR"

seconds() {  # 20m | 90s | 1h -> seconds
  case $1 in *h) echo $(( ${1%h} * 3600 ));; *m) echo $(( ${1%m} * 60 ));; *s) echo "${1%s}";; *) echo "$1";; esac
}
now() { date -u +%s; }
stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }
log() { echo "$(stamp) $*" >> "$LOG"; }
HERE=$(dirname "$(readlink -f "$0")")
cfg() { python3 "$HERE/sprite-config.py" "$1" 2>/dev/null || true; }
agents() {  # the engines' CLIs that have a process running
  local c clis
  clis=$(cfg workers | cut -f1 | while read -r k; do cfg "workers.$k.cli"; done | tr '\n' ' ')
  for c in ${clis:-agy claude codex}; do { pgrep -x "$c" || pgrep -f "^$c( |\$)"; } >/dev/null && echo -n "$c "; done; true
}

lease_cmd() {  # acquire|renew owner ttl
  local mode=$1 me=$2 ttl owner=- at=0
  ttl=$(seconds "$3")
  exec 8> "$LEASE.lock"; flock -w 10 8
  [ -s "$LEASE" ] && read -r owner at < "$LEASE"
  local age=$(( $(now) - at ))
  if [ "$mode" = renew ] && [ "$owner" != "$me" ]; then
    echo "lost: the lease is ${owner}'s now"; log "$me lost the lease to $owner"; exit 75
  fi
  if [ "$owner" != "$me" ] && [ "$owner" != - ] && [ "$age" -lt "$ttl" ]; then
    echo "held by $owner (renewed ${age}s ago, ttl ${ttl}s)"; exit 75
  fi
  if [ "$owner" = - ]; then log "$me took the lease"
  elif [ "$owner" != "$me" ]; then log "$me took over the expired lease of $owner (${age}s old)"; fi
  echo "$me $(now)" > "$LEASE.tmp"; mv "$LEASE.tmp" "$LEASE"
  echo "$mode ok"
}

cmd=${1:-}; shift || true
case $cmd in
  acquire|renew)
    me=${1:?owner}; shift; ttl=20m
    [ "${1:-}" = --ttl ] && ttl=${2:?}
    lease_cmd "$cmd" "$me" "$ttl"
    ;;
  release)
    me=${1:?owner}
    exec 8> "$LEASE.lock"; flock -w 10 8
    owner=-; [ -s "$LEASE" ] && read -r owner _ < "$LEASE"
    if [ "$owner" = "$me" ]; then rm -f "$LEASE"; log "$me released the lease"; echo released; else echo "not yours ($owner)"; fi
    ;;
  log)
    me=${1:?owner}; shift; log "$me $*"
    ;;
  state)
    tz=$(cfg sprites.timezone); tz=${tz:-${TZ:-UTC}}
    echo "now: $(stamp)  ${tz##*/} $(TZ=$tz date '+%a %H:%M')"
    if [ -s "$LEASE" ]; then read -r owner at < "$LEASE"; echo "lease: $owner, renewed $(( $(now) - at ))s ago"; else echo "lease: free"; fi
    echo "lane lock: $( (exec 7> "$ROOT/.lock-lane"; flock -n 7 && echo free) || echo "held by $(cat "$ROOT/.lock-lane.owner" 2>/dev/null)")"
    echo "agents: $(agents)"
    echo "--- recent runs"
    "$HERE/sprite-run.sh" status | head -n 8 || true   # head closes the pipe early: SIGPIPE + pipefail
    # Runs started today (UTC) per job, beyond the 8 listed above ("has PM run today?")
    echo "--- today (UTC): $(ls -1 "$ROOT" | sed -n "s/^\(.*\)-$(date -u +%Y%m%d)-.*/\1/p" | sort | uniq -c | awk '{printf "%s %s×  ", $2, $1}')"
    for job in $(cfg jobs | cut -f1); do   # every job kind but develop (one run per task, listed above)
      [ "$job" = develop ] && continue
      last=$(ls -1t "$ROOT" | grep -m1 -E "^$job-[0-9]{8}-" || true)
      echo "--- last $job: ${last:-none}"
    done
    u=$HOME/.config/boss-usage/usage.json
    if [ -s "$u" ]; then
      echo "--- quota (used %, from $(python3 -c "import json;print(json.load(open('$u'))['generated_at'][:16])"))"
      python3 - "$u" <<'EOF'
import json, sys
for p in json.load(open(sys.argv[1]))["providers"]:
    w = ", ".join("%s %s%%" % (x["name"], x["used_percent"]) for x in p["windows"])
    print("%s: %s%s" % (p["key"], w or "unknown", ("  [" + p["error"] + "]") if p.get("error") else ""))
EOF
    fi
    echo "--- log"; tail -n 8 "$LOG" 2>/dev/null || true
    ;;
  lane)
    echo "lane lock: $( (exec 7> "$ROOT/.lock-lane"; flock -n 7 && echo free) || echo "held by $(cat "$ROOT/.lock-lane.owner" 2>/dev/null)")"
    echo "agents: $(agents)"
    codex=$(PATH=$HOME/.local/bin:$PATH command -v codex || true)
    [ -z "$codex" ] || echo "codex login: $(timeout 15 "$codex" login status >/dev/null 2>&1 && echo ok || echo missing)"
    echo "--- recent runs"
    "$HERE/sprite-run.sh" status | head -n 5 || true
    ;;
  *)
    sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'; exit 2
    ;;
esac
