"""Match baseline tests to candidate tests (AG-02)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .pyindex import Unit


@dataclass
class Matches:
    pairs: list[tuple[str, str]] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)


def match(base: dict[str, Unit], candidate: dict[str, Unit], renamed: dict[str, str]) -> Matches:
    """Exact IDs first, then unique identical structure, then the same name in a renamed file."""
    result = Matches()
    result.pairs = [(key, key) for key in base if key in candidate]
    left = {key: unit for key, unit in base.items() if key not in candidate}
    right = {key: unit for key, unit in candidate.items() if key not in base}

    def pair(old: str, new: str) -> None:
        result.pairs.append((old, new))
        del left[old], right[new]

    groups: dict[str, tuple[list[str], list[str]]] = defaultdict(lambda: ([], []))
    for key, unit in left.items():
        groups[unit.structure][0].append(key)
    for key, unit in right.items():
        groups[unit.structure][1].append(key)
    for olds, news in list(groups.values()):
        if not olds or not news:
            continue
        if len(olds) >= len(news):
            names = defaultdict(lambda: ([], []))
            for key in olds:
                names[base[key].name][0].append(key)
            for key in news:
                names[candidate[key].name][1].append(key)
            for same_old, same_new in names.values():
                if len(same_old) == len(same_new) == 1:
                    pair(same_old[0], same_new[0])
                elif same_old and same_new:
                    # Repeated names, for example one method in many classes: use the file and qualified name.
                    for old in list(same_old):
                        target = renamed.get(base[old].module.path, base[old].module.path) + "::" + old.partition("::")[2]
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
    result.removed = sorted(left)
    result.added = sorted(right)
    return result
