"""python3 -m munshi init [path]: start a brain from the starter brain.

Copies starter-brain/ to the path (default ~/brain), makes it a git repository,
puts a bare repository beside it to act as `origin`, commits, pushes main, and
leaves the clone on the agent's branch. Needs git. Never touches a folder that
already holds something.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path
from typing import Callable

from .config import REPO_ROOT, ConfigError, load_config
from .gitrun import GitError, run_git
from .guard import ALLOWED_BRANCH, REMOTE

STARTER = REPO_ROOT / "starter-brain"
DEFAULT_PATH = "~/brain"
# Named this way in the starter so that a real .gitignore does not hide
# inbox/ inside the agent's own repository.
GITIGNORE_IN_STARTER = "dot-gitignore"


class InitError(RuntimeError):
    """The brain could not be made. The message says why, in plain words."""


def origin_path(target: Path) -> Path:
    """Where the bare repository goes: beside the brain, named for it (brain -> brain.git)."""
    return target.with_name(target.name + ".git")


def agent_email(name: str) -> str:
    """An address for the agent's commits that cannot receive mail."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "agent"
    return f"{slug}@agent.invalid"


def init_brain(
    target,
    name: str = "Bob",
    starter: Path = STARTER,
    git: Callable[..., str] = run_git,
) -> Path:
    """Make the brain. Returns its path. Raises InitError before changing anything if it should not."""
    target = Path(target).expanduser().absolute()
    starter = Path(starter)
    if not (starter / GITIGNORE_IN_STARTER).is_file():
        raise InitError(
            f"the starter brain is not where I expected it ({starter}). "
            "Run this from a full copy of the munshi-agent folder."
        )
    if target.exists():
        if not target.is_dir():
            raise InitError(f"{target} is a file, not a folder. Pick another path.")
        if any(target.iterdir()):
            raise InitError(f"{target} already exists and is not empty. Pick another path, or empty that folder first.")
    origin = origin_path(target)
    if origin.exists():
        raise InitError(f"{origin} already exists. Pick another path, or move that folder away.")

    try:
        shutil.copytree(starter, target, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".DS_Store", "__pycache__"))
        (target / GITIGNORE_IN_STARTER).rename(target / ".gitignore")
        origin.mkdir(parents=True)
        git(origin, "init", "-q", "--bare")
        git(origin, "symbolic-ref", "HEAD", "refs/heads/main")
        git(target, "init", "-q")
        git(target, "symbolic-ref", "HEAD", "refs/heads/main")
        git(target, "config", "user.name", name)
        git(target, "config", "user.email", agent_email(name))
        git(target, "remote", "add", REMOTE, str(origin))
        git(target, "add", "-A")  # inbox/ is ignored, so the captures are copied but not committed
        git(target, "commit", "-q", "--no-gpg-sign", "-m", "Start from the starter brain")
        git(target, "push", "-q", "-u", REMOTE, "main")
        git(target, "checkout", "-q", "-b", ALLOWED_BRANCH)
        git(target, "push", "-q", "-u", REMOTE, ALLOWED_BRANCH)
    except (GitError, OSError) as exc:
        raise InitError(
            f"{exc}. The folders {target} and {origin} were left as they are; "
            "remove them and run init again."
        ) from exc
    return target


def main(argv: list) -> int:
    if len(argv) > 1 or (argv and argv[0].startswith("-")):
        print("usage: python3 -m munshi init [path]   (default path: ~/brain)")
        return 2
    try:
        name = load_config().name
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    path = argv[0] if argv else DEFAULT_PATH
    try:
        target = init_brain(path, name=name)
    except InitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Brain ready at {target}.")
    print(f"  Its remote, origin, is {origin_path(target)}. main is pushed there.")
    print(f"  The folder is on the branch '{ALLOWED_BRANCH}', which is the only branch the agent writes on.")
    print("Next:")
    if target != Path(DEFAULT_PATH).expanduser().absolute():
        print(f"  1. In config.ini, under [brain], set: path = {target}")
        print("  2. python3 -m munshi check-brain")
        print("  3. python3 -m munshi")
    else:
        print("  1. python3 -m munshi check-brain")
        print("  2. python3 -m munshi")
    return 0
