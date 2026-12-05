#!/usr/bin/env python3
"""Read the agent-machine settings from the workspace's workers.yaml.

  sprite-config.py <dotted.key>          # e.g. sprites.timezone, sprites.lane_clone.apt, jobs
  sprite-config.py --root DIR <key>

A scalar prints as is, a list one item per line, a mapping one `key<TAB>value` line per entry.
A missing key or file prints nothing and exits 1, so callers fall back to their defaults.
The workspace is $BRAIN_ROOT, else the Git checkout this script lives in (core/ is a subtree of it).
Needs PyYAML.
"""
import os
from pathlib import Path
import subprocess
import sys


def workspace_root():
    if os.environ.get("BRAIN_ROOT"):
        return Path(os.environ["BRAIN_ROOT"])
    here = Path(__file__).resolve().parent
    out = subprocess.run(["git", "-C", str(here), "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True)
    return Path(out.stdout.strip()) if out.returncode == 0 else here.parent


def load(root=None):
    path = Path(root or workspace_root()) / "workers.yaml"
    if not path.is_file():
        return {}
    import yaml
    return yaml.safe_load(path.read_text()) or {}


def get(key, root=None, default=None):
    node = load(root)
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def lines(value):
    if isinstance(value, dict):
        return [f"{k}\t{'' if v is None else v}" for k, v in value.items()]
    if isinstance(value, list):
        return [str(v) for v in value]
    return [str(value).lower() if isinstance(value, bool) else str(value)]


if __name__ == "__main__":
    args = sys.argv[1:]
    root = None
    if args[:1] == ["--root"] and len(args) > 1:
        root, args = args[1], args[2:]
    if len(args) != 1:
        raise SystemExit(__doc__)
    value = get(args[0], root)
    if value is None:
        sys.exit(1)
    print("\n".join(lines(value)))
