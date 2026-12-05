#!/usr/bin/env python3
"""Run an agent in its own persistent clones on a shared agent machine (Linux, e.g. a Sprite).

  python3 scripts/sprite-agent.py --role autopilot --repo app -- codex exec ...

Every invocation gets its own clone of the workspace (from the origin of the checkout this script
lives in, or --remote) under <root>/<role>/<instance>/, plus the requested repos.yaml entries,
and a private AGENT_RUN_DIR and TMPDIR. No credentials or files are copied from another
checkout. A lock only protects reuse of an instance.
"""
import argparse
import datetime
import fcntl
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid


REMOTE = None  # default: the origin of the workspace this script lives in


def run(*args, cwd=None):
    return subprocess.run(args, cwd=cwd, check=True, text=True, capture_output=True).stdout.strip()


def configure_identity(path):
    # New clones may not inherit the original checkout's repo-local author config.
    # Preserve configured identities; use explicit agent attribution otherwise.
    for key, fallback in (("user.name", "Sprite agent"), ("user.email", "noreply@sprites.dev")):
        value = subprocess.run(["git", "config", "--get", key], cwd=path, text=True, capture_output=True)
        if value.returncode == 1 or not value.stdout.strip():
            run("git", "config", key, fallback, cwd=path)
        elif value.returncode:
            value.check_returncode()


def directory(path):
    """Never accept a workspace path that aliases a different role through a symlink."""
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise RuntimeError(f"workspace path must not contain symlinks: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def prepare_clone(remote, path, branch="main"):
    path = Path(path)
    directory(path.parent)
    if path.is_symlink():
        raise RuntimeError(f"workspace must not be a symlink: {path}")
    if not path.exists():
        run("git", "-c", "credential.helper=!gh auth git-credential", "clone",
            "--branch", branch, "--single-branch", remote, str(path))
    # A linked Git worktree shares refs/config; roles must have independent clones.
    if not (path / ".git").is_dir() or (path / ".git").is_symlink():
        raise RuntimeError(f"expected an independent Git clone: {path}")
    if run("git", "remote", "get-url", "origin", cwd=path) != remote:
        raise RuntimeError(f"unexpected origin in {path}; leaving it untouched")
    if run("git", "status", "--porcelain", cwd=path):
        raise RuntimeError(f"uncommitted work in {path}; preserved for recovery")
    if run("git", "symbolic-ref", "--short", "HEAD", cwd=path) != branch:
        raise RuntimeError(f"{path} is not on {branch}; preserved for recovery")
    run("git", "config", "credential.helper", "!gh auth git-credential", cwd=path)
    configure_identity(path)
    run("git", "fetch", "--prune", "origin", branch, cwd=path)
    # Explicit destination avoids relying on a changed upstream configuration.
    run("git", "merge", "--ff-only", f"origin/{branch}", cwd=path)
    return path


def repo_settings(workspace, names):
    if not names:
        return []
    # PyYAML: already needed by sync-repos.sh on the agent machine.
    import yaml
    registry = yaml.safe_load((workspace / "repos.yaml").read_text())["repos"]
    settings = []
    used = set()
    for name in names:
        if name not in registry:
            raise RuntimeError(f"unknown repository: {name}")
        repo = registry[name]
        relative = Path(repo["path"])
        if relative.is_absolute() or ".." in relative.parts or relative.parts[:1] != ("repos",) or len(relative.parts) != 2:
            raise RuntimeError(f"repository path must be repos/<name>: {relative}")
        if relative in used:
            raise RuntimeError(f"duplicate repository path: {relative}")
        used.add(relative)
        settings.append((repo["remote"], workspace / relative, repo.get("branch", "main")))
    return settings


def valid_name(value, kind):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,79}", value):
        raise RuntimeError(f"{kind} must be a short name containing letters, digits and hyphens")


def lock_instance(root, role, instance):
    valid_name(role, "role")
    valid_name(instance, "instance")
    locks = directory(root / ".locks")
    # Length-prefix the role to avoid ambiguous role/instance combinations.
    fd = os.open(locks / f"{len(role)}-{role}-{instance}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise RuntimeError(f"instance {role}/{instance} is still using its workspace; choose another instance")
    os.set_inheritable(fd, True)
    return fd


# Variable -> private file under ~/.config. Add more in workers.yaml, `sprites.env_files`
# (e.g. API keys that MCP servers in ~/.claude.json read from the environment).
PROVIDER_FILES = {
    "CLAUDE_CODE_OAUTH_TOKEN": "claude-code/oauth-token",
}


def provider_files(root=None):
    files = dict(PROVIDER_FILES)
    path = Path(root) / "workers.yaml"
    extra = {}
    if path.is_file():
        import yaml
        extra = ((yaml.safe_load(path.read_text()) or {}).get("sprites") or {}).get("env_files") or {}
    if not isinstance(extra, dict):
        raise RuntimeError("workers.yaml sprites.env_files must map VARIABLE: path under ~/.config")
    files.update({str(k): str(v) for k, v in extra.items()})
    return files


def provider_env(env, home=None, files=None):
    """Fill in provider tokens that ~/.profile exports only to login shells.

    A remote exec (e.g. the Sprites API) is not a login shell, so a run launched from it would start
    `claude` signed out ("Not logged in") and its MCP servers without their keys.
    Load each missing token from its private file."""
    base = Path(home or Path.home()) / ".config"
    for name, rel in (PROVIDER_FILES if files is None else files).items():
        path = base / rel
        if not env.get(name) and path.is_file():
            value = path.read_text().strip()
            if value:
                env[name] = value
    return env


def workspace_remote():
    # Self-contained on purpose: a launcher may run as a lone copy outside any checkout (then pass --remote).
    out = subprocess.run(["git", "remote", "get-url", "origin"], cwd=Path(__file__).resolve().parent,
                         text=True, capture_output=True)
    if out.returncode or not out.stdout.strip():
        raise RuntimeError("not inside a workspace checkout with an origin remote; pass --remote")
    return out.stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", required=True)
    parser.add_argument("--instance", help="reuse a named instance; default: unique per invocation")
    parser.add_argument("--root", type=Path, default=Path.home() / "agent-workspaces")
    parser.add_argument("--repo", action="append", default=[])
    parser.add_argument("--remote", help="workspace to clone; default: this workspace's origin")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("provide a command after --")
    os.umask(0o077)
    root = directory(args.root)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    instance = args.instance or f"{stamp}-{uuid.uuid4().hex[:12]}"
    lock_fd = lock_instance(root, args.role, instance)
    try:
        instance_root = directory(root / args.role / instance)
        remote = args.remote or REMOTE or workspace_remote()
        name = re.sub(r"\.git$", "", remote.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]) or "workspace"
        workspace = prepare_clone(remote, instance_root / name)
        for remote, path, branch in repo_settings(workspace, args.repo):
            prepare_clone(remote, path, branch)
        runs = directory(instance_root / "runs")
        run_dir = Path(tempfile.mkdtemp(prefix=stamp + "-", dir=runs))
        tmp = directory(run_dir / "tmp")
        env = dict(os.environ, AGENT_ROLE=args.role, AGENT_INSTANCE=instance, BRAIN_WORKSPACE=str(workspace),
                   AGENT_RUN_DIR=str(run_dir), TMPDIR=str(tmp))
        provider_env(env, files=provider_files(workspace))
        # `claude -p` stops background subagents 10 min after the main turn ends; a run that
        # waits on its subagents then quits half done. The run's own --timeout bounds it.
        env.setdefault("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS", "0")
        print(f"Agent {args.role}/{instance}: workspace={workspace}, artifacts={run_dir}", flush=True)
        os.chdir(workspace)
        # Inherit the lock into the actual command, including if this launcher is
        # terminated. The kernel releases it when the worker exits, not by a timer.
        os.execvpe(command[0], command, env)
    finally:
        os.close(lock_fd)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError, OSError, ImportError) as error:
        print(f"Agent workspace setup failed: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr.strip(), file=sys.stderr)
        sys.exit(1)
