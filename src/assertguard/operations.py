"""The two operations behind the command line."""

from __future__ import annotations

import os
from pathlib import Path

from .gitio import Git
from .model import Result, Stop
from .profile import config_root, load_profile
from .replay import check_scope, replay
from .runner import load_runner
from .scan import scan
from .snapshot import capture
from .waivers import load_waivers


def run(operation: str, profile_name: str) -> Result:
    root = config_root()
    profile = load_profile(root, profile_name, operation)
    waivers = load_waivers(root, profile_name)
    git = Git(Path(os.path.realpath(os.getcwd())))
    if Path(os.path.realpath(root)).is_relative_to(os.path.realpath(git.root)):
        raise Stop("CONFIG_ROOT_INVALID", "policy inside the reviewed repository is not trusted")
    runner = None
    if operation == "replay":
        runner = load_runner(root, profile.runner)
        check_scope(profile, runner)
    snap = capture(git, profile, everything=runner is not None)
    result = Result(operation, profile_name)
    scan(snap, result, waivers)
    if runner is not None:
        replay(snap, runner, result)
    return result
