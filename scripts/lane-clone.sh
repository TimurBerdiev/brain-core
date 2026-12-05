#!/bin/bash
# Copy the home lane's setup onto a new lane Sprite (orchestrator skill, "Lanes").
#
# Sprites have no clone, and a checkpoint restores only into its own Sprite. What you install lives in
# /home/sprite (CLIs in ~/.local, logins, keys, browsers) plus some apt packages, so a new lane gets an
# encrypted tarball of ~ through a private bucket (give it a lifecycle rule that deletes objects after a day).
#
#   lane-clone.sh pack [<gs://bucket/object>]   # home lane: tar ~ | gzip | openssl enc -> GCS; prints a 3h signed URL
#   lane-clone.sh unpack                        # new lane: download, decrypt, extract into ~, apt packages
#   lane-clone.sh apt                           # new lane: just the apt packages (after a bootstrap extract)
#   lane-clone.sh check                         # any lane: smoke check of tools and logins (one line each)
#
# The key is a file, never an argument: $LANE_CLONE_KEY (default ~/.lane-clone/key, 0600). unpack also reads
# the signed URL from ~/.lane-clone/url. Run pack and unpack through sprite-run.sh start (they take minutes).
# Not copied: run state and agent workspaces, session histories, caches, and ~/.codex/auth.json (its ChatGPT
# refresh token rotates, so a copy would break the home lane's login; each lane logs in to Codex on its own).
#
# workers.yaml, `sprites.lane_clone` (all optional):
#   bucket: gs://my-lane-clone        # pack's default destination is <bucket>/home.tar.gz.enc; check lists it
#   apt: [ffmpeg, xvfb]               # apt packages a lane needs
#   exclude: [./big-scratch-dir]      # more paths under ~ to leave out
#   checks: {ffmpeg: ffmpeg -version} # more `check` lines: name -> shell command that must succeed
set -euo pipefail

KEY=${LANE_CLONE_KEY:-$HOME/.lane-clone/key}
URLF=$HOME/.lane-clone/url
HERE=$(dirname "$(readlink -f "$0")")
cfg_root() { python3 "$HERE/sprite-config.py" "$1" 2>/dev/null || true; }
cfg() { cfg_root "sprites.lane_clone.$1"; }
WORKSPACE=$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null || pwd)
BUCKET=$(cfg bucket); BUCKET=${BUCKET%/}
APT=$(cfg apt | tr '\n' ' ')
EXCLUDE=(
  ./agent-workspaces ./agent-runs ./agent-logs ./.lane-clone ./.sprite-shared
  ./.codex/auth.json ./.codex/sessions ./.codex/archived_sessions ./.codex/log
  ./.claude/projects ./.claude/todos ./.claude/shell-snapshots ./.gemini/tmp ./.gemini/history
  ./.npm ./.gradle/caches ./.cache/pip ./.cache/uv ./.cache/mesa_shader_cache ./.cache/boss-usage
  ./.config/boss-usage ./.config/gcloud/logs
)
while IFS= read -r e; do [ -n "$e" ] && EXCLUDE+=("$e"); done < <(cfg exclude)

apt_install() {
  [ -n "${APT// }" ] || { echo "no apt packages configured"; return 0; }
  sudo -n apt-get update -qq && sudo -n DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends $APT >/dev/null
  echo "apt packages installed"
}

need_key() { [ -s "$KEY" ] || { echo "no key file $KEY" >&2; exit 2; }; }

case ${1:-} in
  pack)
    dest=${2:-${BUCKET:+$BUCKET/home.tar.gz.enc}}
    [ -n "$dest" ] || { echo "usage: lane-clone.sh pack gs://bucket/object (or set sprites.lane_clone.bucket)" >&2; exit 2; }
    need_key
    args=(); for e in "${EXCLUDE[@]}"; do args+=(--exclude="$e"); done
    # tar exits 1 when a file changes while it is read (logs of a running agent): that is fine here.
    { tar -C "$HOME" "${args[@]}" -cf - . || [ $? -eq 1 ]; } | gzip -1 \
      | openssl enc -aes-256-cbc -pbkdf2 -salt -pass "file:$KEY" \
      | gcloud storage cp - "$dest"
    gcloud storage ls -l "$dest" | head -1
    gcloud storage sign-url "$dest" --duration=3h --format='value(signed_url)'
    ;;
  unpack)
    need_key; [ -s "$URLF" ] || { echo "no $URLF" >&2; exit 2; }
    # On a Sprite's overlay root, tar reports "Directory renamed before its status could be extracted" for
    # directories that already exist in the base image and exits 2; the files are all there, so only
    # other errors count.
    curl -fsS --retry 3 "$(cat "$URLF")" | openssl enc -d -aes-256-cbc -pbkdf2 -pass "file:$KEY" \
      | gunzip | { tar -C "$HOME" -xf - 2> "$HOME/.lane-clone/tar.err" || true; }
    if grep -v -e 'Directory renamed before its status' -e 'Exiting with failure status' "$HOME/.lane-clone/tar.err"; then
      echo "extract failed" >&2; exit 1
    fi
    rm -f "$URLF"; echo unpacked
    apt_install
    ;;
  apt) apt_install ;;
  check)
    export PATH=$HOME/.local/bin:$PATH
    ok() { if out=$(timeout 30 bash -lc "$2" 2>&1 < /dev/null); then echo "ok    $1"; else echo "FAIL  $1: $(echo "$out" | tail -1 | cut -c1-120)"; fi; }
    clis=" $(cfg_root workers | cut -f1 | while read -r k; do cfg_root "workers.$k.cli"; done | tr '\n' ' ') "
    uses() { [ -z "${clis// }" ] || [[ $clis == *" $1 "* ]]; }   # engines in workers.yaml (all without it)
    uses claude && { ok claude 'claude --version'; ok claude-token 'test -s ~/.config/claude-code/oauth-token'; }
    uses codex && { ok codex 'codex --version'; ok codex-login 'codex login status'; }
    uses agy && ok agy 'agy --version || agy --help >/dev/null'
    ok gh 'gh api user --jq .login'
    [ -z "$BUCKET" ] || ok bucket "gcloud storage ls $BUCKET >/dev/null"
    while IFS=$'\t' read -r name cmd; do [ -n "$name" ] && ok "$name" "$cmd"; done < <(cfg checks)
    ok workspace "cd '$WORKSPACE' && git pull --ff-only -q && git log --oneline -1"
    ;;
  *) sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
