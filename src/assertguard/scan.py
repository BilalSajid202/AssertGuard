"""The static scan: combine snapshots, index, rules and settings."""

from __future__ import annotations

from collections import Counter

from .matching import match
from .model import Finding, Result
from .pyindex import Index, Module, Unit, digest
from .rules import added_fixture, ambiguous_move, compare_modules, compare_units, removed_helper, removed_test
from .settings import compare_ignores, compare_settings, patterns_for
from .snapshot import SETTINGS, Change, Snapshot, in_scope, is_document, under
from .waivers import apply_waivers


def scan(snap: Snapshot, result: Result, waivers: list[dict]) -> None:
    findings = list(snap.gaps)
    base_patterns = patterns_for(snap, snap.base)
    # Tests stay visible under the baseline patterns even when the candidate narrows its own.
    old_index = Index(snap, snap.base, base_patterns)
    new_index = Index(snap, snap.candidate, base_patterns.union(patterns_for(snap, snap.candidate)))
    found, selection = compare_settings(snap)
    findings += found
    findings += _roots(snap, base_patterns)

    sources = [c for c in snap.changes if c.path.endswith(".py") or (c.previous or "").endswith(".py")]
    renamed = {c.previous: c.path for c in sources if c.previous}
    old_tests: dict[str, Unit] = {}
    new_tests: dict[str, Unit] = {}
    old_helpers: dict[str, Unit] = {}
    new_helpers: dict[str, Unit] = {}
    pairs: list[tuple[Change, Module | None, Module | None]] = []
    for change in sources:
        before = None if change.status == "added" else old_index.get(change.previous or change.path)
        after = None if change.status == "deleted" else new_index.get(change.path)
        problem = [m for m in (before, after) if m is not None and m.problem]
        if problem:
            findings += [Finding(m.problem, file=m.path) for m in problem[-1:]]
            continue
        pairs.append((change, before, after))
        for module, index, tests, helpers in ((before, old_index, old_tests, old_helpers), (after, new_index, new_tests, new_helpers)):
            if module is None:
                continue
            own = index.tests(module)
            tests.update(own)
            nodes = {id(u.node) for u in own.values() if not u.inherited}
            for unit in [*module.units.values(), *(u for c in module.classes.values() for u in c.units.values())]:
                if id(unit.node) not in nodes:
                    helpers[unit.id] = unit

    matches = match(old_tests, new_tests, renamed)
    contexts = {(b.path, a.path) for _, b, a in pairs if b is not None and a is not None and b.context_key == a.context_key}
    compared = 0
    for old_id, new_id in matches.pairs:
        old, new = old_tests[old_id], new_tests[new_id]
        compared += 1
        if (old.module.path, new.module.path) in contexts and old.source == new.source and not old.inherited:
            continue
        findings += compare_units(old_index, new_index, old, new, True, selection)
    findings += [removed_test(old_tests[key]) for key in matches.removed]
    findings += [ambiguous_move(old_tests[key]) for key in matches.ambiguous]

    findings += _helpers(old_index, new_index, old_helpers, new_helpers, renamed, contexts, old_tests, new_tests)
    texts = _Mentions(snap)
    for _, before, after in pairs:
        if after is not None:
            shared = not old_index.patterns.file(before.path) if before is not None else False
            findings += compare_modules(old_index, new_index, before, after, shared, texts)
            if after.path.rpartition("/")[2] == "conftest.py":
                findings += compare_ignores(old_index, new_index, before, after)
            findings += _inheritance(old_index, new_index, before, after)
        findings += _dynamic(before, after)
    findings += _data_files(snap)

    result.findings = _fingerprint(findings)
    for finding in result.findings:
        if finding.code in _RULES:
            finding.disposition = "block" if finding.code in snap.profile.block else "review"
    counts = apply_waivers(waivers, result.findings)
    _scope(snap, result, compared, len(matches.added), counts)


_RULES = frozenset(f"AG{n:03}" for n in range(1, 11))


def _helpers(old_index: Index, new_index: Index, old: dict[str, Unit], new: dict[str, Unit], renamed: dict[str, str],
             contexts: set, old_tests: dict[str, Unit], new_tests: dict[str, Unit]) -> list[Finding]:
    findings: list[Finding] = []
    by_name: dict[str, list[Unit]] = {}
    for unit in new.values():
        by_name.setdefault(unit.name, []).append(unit)
    used: set[str] = set()
    for key, unit in old.items():
        path, _, qual = key.partition("::")
        target = new.get(key) or new.get(f"{renamed.get(path, path)}::{qual}")
        if target is None and key in new_tests:
            continue  # the helper became a collected test
        if target is None:
            moved = [u for u in by_name.get(unit.name, []) if u.id not in old and (u.fixture is None) == (unit.fixture is None)]
            target = moved[0] if len(moved) == 1 else None
        if target is None:
            findings += removed_helper(old_index, unit)
            continue
        used.add(target.id)
        if (unit.module.path, target.module.path) in contexts and unit.source == target.source:
            continue
        findings += compare_units(old_index, new_index, unit, target, False)
    fixtures = {u.name for u in old.values() if u.fixture is not None}
    fixtures |= {u.name for m in _conftests(old_index) for u in m.units.values() if u.fixture is not None}
    for key, unit in new.items():
        if key not in used and unit.fixture is not None:
            findings += added_fixture(new_index, unit, unit.name in fixtures)
    return findings


def _conftests(index: Index) -> list[Module]:
    paths = [p for p in index.side.files if p.rpartition("/")[2] == "conftest.py" and in_scope(index.snap.profile, p)]
    return [m for m in map(index.get, paths) if m is not None]


def _inheritance(old_index: Index, new_index: Index, before: Module | None, after: Module) -> list[Finding]:
    findings = []
    for qual, cls in (before.classes if before is not None else {}).items():
        new = after.classes.get(qual)
        if new is None or not any(old_index.patterns.cls(p) for p in (cls.node.name,)):
            continue
        lost = set(old_index.ancestry(cls)[1]) - set(new_index.ancestry(new)[1]) - {"object", "ABC", "abc.ABC"}
        if any(not name.endswith("TestCase") for name in lost):
            findings.append(Finding("UNRESOLVED_INHERITANCE", file=after.path, test=cls.id))
    return findings


def _dynamic(before: Module | None, after: Module | None) -> list[Finding]:
    """Report generated tests unless the construct and everything around it are unchanged."""
    old = before.dynamic if before is not None else {}
    new = after.dynamic if after is not None else {}
    if not old and not new:
        return []
    same_context = before is not None and after is not None and before.context_key == after.context_key
    if old.keys() == new.keys() and (same_context or all(key.startswith(("star:", "hook:")) for key in new)):
        return []
    module = after or before
    changed = sorted(set(new) ^ set(old)) or sorted(new or old)
    where_old = next((old[k] for k in changed if k in old), None)
    where_new = next((new[k] for k in changed if k in new), None)
    return [Finding("DYNAMIC_TESTS", file=module.path, baseline=where_old, candidate=where_new)]


def _data_files(snap: Snapshot) -> list[Finding]:
    """Changed test data can change what an unchanged assertion checks."""
    findings = []
    for change in snap.changes:
        path = change.previous or change.path
        if path.endswith(".py") or is_document(path) or change.status == "added" or not _within_roots(snap, path) or _is_setting(path):
            continue
        if change.status == "renamed" and snap.base.files[path].oid == snap.candidate.files[change.path].oid:
            continue
        findings.append(Finding("FIXTURE_CHANGED", file=path, candidate_file=change.path if change.status != "deleted" else "",
                                kind="test data file removed" if change.status == "deleted" else "test data file changed",
                                material=snap.base.files[path].oid + (snap.candidate.files[change.path].oid if change.status != "deleted" else "")))
    return findings


def _is_setting(path: str) -> bool:
    return path.rpartition("/")[2] in SETTINGS


def _within_roots(snap: Snapshot, path: str) -> bool:
    return any(under(path, root) for root in (*snap.profile.roots, *snap.profile.fixtures))


def _roots(snap: Snapshot, patterns) -> list[Finding]:
    findings = []
    for root in snap.profile.roots:
        if not any(under(p, root) for side in (snap.base, snap.candidate) for p in side.files):
            findings.append(Finding("ROOT_MISSING", file=root))
    if not findings and not any(patterns.file(p) and any(under(p, r) for r in snap.profile.roots)
                                for side in (snap.base, snap.candidate) for p in side.files):
        findings.append(Finding("NO_TESTS"))
    return findings


class _Mentions:
    """Does any in-scope file mention a name? Reads each file at most once."""

    def __init__(self, snap: Snapshot) -> None:
        self.snap = snap
        self.data: list[tuple[str, bytes]] | None = None

    def __call__(self, name: str) -> bool:
        if self.data is None:
            side = self.snap.candidate
            paths = [p for p in side.files if p.endswith(".py") and _within_roots(self.snap, p)]
            side.load(paths)
            self.data = [(p, side.files[p].data or b"") for p in paths]
        wanted = name.encode()
        return sum(wanted in data for _, data in self.data) > 1


def _fingerprint(findings: list[Finding]) -> list[Finding]:
    """Drop exact repeats and bind each finding to the code it describes."""
    unique: dict[tuple, Finding] = {}
    repeats: Counter = Counter()
    for finding in findings:
        place = (finding.code, finding.file, finding.test, finding.kind, finding.baseline, finding.candidate)
        if finding.code in ("AG003", "AG006", "AG010", "AG007", "FIXTURE_CHANGED") and place in unique:
            continue
        if place in unique:
            repeats[place] += 1
            place = (*place, repeats[place])
        unique[place] = finding
    seen: Counter = Counter()
    result = []
    for finding in sorted(unique.values(), key=Finding.sort_key):
        text = "\0".join((finding.code, finding.file, finding.test, finding.kind, finding.material))
        seen[text] += 1
        finding.fingerprint = digest(f"{text}\0{seen[text]}")
        result.append(finding)
    return result


def _scope(snap: Snapshot, result: Result, compared: int, added: int, waivers: dict) -> None:
    def files(side) -> int:
        return sum(p.endswith(".py") and _within_roots(snap, p) for p in side.files)
    result.scope.update({
        "base_commit": snap.base_commit,
        "merge_base": snap.merge_base,
        "head": snap.profile.head,
        "head_commit": snap.head_commit,
        "requested": {"roots": list(snap.profile.roots), "fixtures": list(snap.profile.fixtures),
                      "blocking_rules": sorted(snap.profile.block)},
        "completed": {"baseline_files": files(snap.base), "candidate_files": files(snap.candidate),
                      "changed_files": len(snap.changes), "tests_compared": compared, "tests_added": added},
        "skipped": [{"path": c.path, "reason": "not Python source"} for c in snap.changes
                    if not c.path.endswith(".py") and not _is_setting(c.path)],
        "unavailable": [{"path": f.file, "reason": f.code} for f in result.findings if f.disposition == "incomplete"],
        "unavailable_files": len({f.file for f in result.findings if f.disposition == "incomplete" and f.file}),
        "changes": [{"path": c.path, "status": c.status, "state": c.state, **({"previous": c.previous} if c.previous else {})}
                    for c in snap.changes],
        "waivers": waivers,
        "replay": "untested",
    })
