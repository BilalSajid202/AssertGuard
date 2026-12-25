"""The two operations behind the command line."""

from __future__ import annotations

import os
from pathlib import Path

from .gitio import Git
from .model import Result, Stop
from .profile import config_root, load_profile
from .snapshot import capture


def run(operation: str, profile_name: str) -> Result:
    root = config_root()
    profile = load_profile(root, profile_name, operation)
    git = Git(Path(os.path.realpath(os.getcwd())))
    if Path(os.path.realpath(root)).is_relative_to(os.path.realpath(git.root)):
        raise Stop("CONFIG_ROOT_INVALID", "policy inside the reviewed repository is not trusted")
    snap = capture(git, profile)
    result = Result(operation, profile_name, list(snap.gaps))
    result.scope["changes"] = [
        {"path": c.path, "status": c.status, "state": c.state, **({"previous": c.previous} if c.previous else {})}
        for c in snap.changes]
    return result
