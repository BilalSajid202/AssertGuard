"""Per-file comparison, in this process or spread over isolated workers.

Everything here depends only on the snapshot and one work item, so the result is
the same however the items are distributed.
"""

from __future__ import annotations

import os
import pickle
import re
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

from .assertions import facts_for
from .evidence import Evidence, already_used, evidence
from .matching import Stub
from .model import Finding, Stop
from .process import run_all
from .pyindex import Index, Module, Patterns, Unit, span
from .rules import Trial, added_fixture, compare_modules, compare_units, removed_helper, room_for_others
from .settings import compare_ignores
from .snapshot import Change, File, Side, Snapshot, under

PARALLEL_BYTES = 1024 * 1024
MAX_WORKERS = 4
WORKER_TIMEOUT = 240
_MAX_RESULT = 512 * 1024 * 1024
# Findings that show a possible counterpart to be weaker than the missing test.
_DOUBTS = frozenset({"AG006", "ASSERTION_GUARDED"})
_WORD = re.compile(rb"[A-Za-z]+|\d+")


@dataclass(frozen=True)
class HelperStub:
    id: str
    path: str
    name: str
    fixture: bool
    autouse: bool
    structure: str = ""
    lost: tuple[Finding, ...] = ()  # reported when no counterpart is found
    gained: tuple[Finding, ...] = ()  # reported when a new fixture takes effect


@dataclass
class ChangeResult:
    findings: list[Finding] = field(default_factory=list)
    compared: int = 0
    old_tests: list[Stub] = field(default_factory=list)
    new_tests: list[Stub] = field(default_factory=list)
    grown: list[Stub] = field(default_factory=list)  # changed tests of a file that also lost tests
    old_helpers: list[HelperStub] = field(default_factory=list)
    new_helpers: list[HelperStub] = field(default_factory=list)
    old_fixtures: set[str] = field(default_factory=set)
    offers: dict[str, Evidence] = field(default_factory=dict)  # checks gained by paired tests


@dataclass(frozen=True)
class PairTask:
    """Units to compare across two files. Helpers use the same path as tests."""

    old_path: str
    new_path: str
    tests: tuple[tuple[str, str], ...]
    helpers: tuple[tuple[str, str], ...]


class Comparer:
    def __init__(self, snap: Snapshot, base_patterns: Patterns, candidate_patterns: Patterns, selection: frozenset[str]) -> None:
        self.snap = snap
        self.old = Index(snap, snap.base, base_patterns)
        # Tests stay visible under the baseline patterns even when the candidate narrows its own.
        self.new = Index(snap, snap.candidate, base_patterns.union(candidate_patterns))
        self.arguments = (base_patterns, candidate_patterns, selection)
        self.selection = selection
        self.mentions = _Mentions(snap)
        self._units: dict[tuple[int, str], tuple[dict[str, Unit], dict[str, Unit]]] = {}

    def units(self, index: Index, module: Module) -> tuple[dict[str, Unit], dict[str, Unit]]:
        """Return the collected tests and every other function of a module."""
        key = (id(index), module.path)
        if key not in self._units:
            tests = index.tests(module)
            nodes = {id(u.node) for u in tests.values() if not u.inherited}
            every = [*module.units.values(), *(u for c in module.classes.values() for u in c.units.values())]
            self._units[key] = tests, {u.id: u for u in every if id(u.node) not in nodes}
        return self._units[key]

    def _pair(self, old: Unit, new: Unit, same_context: bool, is_test: bool) -> list[Finding]:
        if same_context and old.source == new.source and not old.inherited:
            return []
        return compare_units(self.old, self.new, old, new, is_test, self.selection)

    def change(self, change: Change) -> ChangeResult:
        """Compare everything that keeps its ID, and describe what is left for matching."""
        result = ChangeResult()
        after = None if change.status == "deleted" else self.new.get(change.path)
        before = None if change.status == "added" else self.old.get(change.previous or change.path, after)
        problems = [m for m in (before, after) if m is not None and m.problem]
        if problems:
            result.findings.append(Finding(problems[-1].problem, file=problems[-1].path))
            return result
        old_tests, old_helpers = self.units(self.old, before) if before is not None else ({}, {})
        new_tests, new_helpers = self.units(self.new, after) if after is not None else ({}, {})
        same = before is not None and after is not None and before.context_key == after.context_key
        pairs = [(unit, new_tests[key]) for key, unit in old_tests.items() if key in new_tests]
        result.compared = len(pairs)
        for old, new in pairs:
            result.findings += self._pair(old, new, same, True)
        result.old_tests = [_stub(key, unit) for key, unit in old_tests.items() if key not in new_tests]
        result.new_tests = [_stub(key, unit) for key, unit in new_tests.items() if key not in old_tests]
        if before is not None and after is not None and (result.old_tests or result.new_tests):
            result.old_tests = [self._describe(self.old, stub, old_tests[stub.id]) for stub in result.old_tests]
            result.new_tests = [self._describe(self.new, stub, new_tests[stub.id]) for stub in result.new_tests]
            self._offer(result, pairs)
        if result.old_tests:
            result.grown = [replace(_stub(new.id, new), previous=old.id) for old, new in pairs if old.source != new.source]
        for key, unit in old_helpers.items():
            if unit.fixture is not None:
                result.old_fixtures.add(unit.name)
            if key in new_helpers:
                result.findings += self._pair(unit, new_helpers[key], same, False)
            elif key not in new_tests:  # a helper that became a collected test loses nothing
                result.old_helpers.append(HelperStub(key, unit.module.path, unit.name, unit.fixture is not None, unit.autouse, unit.structure,
                                                     lost=tuple(removed_helper(self.old, unit))))
        for key, unit in new_helpers.items():
            if key not in old_helpers:
                # The setup of a new class or file concerns new tests only.
                known = unit.fixture is not None or before is not None and (unit.cls is None or unit.cls.qual in before.classes)
                result.new_helpers.append(HelperStub(key, unit.module.path, unit.name, unit.fixture is not None, unit.implicit and known,
                                                     structure=unit.structure,
                                                     gained=tuple(added_fixture(self.new, unit, True)) if known else ()))
        if after is not None:
            shared = before is not None and not self.old.patterns.file(before.path)
            result.findings += compare_modules(self.old, self.new, before, after, shared, self.mentions)
            if after.path.rpartition("/")[2] == "conftest.py":
                result.findings += compare_ignores(self.old, self.new, before, after)
            result.findings += self._inheritance(before, after)
        result.findings += _dynamic(before, after)
        return result

    def pair_task(self, task: PairTask) -> ChangeResult:
        after = self.new.get(task.new_path)
        before = self.old.get(task.old_path, after)
        same = before.context_key == after.context_key
        result = ChangeResult()
        for ids, position in ((task.tests, 0), (task.helpers, 1)):
            old, new = self.units(self.old, before)[position], self.units(self.new, after)[position]
            pairs = [(old[a], new[b]) for a, b in ids]
            for a, b in pairs:
                result.findings += self._pair(a, b, same, position == 0)
            if position == 0:
                self._offer(result, pairs)
        return result

    def adopt(self, proposals: list[tuple[str, str]], previous: dict[str, str], found_again: frozenset[str]) -> tuple[ChangeResult, set[str]]:
        """Accept proposed counterparts of missing tests, best first, and return the tests that got one.

        A new check stands for one missing check, or for one with every parameter case it gained. So
        several tests can be merged into one, but one new test cannot excuse any number of removed ones.
        ``found_again`` identifies the checks of missing tests that need no counterpart any more.
        """
        result, done, rooms, pairs = ChangeResult(), set(), {}, []
        for a, b in proposals:
            if a in done:
                continue
            old, new = self._test(self.old, a), self._test(self.new, b)
            if b not in rooms:
                room = room_for_others(self.old, self.new, self._test(self.old, previous[b]) if b in previous else None, new)
                rooms[b] = [max(0, n - gone) for n, gone in zip(room, already_used(self.new, new, found_again))]
            trial = Trial(rooms[b])
            found = compare_units(self.old, self.new, old, new, True, self.selection, trial)
            if 4 * trial.lost > trial.total or any(f.code in _DOUBTS or f.kind == "parameter set removed" for f in found):
                continue
            if not trial.total and (b in previous or any(new is n for _, n in pairs)):
                continue  # without a check to compare, a new test stands for one other test at most
            done.add(a)
            rooms[b] = trial.room
            pairs.append((old, new))
            result.findings += found or [  # a test never disappears without a word
                Finding("TEST_REWRITTEN", file=old.module.path, test=a, kind="test replaced by a similar one", baseline=span(old.node),
                        candidate=span(new.node), candidate_file=new.module.path, material=f"{old.digest}|{new.digest}")]
        self._offer(result, pairs)
        return result, done

    def _test(self, index: Index, key: str) -> Unit:
        return self.units(index, index.get(key.partition("::")[0]))[0][key]

    def _describe(self, index: Index, stub: Stub, unit: Unit) -> Stub:
        return replace(stub, checks=bool(facts_for(index, unit).checks), evidence=evidence(index, unit))

    def _offer(self, result: ChangeResult, pairs: list[tuple[Unit, Unit]]) -> None:
        """Record what paired tests check in addition, and the setup that every lost check needs."""
        setup = {}
        for old, new in pairs:
            if old.source != new.source:
                before, after = evidence(self.old, old), evidence(self.new, new)
                setup[old.id] = before.setup
                if after.keys - before.keys:
                    result.offers[new.id] = replace(after, keys=after.keys - before.keys)
        for finding in result.findings:
            if finding.lost is not None and finding.test in setup:
                finding.lost = finding.lost[0], setup[finding.test]

    def _inheritance(self, before: Module | None, after: Module) -> list[Finding]:
        findings = []
        for qual, cls in (before.classes if before is not None else {}).items():
            new = after.classes.get(qual)
            if new is None or not self.old.patterns.cls(cls.node.name):
                continue
            lost = set(self.old.ancestry(cls)[1]) - set(self.new.ancestry(new)[1]) - {"object", "ABC", "abc.ABC"}
            if any(not name.endswith("TestCase") for name in lost):
                findings.append(Finding("UNRESOLVED_INHERITANCE", file=after.path, test=cls.id))
        return findings

    def perform(self, item: Change | PairTask):
        return self.change(item) if isinstance(item, Change) else self.pair_task(item)

    # Distribution ---------------------------------------------------------------------------

    def run(self, items: list) -> list:
        """Process items in order, using workers when the sources are large."""
        workers = min(MAX_WORKERS, os.cpu_count() or 1, len(items))
        weights = [self._weight(item) for item in items]
        if workers < 2 or sum(weights) < PARALLEL_BYTES:
            return [self.perform(item) for item in items]
        loads, shares = [0] * workers, [[] for _ in range(workers)]
        for number in sorted(range(len(items)), key=lambda n: -weights[n]):
            lightest = loads.index(min(loads))
            shares[lightest].append(number)
            loads[lightest] += weights[number]
        snap = self._portable()
        package = str(Path(__file__).resolve().parents[1])
        # -I and an explicit path: nothing may be imported from the repository or the environment.
        code = f"import sys;sys.path.insert(0,{package!r});from assertguard.compare import work;work()"
        argv = [sys.executable, "-I", "-X", "utf8", "-c", code]
        jobs = [(argv, {"env": dict(os.environ), "cwd": package, "timeout": WORKER_TIMEOUT, "max_output": _MAX_RESULT,
                        "stdin": pickle.dumps((snap, self.arguments, [items[n] for n in share]), pickle.HIGHEST_PROTOCOL)})
                for share in shares]
        results: list = [None] * len(items)
        for share, done in zip(shares, run_all(jobs)):
            if done.timed_out or done.overflow:
                raise Stop("ANALYSIS_LIMIT", "a comparison worker exceeded its limit")
            if done.code != 0:
                raise RuntimeError("worker failed")
            values = pickle.loads(done.stdout)
            if isinstance(values, Stop):
                raise values
            for number, value in zip(share, values, strict=True):
                results[number] = value
        return results

    def _weight(self, item: Change | PairTask) -> int:
        paths = (item.previous or item.path, item.path) if isinstance(item, Change) else (item.old_path, item.new_path)
        return 1 + sum(len(entry.data or b"") for side, path in zip((self.snap.base, self.snap.candidate), paths)
                       if (entry := side.files.get(path)) is not None)

    def _portable(self) -> Snapshot:
        """Leave out content that a worker can read again from the object store."""
        changed = {p for c in self.snap.changes for p in (c.path, c.previous) if p}
        stored = {entry.oid for entry in self.snap.base.files.values()}

        def slim(side: Side) -> Side:
            files = {path: File(entry.mode, entry.oid) if path not in changed and entry.oid in stored else entry
                     for path, entry in side.files.items()}
            return replace(side, files=files)
        return replace(self.snap, base=slim(self.snap.base), candidate=slim(self.snap.candidate))


def work() -> None:
    """Entry point of an isolated worker. Its input comes only from the parent process."""
    import gc

    gc.disable()
    snap, arguments, items = pickle.load(sys.stdin.buffer)
    comparer = Comparer(snap, *arguments)
    try:
        value: object = [comparer.perform(item) for item in items]
    except Stop as stop:
        value = stop
    sys.stdout.buffer.write(pickle.dumps(value, pickle.HIGHEST_PROTOCOL))
    sys.stdout.buffer.flush()


def _stub(key: str, unit: Unit) -> Stub:
    where = span(unit.owner.node) if unit.inherited and unit.owner is not None else span(unit.node)
    words = frozenset(word.lower() for word in _WORD.findall(unit.source) if len(word) > 1)
    return Stub(key, key.partition("::")[0], unit.name, unit.structure, unit.digest, where, words=words)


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


class _Mentions:
    """Does any other in-scope file mention a name? Reads each file at most once."""

    def __init__(self, snap: Snapshot) -> None:
        self.snap = snap
        self.data: list[bytes] | None = None

    def __call__(self, name: str) -> bool:
        if self.data is None:
            side = self.snap.candidate
            roots = (*self.snap.profile.roots, *self.snap.profile.fixtures)
            paths = [p for p in side.files if p.endswith(".py") and any(under(p, root) for root in roots)]
            side.load(paths)
            self.data = [side.files[p].data or b"" for p in paths]
        wanted = name.encode()
        return sum(wanted in data for data in self.data) > 1
