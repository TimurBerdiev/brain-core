#!/bin/bash
# Run long work on a Sprite (Fly.io) without it falling asleep (skills/run-on-sprite).
#
# A Sprite pauses ~30 s after its last connection closes, and everything on it freezes, so a
# detached agent stalls until someone connects again. While a command runs here, a heartbeat keeps
# a Sprite task registered (/.sprite/api.sock, POST/PUT /v1/tasks), which holds the Sprite awake.
# The task expires 5 min after the last refresh, so a killed run can't keep the Sprite up for long.
#
#   sprite-run.sh start <name> [--timeout 3h] [--lock <key>]... [--record <owner/repo> [--title <text>]] -- <command...>
#                                          # detached; prints the run id
#   sprite-run.sh status [<run-id>]        # recent runs, or one run with its log tail
#   sprite-run.sh log <run-id> [lines]     # tail of the run's log (default 50)
#   sprite-run.sh stop <run-id>            # TERM the run's process group, end its keep-awake
#   sprite-run.sh awake [--name <n>] -- <command...>   # foreground: keep awake while it runs
#
# Runs live in ~/agent-runs/<run-id>/: cmd, cwd, pid, started, log, exit (exit code; 124 = time limit or stop).
# --lock <key> allows one run per key at a time; repeat it for several. Agent runs take `lane` (one agent
# per Sprite) plus their engine's key (`antigravity`, `claude-code`); see the orchestrator skill.
# --record <owner/repo> publishes the run to that repo's `runs` branch (scripts/run-record.py), where the
# Boss app lists it: `running` at start, the outcome at the end; --title names it there (a task run gets its
# task's title by itself). The command finds $RUN_RESULT in its environment: the JSON verdict it writes there
# (status, title, summary, report, target, checks, links, issues) goes into the record (format:
# skills/run-on-sprite, "Run records").
set -euo pipefail

ROOT=${SPRITE_RUNS:-$HOME/agent-runs}
SOCK=/.sprite/api.sock
EXPIRE=5m
BEAT=60

api() {  # method path [json]
  [ -S "$SOCK" ] || return 1
  curl -sS -o /dev/null -w '%{http_code}' --max-time 10 --unix-socket "$SOCK" \
    -H 'Content-Type: application/json' -X "$1" "http://sprite$2" ${3:+-d "$3"} 2>/dev/null
}

awake_on() {  # task name; register (or refresh if it exists)
  local code
  code=$(api POST /v1/tasks "{\"name\":\"$1\",\"expire\":\"$EXPIRE\"}") || code=none
  case $code in
    201) ;;
    409) api PUT "/v1/tasks/$1" "{\"expire\":\"$EXPIRE\"}" >/dev/null || true ;;
    none) echo "sprite-run: no $SOCK, not on a Sprite? running without keep-awake" >&2 ;;
    *) echo "sprite-run: keep-awake task $1 not registered (HTTP $code)" >&2 ;;
  esac
}

awake_off() { api DELETE "/v1/tasks/$1" >/dev/null || true; }

heartbeat() {  # task name, pid to outlive: refresh until that process is gone
  local name=$1 pid=$2 code
  while kill -0 "$pid" 2>/dev/null; do
    sleep "$BEAT"
    kill -0 "$pid" 2>/dev/null || break
    code=$(api PUT "/v1/tasks/$name" "{\"expire\":\"$EXPIRE\"}") || code=none
    [ "$code" = 404 ] && awake_on "$name"
  done
}

# Sprite task names allow only lowercase letters, digits and dashes; run ids and names follow them.
valid() { [[ $1 =~ ^[a-z0-9][a-z0-9-]{0,63}$ ]] || { echo "bad $2 (lowercase letters, digits, dashes): $1" >&2; exit 2; }; }

state() {  # run dir -> running | exit N | lost
  local d=$1
  if [ -s "$d/exit" ]; then echo "exit $(cat "$d/exit")"
  elif [ -s "$d/pid" ] && kill -0 "$(cat "$d/pid")" 2>/dev/null; then echo running
  else echo lost; fi
}

run_dir() { valid "$1" run-id; [ -d "$ROOT/$1" ] || { echo "no run $1" >&2; exit 2; }; echo "$ROOT/$1"; }

cmd=${1:-}; shift || true
case $cmd in
  start)
    name=${1:?usage: sprite-run.sh start <name> [--timeout D] [--lock key]... -- command...}; shift
    valid "$name" name
    limit=3h; lock=; record=; title=
    while [ $# -gt 0 ] && [ "$1" != -- ]; do
      case $1 in
        --timeout) limit=${2:?}; shift 2 ;;
        --lock) valid "${2:?}" lock; lock="${lock:+$lock }$2"; shift 2 ;;
        --record) record=${2:?}; [[ $record =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { echo "bad repo: $record" >&2; exit 2; }; shift 2 ;;
        --title) title=${2:?}; shift 2 ;;
        *) echo "unknown option $1" >&2; exit 2 ;;
      esac
    done
    [ "${1:-}" = -- ] && shift
    [ $# -gt 0 ] || { echo "no command after --" >&2; exit 2; }
    mkdir -p "$ROOT"; chmod 700 "$ROOT"
    id="$name-$(date -u +%Y%m%d-%H%M%S)-$(od -An -N2 -tx1 /dev/urandom | tr -d ' \n')"
    d="$ROOT/$id"; mkdir "$d"
    cp "$0" "$d/sprite-run.sh"    # the run keeps its own copy: a later git pull can't change it
    if [ -n "$record" ]; then
      cp "$(dirname "$0")/run-record.py" "$d/" || { echo "no run-record.py next to $0" >&2; exit 2; }
      echo "$record" > "$d/record"
      if [ -n "$title" ]; then printf '%s\n' "$title" > "$d/title"; fi
    fi
    printf '%s\0' "$@" > "$d/cmd"
    pwd > "$d/cwd"; echo "$limit" > "$d/timeout"; echo "$lock" > "$d/lock"
    setsid nohup bash "$d/sprite-run.sh" _child "$d" > "$d/supervisor.log" 2>&1 < /dev/null &
    for _ in $(seq 20); do [ -s "$d/pid" ] || [ -s "$d/exit" ] && break; sleep 0.25; done
    if [ "$(cat "$d/exit" 2>/dev/null)" = busy ]; then
      held=$(cat "$d/busy-lock" 2>/dev/null || echo "$lock")
      echo "busy: lock '$held' is held by run $(cat "$ROOT/.lock-$held.owner" 2>/dev/null || echo '?')" >&2
      rm -rf "$d"
      exit 75
    fi
    echo "$id"
    ;;

  _child)
    d=$1; id=$(basename "$d")
    mapfile -d '' -t argv < "$d/cmd"
    fds=()
    for lock in $(cat "$d/lock"); do
      exec {fd}> "$(dirname "$d")/.lock-$lock"
      flock -n "$fd" || { echo "$lock" > "$d/busy-lock"; echo busy > "$d/exit"; exit 0; }
      fds+=("$fd")
    done
    for lock in $(cat "$d/lock"); do echo "$id" > "$(dirname "$d")/.lock-$lock.owner"; done
    unlocked() {  # run a command without the lock fds: a leftover child must not hold a lock
      local f; for f in "${fds[@]}"; do eval "exec $f>&-"; done; "$@"
    }
    echo $$ > "$d/pid"; date -u +%Y-%m-%dT%H:%M:%SZ > "$d/started"
    task="run-$id"
    awake_on "$task"
    ( unlocked heartbeat "$task" $$ ) &
    hb=$!
    record() {  # start|finish: publish the run if it was started with --record; never fails the run
      [ -s "$d/record" ] || return 0
      ( unlocked timeout 120 python3 "$d/run-record.py" "$1" "$d" --repo "$(cat "$d/record")" ) || true
    }
    record start
    cd "$(cat "$d/cwd")"
    # timeout makes its own process group; on TERM it passes the signal on to the command.
    ( unlocked exec env RUN_RESULT="$d/result.json" timeout --signal=TERM --kill-after=60s "$(cat "$d/timeout")" "${argv[@]}" ) > "$d/log" 2>&1 &
    tpid=$!; echo "$tpid" > "$d/tpid"
    trap 'kill -TERM "$tpid" 2>/dev/null || true' TERM INT
    rc=0; wait "$tpid" || rc=$?
    while kill -0 "$tpid" 2>/dev/null; do rc=0; wait "$tpid" || rc=$?; done   # wait was cut short by a signal
    echo "$rc" > "$d/exit"; date -u +%Y-%m-%dT%H:%M:%SZ > "$d/ended"
    record finish
    kill "$hb" 2>/dev/null || true
    awake_off "$task"
    ;;

  awake)
    name=awake-$$
    # Any name works here: it is folded into a valid task name rather than refused.
    [ "${1:-}" = --name ] && { name=$(printf '%s' "${2:?}" | tr 'A-Z' 'a-z' | tr -c 'a-z0-9-' '-' | cut -c1-60); shift 2; }
    [[ $name =~ ^[a-z0-9] ]] || name="a$name"
    [ "${1:-}" = -- ] && shift
    [ $# -gt 0 ] || { echo "usage: sprite-run.sh awake [--name n] -- command..." >&2; exit 2; }
    awake_on "$name"
    heartbeat "$name" $$ &
    hb=$!
    "$@" & child=$!
    trap 'kill -TERM "$child" 2>/dev/null' TERM INT
    rc=0; wait "$child" || rc=$?
    if kill -0 "$child" 2>/dev/null; then wait "$child" || rc=$?; fi
    kill "$hb" 2>/dev/null || true; awake_off "$name"
    exit "$rc"
    ;;

  status)
    if [ -n "${1:-}" ]; then
      d=$(run_dir "$1")
      printf '%s  %s  started %s%s\n' "$1" "$(state "$d")" "$(cat "$d/started" 2>/dev/null || echo '?')" \
        "$([ -s "$d/ended" ] && echo ", ended $(cat "$d/ended")")"
      tr '\0' ' ' < "$d/cmd" | cut -c1-200; echo
      echo "--- log tail"; tail -n 30 "$d/log" 2>/dev/null || true
    else
      [ -d "$ROOT" ] || { echo "no runs"; exit 0; }
      ls -1t "$ROOT" | head -n 15 | while read -r id; do
        printf '%-48s %-10s %s\n' "$id" "$(state "$ROOT/$id")" "$(cat "$ROOT/$id/started" 2>/dev/null)"
      done
    fi
    ;;

  log)
    d=$(run_dir "${1:?run id}"); tail -n "${2:-50}" "$d/log"
    ;;

  stop)
    d=$(run_dir "${1:?run id}")
    if [ "$(state "$d")" = running ]; then
      touch "$d/stopped"
      kill -TERM "$(cat "$d/pid")" 2>/dev/null || true   # the supervisor passes it on to the command
      for _ in $(seq 20); do [ -s "$d/exit" ] && break; sleep 1; done
      if [ ! -s "$d/exit" ]; then   # still up after 20 s: kill the command's group and the supervisor
        kill -KILL -- "-$(cat "$d/tpid" 2>/dev/null)" 2>/dev/null || true
        kill -KILL -- "-$(cat "$d/pid")" 2>/dev/null || true
        echo 137 > "$d/exit"; date -u +%Y-%m-%dT%H:%M:%SZ > "$d/ended"
        [ -s "$d/record" ] && { timeout 120 python3 "$d/run-record.py" finish "$d" --repo "$(cat "$d/record")" || true; }
      fi
    fi
    awake_off "run-$1"
    echo "$1 $(state "$d")"
    ;;

  *)
    sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
