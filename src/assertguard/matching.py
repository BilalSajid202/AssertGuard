"""Match baseline tests to candidate tests (AG-02)."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from math import fsum, log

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
    previous: str = ""  # the ID in the baseline of a test that is only changed
    checks: bool = False  # known only for files that exist in both snapshots
    evidence: Evidence | None = None
    words: frozenset[bytes] = frozenset()  # of the source, to recognize tests that were renamed, moved or merged and edited


@dataclass
class Matches:
    pairs: list[tuple[str, str]] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)


_COMMON = frozenset(b"""and as assert async await class def elif else equal except false finally for from if import in int is lambda mark none not or
    parametrize pass pytest raises return self str test true try while with yield""".split())
_RARE = 12  # the rarest words of a test decide which counterparts are looked at
_CROWD = 50  # a word in more tests than this does not tell them apart, and looking at all of them takes too long
_CHOICES = 3


def similar(removed: list[Stub], candidates: list[Stub], renamed: dict[str, str]) -> list[tuple[str, str]]:
    """Rank possible counterparts of missing tests, best first. A rare word that both contain counts more than a common one.

    This only proposes pairs. The comparison of the checks decides whether one is accepted.
    """
    count = Counter(word for stub in (*removed, *candidates) for word in stub.words)
    total = len(removed) + len(candidates)
    weight = {word: 0.0 if word in _COMMON else log(1 + total / number) for word, number in count.items()}
    holders: dict[tuple[str, bytes], list[Stub]] = defaultdict(list)
    for stub in candidates:
        for word in stub.words:
            if weight[word]:
                holders[stub.path, word].append(stub)
                holders["", word].append(stub)
    scored = []
    for old in removed:
        path = renamed.get(old.path, old.path)
        whole = fsum(weight[w] for w in old.words) or 1.0
        pool: dict[str, Stub] = {}
        for place in (path, ""):
            known = [w for w in old.words if len(holders.get((place, w), ())) in range(1, _CROWD + 1)]
            for word in sorted(known, key=lambda w: (-weight[w], w))[:_RARE]:
                pool.update((stub.id, stub) for stub in holders[place, word])
        options = []
        for new in pool.values():
            name = _name_share(old.name, new.name)
            if new.path != path and name < 0.5:
                continue
            share = fsum(weight[w] for w in old.words & new.words) / whole
            if share >= (0.5 if name == 1 else 0.6):
                options.append((-round(share + 0.3 * name + 0.1 * (new.path == path), 6), old.id, new.id))
        scored += sorted(options)[:_CHOICES]
    return [(old, new) for _, old, new in sorted(scored)]


def _name_share(a: str, b: str) -> float:
    words, others = ({w for w in name.lower().split("_") if w not in ("", "test")} for name in (a, b))
    return len(words & others) / max(1, len(words | others)) if a != b else 1.0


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
