"""Trusted profile loading (SRS section 3, AGQ-03)."""

from __future__ import annotations

import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .catalog import RULES
from .model import Stop
from .strictjson import JsonProblem, loads

MAX_CONFIG_BYTES = 64 * 1024
WORKTREE = "WORKTREE"

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_REF = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/+-]{0,199}(?:[~^][0-9]{0,6}){0,8}")
_RESERVED = re.compile(r"(?i)(?:con|prn|aux|nul|com[0-9]|lpt[0-9])")
_LINK_TAGS = (0xA000000C, 0xA0000003)  # Windows symbolic link and junction


def valid_name(value: Any) -> bool:
    return isinstance(value, str) and bool(_NAME.fullmatch(value)) and not _RESERVED.fullmatch(value)


def is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) in _LINK_TAGS


def is_remote_path(path: str) -> bool:
    slashed = path.replace("/", "\\").lower()
    if slashed.startswith("\\\\?\\"):
        return slashed.startswith("\\\\?\\unc\\")
    return slashed.startswith("\\\\") or "://" in path


def _user_config() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", "")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    if not base or not os.path.isabs(base) or is_remote_path(base):
        raise Stop("CONFIG_ROOT_INVALID", "the user configuration directory is not an absolute local path")
    return Path(base) / "assertguard"


def site_file() -> Path:
    return Path(sys.prefix) / "etc" / "assertguard" / "site.json"


def config_root() -> Path:
    """The administrator's directory from installation, else the per-user one."""
    site = site_file()
    if not os.path.lexists(site):
        return _user_config()
    value = read_config(site.parent, site.name, "CONFIG_ROOT_INVALID", "CONFIG_ROOT_INVALID")
    if not isinstance(value, dict) or set(value) != {"config_root"}:
        raise Stop("CONFIG_ROOT_INVALID", "site.json requires exactly the key config_root")
    root = value["config_root"]
    if not isinstance(root, str) or not os.path.isabs(root) or is_remote_path(root) or ".." in Path(root).parts:
        raise Stop("CONFIG_ROOT_INVALID", "config_root must be an absolute local path")
    return Path(root)


def read_config(root: Path, relative: str, missing: str, invalid: str) -> Any:
    """Read one bounded JSON file, refusing links at every level below ``root``."""
    path = root
    try:
        for part in relative.split("/"):
            path = path / part
            if is_link(os.lstat(path)):
                raise Stop(invalid, "links are not allowed in the trusted directory")
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise Stop(invalid, "a regular file is required")
        with open(path, "rb") as stream:
            data = stream.read(MAX_CONFIG_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        raise Stop(missing, "the file does not exist") from None
    except OSError:
        raise Stop(invalid, "the file cannot be read") from None
    if len(data) > MAX_CONFIG_BYTES:
        raise Stop(invalid, "the file is larger than 64 KiB")
    try:
        return loads(data)
    except JsonProblem as problem:
        raise Stop(invalid, str(problem)) from None


def check_keys(value: Any, required: set[str], optional: set[str], code: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise Stop(code, "a JSON object is required")
    if set(value) - required - optional:
        raise Stop(code, "unknown key")
    for key in sorted(required - set(value)):
        raise Stop(code, f"missing key {key}")
    return value


def relative_path(value: Any, code: str, field: str, *, allow_root: bool = False) -> str:
    """Validate a repository-relative POSIX path and return it without a trailing slash."""
    problem = Stop(code, f"{field} must contain repository-relative paths")
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise problem
    if value == "." and allow_root:
        return "."
    path = value[:-1] if value.endswith("/") else value
    if path.startswith(("/", "~", "-", ":")) or "\\" in path or ":" in path or not path.isprintable():
        raise problem
    if any(part in ("", ".", "..") or part.lower() == ".git" for part in path.split("/")):
        raise problem
    if any(char in path for char in "*?[]\"<>|$`;&\n"):
        raise problem
    return path


def path_list(value: Any, code: str, field: str, *, allow_root: bool = False, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > 256 or not value and not allow_empty:
        raise Stop(code, f"{field} must be a list of paths")
    paths = [relative_path(item, code, field, allow_root=allow_root) for item in value]
    if len(set(paths)) != len(paths):
        raise Stop(code, f"{field} contains a duplicate")
    return tuple(paths)


@dataclass(frozen=True)
class Profile:
    name: str
    base: str
    head: str
    roots: tuple[str, ...]
    block: frozenset[str]
    fixtures: tuple[str, ...]
    runner: str | None


def _reference(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _REF.fullmatch(value) or ".." in value or "//" in value or value.endswith(("/", ".lock")):
        raise Stop("PROFILE_INVALID", f"{field} must be a local commit reference")
    return value


def load_profile(root: Path, name: str, operation: str) -> Profile:
    if not valid_name(name):
        raise Stop("PROFILE_INVALID", "the profile name is not valid")
    raw = check_keys(read_config(root, f"profiles/{name}.json", "PROFILE_MISSING", "PROFILE_INVALID"),
                     {"base", "head", "roots"}, {"block", "fixtures", "runner"}, "PROFILE_INVALID")
    base = _reference(raw["base"], "base")
    if base == WORKTREE:
        raise Stop("PROFILE_INVALID", "base must be a commit")
    if "block" in raw:
        block = raw["block"]
        if not isinstance(block, list) or any(not isinstance(item, str) or item not in RULES for item in block):
            raise Stop("PROFILE_INVALID", "block must list known rule IDs")
        if len(set(block)) != len(block):
            raise Stop("PROFILE_INVALID", "block contains a duplicate")
    else:
        block = [code for code, entry in RULES.items() if entry.disposition == "block"]
    runner = raw.get("runner")
    if "runner" in raw and not valid_name(runner):
        raise Stop("PROFILE_INVALID", "runner must be a runner name")
    if operation == "replay" and runner is None:
        raise Stop("PROFILE_INVALID", "replay requires the key runner")
    return Profile(
        name=name, base=base, head=_reference(raw["head"], "head"),
        roots=path_list(raw["roots"], "PROFILE_INVALID", "roots", allow_root=True),
        block=frozenset(block),
        fixtures=path_list(raw.get("fixtures", []), "PROFILE_INVALID", "fixtures", allow_empty=True),
        runner=runner,
    )
