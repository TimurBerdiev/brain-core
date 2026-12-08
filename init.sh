#!/bin/bash
# Set up a workspace around core/ (run from anywhere inside it).
#
#   core/init.sh [--owner NAME] [--github ACCOUNT] [--name WORKSPACE]
#       first run: create the missing starter files from core/templates, then link
#   core/init.sh --link
#       only (re)create the links into core/ (scripts, skills, AGENTS.md); core.sh pull runs this
#   core/init.sh --add <block>...   (no block: list them)
#       add building blocks from core/blocks (blocks/README.md): link the block's skill, copy its
#       -local part to .claude/skills/<name>-local/ to fill in, add its rule to CLAUDE.md's Rules
#
# Never overwrites an existing file; a path that exists and isn't a link into core/ is reported and left alone.
set -euo pipefail

CORE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$CORE")"
[ "$(basename "$CORE")" = core ] || { echo "init.sh must live at <workspace>/core/" >&2; exit 1; }
cd "$ROOT"

LINK_ONLY=0 OWNER="" GITHUB="" NAME="" ADD=0
while [ $# -gt 0 ]; do
  case "$1" in
    --link) LINK_ONLY=1 ;;
    --add) ADD=1; shift; break ;;
    --owner) OWNER="$2"; shift ;;
    --github) GITHUB="$2"; shift ;;
    --name) NAME="$2"; shift ;;
    *) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
  esac
  shift
done
[ "$ADD" = 0 ] && [ $# -gt 0 ] && { sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 1; }

link() {  # link <path> <target relative to the path's folder>
  local path="$1" target="$2"
  if [ -L "$path" ]; then
    [ "$(readlink "$path")" = "$target" ] && return 0
    echo "⚠ $path links to $(readlink "$path"), not $target: left alone" >&2; return 0
  fi
  if [ -e "$path" ]; then echo "⚠ $path exists and isn't a link into core/: left alone" >&2; return 0; fi
  mkdir -p "$(dirname "$path")"
  ln -s "$target" "$path"
  echo "↪ $path -> $target"
}

if [ "$ADD" = 1 ]; then
  if [ $# = 0 ]; then
    echo "Blocks (core/blocks/README.md):"
    for d in "$CORE"/blocks/*/; do
      b="$(basename "$d")" parts=""
      [ -f "$d/SKILL.md" ] && parts="$parts skill"
      [ -f "$d/local.md" ] && parts="$parts local"
      [ -f "$d/rules.md" ] && parts="$parts rule"
      printf '  %-18s%s\n' "$b" "$parts"
    done
    exit 0
  fi
  OWNER="$(sed -n 's/^owner: *//p' workspace.yaml 2>/dev/null | sed 's/ *#.*//' | head -1)"
  OWNER="${OWNER:-the owner}" TODAY="$(date +%Y-%m-%d)"
  for b in "$@"; do
    d="$CORE/blocks/$b"
    [ -d "$d" ] || { echo "no block '$b' in core/blocks (core/init.sh --add lists them)" >&2; exit 1; }
    [ -f "$d/SKILL.md" ] && link ".claude/skills/$b" "../../core/blocks/$b"
    if [ -f "$d/local.md" ]; then
      name="$(sed -n 's/^name: *//p' "$d/local.md" | head -1)"
      dest=".claude/skills/$name/SKILL.md"
      if [ -e "$dest" ]; then echo "· $dest exists: kept"
      else mkdir -p "$(dirname "$dest")"; sed "s/{{OWNER}}/$OWNER/g" "$d/local.md" > "$dest"
        echo "+ $dest: fill in its <placeholders>"; fi
    fi
    if [ -f "$d/rules.md" ]; then
      [ -f CLAUDE.md ] || { echo "no CLAUDE.md here: run core/init.sh first" >&2; exit 1; }
      if grep -q "<!-- block: $b -->" CLAUDE.md; then echo "· CLAUDE.md has the $b rule: kept"
      else
        frag="$(mktemp)"
        { echo "<!-- block: $b -->"; sed -e "s/{{OWNER}}/$OWNER/g" -e "s/{{DATE}}/$TODAY/g" "$d/rules.md"; } > "$frag"
        # Insert at the end of the "## Rules" section (before the next "## "), or append one.
        awk -v frag="$frag" '
          function put() { while ((getline l < frag) > 0) print l; print ""; done = 1 }
          /^## / && inrules && !done { put() }
          /^## Rules[[:space:]]*$/ { inrules = 1 }
          { print }
          END { if (!done) { if (!inrules) print "\n## Rules\n"; put() } }' CLAUDE.md > CLAUDE.md.tmp
        mv CLAUDE.md.tmp CLAUDE.md; rm -f "$frag"
        echo "+ CLAUDE.md: the $b rule under Rules (fill in its <placeholders>)"
      fi
    fi
  done
  exit 0
fi

# Scripts a workspace runs as scripts/<name> (task.py too: workspace scripts may import it).
for f in task.sh task.py slack-bridge.sh slack_bridge.py sync-repos.sh sync-gdrive.sh core.sh run-record.py collect-usage.py \
    sprite-run.sh sprite-agent.py sprite-config.py orchestrator.sh lane-clone.sh; do
  link "scripts/$f" "../core/scripts/$f"
done
for d in "$CORE"/skills/*/; do
  s="$(basename "$d")"
  link ".claude/skills/$s" "../../core/skills/$s"
done

if [ "$LINK_ONLY" = 0 ]; then
  OWNER="${OWNER:-$(git config user.name || echo Owner)}"
  GITHUB="${GITHUB:-$(gh api user --jq .login 2>/dev/null || echo your-github-account)}"
  NAME="${NAME:-$(basename "$ROOT")}"
  fill() {  # fill <template> <dest>
    [ -e "$2" ] && { echo "· $2 exists: kept"; return 0; }
    mkdir -p "$(dirname "$2")"
    sed -e "s/{{OWNER}}/$OWNER/g" -e "s/{{GITHUB}}/$GITHUB/g" -e "s/{{NAME}}/$NAME/g" "$CORE/templates/$1" > "$2"
    echo "+ $2"
  }
  fill CLAUDE.md CLAUDE.md
  fill workspace.yaml workspace.yaml
  fill repos.yaml repos.yaml
  fill gitignore .gitignore
  fill people.md people/README.md
  fill career.md career/README.md
  fill inbox.md notes/inbox.md
  fill workstreams.md workstreams/README.md
fi
[ -e CLAUDE.md ] && link AGENTS.md CLAUDE.md
exit 0
