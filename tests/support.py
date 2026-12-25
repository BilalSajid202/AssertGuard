"""Compare two in-memory trees without Git, for fast rule tests."""

from __future__ import annotations

import textwrap

from assertguard.model import Result
from assertguard.profile import Profile
from assertguard.scan import scan
from assertguard.snapshot import File, Side, Snapshot, _changes, _pair_renames, blob_id, in_scope


def _side(files: dict[str, str | bytes]) -> Side:
    out = {}
    for path, text in files.items():
        data = text if isinstance(text, bytes) else textwrap.dedent(text).encode()
        out[path] = File("100644", blob_id(data, 40), data)
    return Side(None, out)


def compare(base, candidate, *, roots=("tests",), block=("AG001", "AG003", "AG004"), fixtures=(), waivers=()) -> Result:
    """``base`` and ``candidate`` map paths to text. A plain string means tests/test_sample.py."""
    profile = Profile("review", "main", "WORKTREE", tuple(roots), frozenset(block), tuple(fixtures), None)
    old, new = (_side({"tests/test_sample.py": t} if isinstance(t, str) else t) for t in (base, candidate))
    changes = _pair_renames(old, new, _changes(old, new, lambda p: in_scope(profile, p), {}))
    snap = Snapshot(None, profile, "0" * 40, "1" * 40, "0" * 40, old, new, changes, [])
    result = Result("scan", "review")
    scan(snap, result, list(waivers))
    return result


def codes(base, candidate, **options) -> list[str]:
    return sorted(f.code for f in compare(base, candidate, **options).findings)
