"""Freeze both sides of the comparison (AG-01)."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass, field

from .gitio import Git, decode, encode_native
from .model import Finding, Stop
from .profile import WORKTREE, Profile, is_link

MAX_FILE = 4 * 1024 * 1024
MAX_OTHER = 64 * 1024 * 1024  # application files, read only for replay
MAX_TOTAL = 256 * 1024 * 1024
SETTINGS = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg",
            ".coveragerc", ".coveragerc.toml")
_DOCUMENTS = (".md", ".rst")


@dataclass
class File:
    mode: str
    oid: str
    data: bytes | None = None


@dataclass(frozen=True)
class Change:
    path: str
    status: str  # added, modified, deleted, renamed
    previous: str | None = None
    state: str = "committed"  # committed, staged, unstaged, untracked


@dataclass
class Side:
    """One snapshot. ``unavailable`` holds in-scope paths that must not be read."""

    git: Git
    files: dict[str, File]
    unavailable: set[str] = field(default_factory=set)
    limit: Callable[[str], int] = lambda path: MAX_FILE

    def load(self, paths: list[str]) -> list[str]:
        """Read blobs in one batch. Return the paths that are missing or too large."""
        wanted = [p for p in paths if p in self.files and self.files[p].data is None and p not in self.unavailable]
        oids = sorted({self.files[p].oid for p in wanted})
        sizes = self.git.sizes(oids)
        if any(size is None for size in sizes.values()):
            raise Stop("OBJECT_MISSING")
        limits: dict[str, int] = {}
        for path in wanted:
            limits[self.files[path].oid] = max(self.limit(path), limits.get(self.files[path].oid, 0))
        good = [oid for oid in oids if sizes[oid] <= limits[oid]]
        if sum(sizes[oid] for oid in good) > MAX_TOTAL:
            raise Stop("FILE_LIMIT")
        blobs = self.git.blobs(good)
        rejected = []
        for path in wanted:
            entry = self.files[path]
            if entry.oid in blobs:
                entry.data = blobs[entry.oid]
            else:
                rejected.append(path)
                self.unavailable.add(path)
        return rejected

    def read(self, path: str) -> bytes | None:
        entry = self.files.get(path)
        if entry is None or path in self.unavailable:
            return None
        if entry.data is None:
            self.load([path])
        return entry.data


@dataclass
class Snapshot:
    git: Git
    profile: Profile
    base_commit: str
    head_commit: str
    merge_base: str
    base: Side
    candidate: Side
    changes: list[Change]
    gaps: list[Finding]

    def in_scope(self, path: str) -> bool:
        return in_scope(self.profile, path)


def under(path: str, directory: str) -> bool:
    return directory == "." or path == directory or path.startswith(directory + "/")


def ancestors(profile: Profile) -> list[str]:
    """Directories whose settings apply to a root: the roots and every parent."""
    found = {""}
    for root in (*profile.roots, *profile.fixtures):
        parts = [] if root == "." else root.split("/")
        found.update("/".join(parts[:n]) for n in range(len(parts) + 1))
    return sorted(found)


def is_settings(profile: Profile, path: str) -> bool:
    directory, _, name = path.rpartition("/")
    return (name in SETTINGS or name == "conftest.py") and directory in ancestors(profile)


def in_scope(profile: Profile, path: str) -> bool:
    return any(under(path, root) for root in (*profile.roots, *profile.fixtures)) or is_settings(profile, path)


def blob_id(data: bytes, length: int) -> str:
    digest = hashlib.sha256() if length == 64 else hashlib.sha1(usedforsecurity=False)
    digest.update(b"blob %d\0" % len(data))
    digest.update(data)
    return digest.hexdigest()


def _same_content(entry: File, oid: str) -> bool:
    """Compare work tree bytes with a blob. Checkout line endings are undone when that is the only difference."""
    if blob_id(entry.data, len(oid)) == oid:
        return True
    plain = entry.data.replace(b"\r\n", b"\n")
    if len(plain) != len(entry.data) and blob_id(plain, len(oid)) == oid:
        entry.data = plain
        return True
    return False


def _signature(info: os.stat_result) -> tuple:
    return info.st_mode, info.st_size, info.st_mtime_ns, info.st_ino


class _Worktree:
    """One attempt at reading the work tree."""

    def __init__(self, git: Git, wanted, limit) -> None:
        self.limit = limit
        self.git = git
        self.listing = (git.index(), git.untracked())
        self.gaps: list[Finding] = []
        self.files: dict[str, File] = {}
        self.unavailable: set[str] = set()
        self.staged: dict[str, tuple[str, str]] = {}
        self.untracked: set[str] = set()
        self.missing: set[str] = set()
        self.signatures: dict[str, tuple | None] = {}
        self._links: dict[str, bool] = {}
        self._total = 0
        for record in self.listing[0].split(b"\0"):
            if not record:
                continue
            meta, _, raw = record.partition(b"\t")
            tag, mode, oid, stage = meta.split(b" ")
            path = decode(raw)
            relevant = wanted(path)
            if stage != b"0":
                if relevant and path not in self.unavailable:
                    self._gap("STAGED_DIVERGENCE", path)
                self.staged.setdefault(path, (mode.decode(), oid.decode()))
                continue
            self.staged[path] = (mode.decode(), oid.decode())
            if mode == b"160000":
                self.files[path] = File("160000", oid.decode())
                if relevant:
                    self._gap("LINK_UNSUPPORTED", path)
                continue
            if not relevant:
                self.files[path] = File(mode.decode(), oid.decode())
                continue
            self._read(path, mode.decode(), sparse=tag == b"S")
        for raw in self.listing[1].split(b"\0"):
            path = decode(raw)
            if not path:
                continue
            if path.endswith("/"):  # an embedded repository
                if wanted(path.rstrip("/")):
                    self._gap("LINK_UNSUPPORTED", path.rstrip("/"))
                continue
            if wanted(path):
                self.untracked.add(path)
                self._read(path, "100644", sparse=False)

    def _gap(self, code: str, path: str) -> None:
        self.unavailable.add(path)
        self.gaps.append(Finding(code, file=path))

    def _native(self, path: str) -> str:
        return os.path.join(str(self.git.root), encode_native(path))

    def _behind_link(self, path: str) -> bool:
        parts = path.split("/")[:-1]
        for count in range(1, len(parts) + 1):
            directory = "/".join(parts[:count])
            if directory not in self._links:
                try:
                    self._links[directory] = is_link(os.lstat(self._native(directory)))
                except OSError:
                    self._links[directory] = False
            if self._links[directory]:
                return True
        return False

    def _read(self, path: str, mode: str, sparse: bool) -> None:
        native = self._native(path)
        try:
            if self._behind_link(path):
                self._gap("LINK_UNSUPPORTED", path)
                return
            info = os.lstat(native)
        except (FileNotFoundError, NotADirectoryError):
            self.signatures[path] = None
            if sparse:
                self._gap("PATH_UNREADABLE", path)
            else:
                self.missing.add(path)
            return
        except OSError:
            self._gap("PATH_UNREADABLE", path)
            return
        self.signatures[path] = _signature(info)
        if is_link(info) or mode == "120000" or not stat.S_ISREG(info.st_mode):
            self._gap("LINK_UNSUPPORTED", path)
            return
        self._total += info.st_size
        if info.st_size > self.limit(path) or self._total > MAX_TOTAL:
            self._gap("FILE_LIMIT", path)
            return
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            with open(os.open(native, flags), "rb") as stream:
                data = stream.read(info.st_size + 1)
        except OSError:
            self._gap("PATH_UNREADABLE", path)
            return
        self.files[path] = File(mode, "", data)

    def stable(self) -> bool:
        if (self.git.index(), self.git.untracked()) != self.listing:
            return False
        for path, before in self.signatures.items():
            try:
                now = _signature(os.lstat(self._native(path)))
            except OSError:
                now = None
            if now != before:
                return False
        return True


def capture(git: Git, profile: Profile, *, everything: bool = False) -> Snapshot:
    """Read both snapshots. ``everything`` also reads application files for replay."""
    if git.is_shallow():
        raise Stop("SHALLOW_HISTORY")
    base_commit = git.resolve(profile.base)
    live = profile.head == WORKTREE
    head_commit = git.resolve("HEAD" if live else profile.head)
    bases = git.merge_bases(base_commit, head_commit)
    if not bases:
        raise Stop("MERGE_BASE_UNAVAILABLE")
    if len(bases) > 1:
        raise Stop("MERGE_BASE_AMBIGUOUS")
    base_tree = git.tree(bases[0])
    head_tree = base_tree if head_commit == bases[0] else git.tree(head_commit)
    gaps: list[Finding] = []

    def wanted(path: str) -> bool:
        return everything or in_scope(profile, path)

    def limit(path: str) -> int:
        return MAX_FILE if in_scope(profile, path) else MAX_OTHER

    base = Side(git, {path: File(mode, oid) for path, (mode, oid) in base_tree.items()}, limit=limit)
    states: dict[str, str] = {}
    if live:
        for attempt in range(3):
            tree = _Worktree(git, wanted, limit)
            if tree.stable() and git.resolve("HEAD") == head_commit:
                break
        else:
            raise Stop("SNAPSHOT_CHANGED")
        gaps += tree.gaps
        candidate = Side(git, tree.files, tree.unavailable, limit)
        states = _reconcile(tree, base_tree, head_tree, gaps, wanted)
    else:
        candidate = Side(git, {path: File(mode, oid) for path, (mode, oid) in head_tree.items()}, limit=limit)
        _links(candidate, wanted, gaps)
    _links(base, wanted, gaps)

    changes = _changes(base, candidate, lambda path: in_scope(profile, path), states)
    needed = {c.path for c in changes} | {c.previous for c in changes if c.previous}
    needed |= {p for p in (*base.files, *candidate.files) if is_settings(profile, p)}
    if everything:
        needed |= set(base.files) | set(candidate.files)
    for side in (base, candidate):
        for path in side.load(sorted(needed)):
            gaps.append(Finding("FILE_LIMIT", file=path))
    changes = _pair_renames(base, candidate, changes)
    return Snapshot(git, profile, base_commit, head_commit, bases[0], base, candidate, changes, _unique(gaps))


def _links(side: Side, wanted, gaps: list[Finding]) -> None:
    for path, entry in side.files.items():
        if entry.mode in ("120000", "160000") and path not in side.unavailable:
            side.unavailable.add(path)
            if wanted(path):
                gaps.append(Finding("LINK_UNSUPPORTED", file=path))


def _unique(gaps: list[Finding]) -> list[Finding]:
    return list({(gap.code, gap.file): gap for gap in gaps}.values())


def _reconcile(tree: _Worktree, base_tree, head_tree, gaps: list[Finding], wanted) -> dict[str, str]:
    """Assign object IDs to work tree files, name their state and find split staging."""
    states: dict[str, str] = {}
    for path, entry in tree.files.items():
        if entry.data is None:
            continue
        known = [t[path][1] for t in (tree.staged, head_tree, base_tree) if path in t]
        entry.oid = next((oid for oid in known if _same_content(entry, oid)), "") or blob_id(entry.data, 40)
    for path in {*tree.files, *tree.missing, *head_tree, *base_tree, *tree.staged}:
        if not wanted(path) or path in tree.unavailable:
            continue
        head = head_tree.get(path, (None, None))[1]
        staged = tree.staged.get(path, (None, None))[1]
        actual = tree.files[path].oid if path in tree.files else None
        if path in tree.untracked:
            states[path] = "untracked"
        elif actual != staged:
            states[path] = "unstaged"
        elif staged != head:
            states[path] = "staged"
        else:
            states[path] = "committed"
        # Committing now would record content that this snapshot does not show.
        if staged != head and staged != actual:
            gaps.append(Finding("STAGED_DIVERGENCE", file=path))
    return states


def _changes(base: Side, candidate: Side, wanted, states: dict[str, str]) -> list[Change]:
    changes = []
    for path in sorted({*base.files, *candidate.files}):
        if not wanted(path) or path in candidate.unavailable or path in base.unavailable:
            continue
        before, after = base.files.get(path), candidate.files.get(path)
        state = states.get(path, "committed")
        if before is None:
            changes.append(Change(path, "added", state=state))
        elif after is None:
            changes.append(Change(path, "deleted", state=state))
        elif before.oid != after.oid:
            changes.append(Change(path, "modified", state=state))
    return changes


def _pair_renames(base: Side, candidate: Side, changes: list[Change]) -> list[Change]:
    deleted = [c for c in changes if c.status == "deleted"]
    added = [c for c in changes if c.status == "added"]
    if not deleted or not added:
        return changes
    pairs: dict[str, Change] = {}  # new path -> deleted change

    def lines(side: Side, path: str) -> frozenset[bytes]:
        data = side.files[path].data or b""
        return frozenset(line.strip() for line in data.splitlines() if line.strip())

    old = {c.path: (base.files[c.path].oid, lines(base, c.path)) for c in deleted}
    new = {c.path: (candidate.files[c.path].oid, lines(candidate, c.path)) for c in added}
    broad = len(old) * len(new) <= 40_000
    scored = []
    for before, (old_id, old_lines) in old.items():
        for after, (new_id, new_lines) in new.items():
            same_name = before.rpartition("/")[2] == after.rpartition("/")[2]
            if old_id == new_id:
                score = 2.0
            elif (broad or same_name) and before.rpartition(".")[2] == after.rpartition(".")[2]:
                union = len(old_lines | new_lines)
                score = len(old_lines & new_lines) / union if union else 0.0
            else:
                continue
            if score >= 0.5:
                scored.append((-score, not same_name, before, after))
    by_path = {c.path: c for c in deleted}
    taken: set[str] = set()
    for _, _, before, after in sorted(scored):
        if before not in taken and after not in pairs:
            taken.add(before)
            pairs[after] = by_path[before]
    result = []
    for change in changes:
        if change.status == "deleted" and change.path in taken:
            continue
        if change.path in pairs and change.status == "added":
            # An unstaged rename shows as an untracked file, which names the state best.
            result.append(Change(change.path, "renamed", pairs[change.path].path, change.state))
        else:
            result.append(change)
    return result


def is_document(path: str) -> bool:
    return path.lower().endswith(_DOCUMENTS)
