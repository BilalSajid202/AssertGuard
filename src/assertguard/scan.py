"""The static scan: combine snapshots, index, rules and settings."""

from __future__ import annotations

from collections import Counter

from .compare import ChangeResult, Comparer, HelperStub, PairTask
from .evidence import Evidence
from .matching import Stub, match, similar
from .model import Finding, Result
from .pyindex import digest
from .settings import compare_settings, patterns_for
from .snapshot import SETTINGS, Snapshot, in_scope, is_document, under
from .waivers import apply_waivers

_RULES = frozenset(f"AG{n:03}" for n in range(1, 11))


def scan(snap: Snapshot, result: Result, waivers: list[dict]) -> None:
    findings = list(snap.gaps)
    patterns = patterns_for(snap, snap.base)
    found, selection = compare_settings(snap)
    findings += found
    findings += _roots(snap, patterns)

    comparer = Comparer(snap, patterns, patterns_for(snap, snap.candidate), selection)
    sources = [c for c in snap.changes if c.path.endswith(".py") or (c.previous or "").endswith(".py")]
    renamed = {c.previous: c.path for c in sources if c.previous}
    parts: list[ChangeResult] = comparer.run(sources)
    for part in parts:
        findings += part.findings
    old_tests = {stub.id: stub for part in parts for stub in part.old_tests}
    new_tests = {stub.id: stub for part in parts for stub in part.new_tests}
    matches = match(old_tests, new_tests, renamed)
    findings += [_missing("AMBIGUOUS_MOVE", old_tests[key], "several identical candidates") for key in matches.ambiguous]
    helper_pairs, helper_findings = _helpers(comparer, parts, renamed)
    findings += helper_findings

    extras = comparer.run(_tasks(matches.pairs, helper_pairs))
    added = [new_tests[key] for key in matches.added]
    offers = _offers([*parts, *extras], added)
    missing = [old_tests[key] for key in matches.removed if not _absorbed(old_tests[key], offers, renamed)]
    grown = [stub for part in parts for stub in part.grown]
    absent = {stub.id for stub in missing}
    found_again = frozenset(key for i in matches.removed if i not in absent for key in old_tests[i].evidence.keys)
    adopted, moved = comparer.adopt(similar(missing, [*added, *grown], renamed), {stub.id: stub.previous for stub in grown}, found_again)
    extras.append(adopted)
    for extra in extras:
        findings += extra.findings
    findings = [f for f in findings if f.lost is None or not _still_checked(f, offers, renamed)]
    findings += [_missing("AG004", stub, "test removed") for stub in missing if stub.id not in moved]
    findings += _data_files(snap)

    result.findings = _fingerprint(findings)
    for finding in result.findings:
        if finding.code in _RULES:
            finding.disposition = "block" if finding.code in snap.profile.block else "review"
    counts = apply_waivers(waivers, result.findings)
    _scope(snap, result, sum(part.compared for part in parts) + len(matches.pairs), len(matches.added), counts)


def _tasks(tests: list[tuple[str, str]], helpers: list[tuple[str, str]]) -> list[PairTask]:
    tasks: dict[tuple[str, str], tuple[list, list]] = {}
    for position, pairs in ((0, tests), (1, helpers)):
        for old, new in pairs:
            files = old.partition("::")[0], new.partition("::")[0]
            tasks.setdefault(files, ([], []))[position].append((old, new))
    return [PairTask(*files, tuple(tests), tuple(helpers)) for files, (tests, helpers) in tasks.items()]


def _offers(parts: list[ChangeResult], added: list[Stub]) -> dict[str, list[Evidence]]:
    """Checks that a file gained, from changed and from added tests."""
    offers: dict[str, list[Evidence]] = {}
    for key, value in [*((k, v) for part in parts for k, v in part.offers.items()), *((s.id, s.evidence) for s in added)]:
        if value is not None and value.keys:
            offers.setdefault(key.partition("::")[0], []).append(value)
    return offers


def _still_checked(finding: Finding, offers: dict[str, list[Evidence]], renamed: dict[str, str]) -> bool:
    key, setup = finding.lost
    files = {renamed.get(finding.file, finding.file), finding.candidate_file}
    return setup is not None and any(o.covers(key, setup) for file in files for o in offers.get(file, ()))


def _absorbed(stub: Stub, offers: dict[str, list[Evidence]], renamed: dict[str, str]) -> bool:
    """True when every check of a missing test is still made by tests that the same file gained."""
    known = stub.evidence
    return known is not None and known.complete and bool(known.keys) and all(
        any(o.covers(key, known.setup) for o in offers.get(renamed.get(stub.path, stub.path), ())) for key in known.keys)


def _missing(code: str, stub: Stub, kind: str) -> Finding:
    return Finding(code, file=stub.path, test=stub.id, kind=kind, baseline=stub.span, material=stub.digest)


def _helpers(comparer: Comparer, parts: list[ChangeResult], renamed: dict[str, str]) -> tuple[list[tuple[str, str]], list[Finding]]:
    """Match helpers and fixtures that moved, and report the ones that vanished or took over."""
    new = {stub.id: stub for part in parts for stub in part.new_helpers}
    by_name: dict[str, list[HelperStub]] = {}
    for stub in new.values():
        by_name.setdefault(stub.name, []).append(stub)
    pairs: list[tuple[str, str]] = []
    findings: list[Finding] = []
    for stub in (stub for part in parts for stub in part.old_helpers):
        path, _, qual = stub.id.partition("::")
        target = new.get(f"{renamed.get(path, path)}::{qual}")
        if target is None:
            moved = [u for u in by_name.get(stub.name, []) if u.fixture == stub.fixture]
            if not moved:  # the same body in the same file under another name
                moved = [u for u in new.values() if u.structure == stub.structure and u.fixture == stub.fixture and
                         u.path == renamed.get(path, path)]
            target = moved[0] if len(moved) == 1 else None
        if target is None:
            findings += stub.lost
        else:
            pairs.append((stub.id, target.id))
    used = {target for _, target in pairs}
    added = [stub for key, stub in new.items() if key not in used and (stub.fixture or stub.autouse)]
    if added:
        known = {name for part in parts for name in part.old_fixtures} | _conftest_fixtures(comparer)
        for stub in added:
            if stub.autouse or stub.name in known:
                findings += stub.gained
    return pairs, findings


def _conftest_fixtures(comparer: Comparer) -> set[str]:
    index = comparer.old
    paths = [p for p in index.side.files if p.rpartition("/")[2] == "conftest.py" and in_scope(comparer.snap.profile, p)]
    return {unit.name for module in map(index.get, paths) if module is not None for unit in module.units.values() if unit.fixture is not None}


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


def _fingerprint(findings: list[Finding]) -> list[Finding]:
    """Drop exact repeats and bind each finding to the code it describes."""
    unique: dict[tuple, Finding] = {}
    repeats: Counter = Counter()
    for finding in findings:
        place = (finding.code, finding.file, finding.test, finding.kind, finding.baseline, finding.candidate)
        if finding.code in ("AG003", "AG005", "AG006", "AG010", "AG007", "FIXTURE_CHANGED") and place in unique:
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
