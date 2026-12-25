"""Match baseline tests to candidate tests (AG-02)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .evidence import Evidence


@dataclass(frozen=True)
class Stub:
    """What matching and reporting need to know about a test without its syntax tree."""

    id: str
    path: str
    name: str
    structure: str
    digest: str
    span: tuple[int, int]
    checks: bool = False  # known only for files that exist in both snapshots
    evidence: Evidence | None = None
    lines: frozenset[int] = frozenset()  # checksums of the source lines, to recognize edited moves


@dataclass
class Matches:
    pairs: list[tuple[str, str]] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)


def similar(removed: list[Stub], added: list[Stub], renamed: dict[str, str]) -> list[tuple[str, str]]:
    """Pair missing tests with new ones that contain most of their lines.

    A pair is compared like any other, so whatever the new test does not check is still reported.
    """
    by_line: dict[int, list[Stub]] = defaultdict(list)
    for stub in added:
        for line in stub.lines:
            by_line[line].append(stub)
    scored = []
    for old in removed:
        shared: dict[str, int] = defaultdict(int)
        targets: dict[str, Stub] = {}
        for line in old.lines:
            for new in by_line.get(line, ())[:200]:
                shared[new.id] += 1
                targets[new.id] = new
        for key, count in shared.items():
            new = targets[key]
            same_name, same_file = new.name == old.name, new.path == renamed.get(old.path, old.path)
            share = count / len(old.lines)
            if share >= 0.5 and (same_name or same_file and share >= 0.6 and count >= 2):
                scored.append((-share, not same_name, not same_file, old.id, key))
    pairs: dict[str, str] = {}
    used: set[str] = set()
    for *_, old, new in sorted(scored):
        if old not in pairs and new not in used:
            pairs[old] = new
            used.add(new)
    return list(pairs.items())


def match(base: dict[str, Stub], candidate: dict[str, Stub], renamed: dict[str, str]) -> Matches:
    """Match tests whose exact IDs differ: unique identical structure, then names."""
    result = Matches()
    left, right = dict(base), dict(candidate)

    def pair(old: str, new: str) -> None:
        result.pairs.append((old, new))
        del left[old], right[new]

    for key in base:
        if key in right:
            pair(key, key)
    groups: dict[str, tuple[list[str], list[str]]] = defaultdict(lambda: ([], []))
    for key, stub in left.items():
        groups[stub.structure][0].append(key)
    for key, stub in right.items():
        groups[stub.structure][1].append(key)
    for olds, news in groups.values():
        if not olds or not news:
            continue
        if len(olds) >= len(news):
            names: dict[str, tuple[list[str], list[str]]] = defaultdict(lambda: ([], []))
            for key in olds:
                names[base[key].name][0].append(key)
            for key in news:
                names[candidate[key].name][1].append(key)
            for same_old, same_new in names.values():
                if len(same_old) == len(same_new) == 1:
                    pair(same_old[0], same_new[0])
                elif same_old and same_new:
                    # Repeated names, for example one method in many classes: use the file and qualified name.
                    for old in same_old:
                        target = renamed.get(base[old].path, base[old].path) + "::" + old.partition("::")[2]
                        if target in same_new and target in right:
                            pair(old, target)
        olds = [key for key in olds if key in left]
        news = [key for key in news if key in right]
        if len(olds) == len(news) == 1:
            pair(olds[0], news[0])
        elif olds and news:
            for key in olds:
                result.ambiguous.append(key)
                del left[key]
    for key in list(left):
        path, _, qual = key.partition("::")
        target = f"{renamed[path]}::{qual}" if path in renamed else ""
        if target in right:
            pair(key, target)
    # The same function name, used once in the file, with another class or style. The comparison of
    # the two tests then reports every check that is really gone.
    names = defaultdict(lambda: ([], []))
    for key in left:
        if base[key].checks:
            names[renamed.get(base[key].path, base[key].path), base[key].name][0].append(key)
    for key in right:
        names[candidate[key].path, candidate[key].name][1].append(key)
    for olds, news in names.values():
        if len(olds) == len(news) == 1:
            pair(olds[0], news[0])
    result.removed = sorted(left)
    result.added = sorted(right)
    return result
