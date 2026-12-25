"""Compare matched tests and apply the rule catalog (AG-03).

A finding describes an observable change. It never states why somebody made it.
"""

from __future__ import annotations

import ast
from collections import Counter

from .assertions import (
    PRESENCE,
    Applied,
    Check,
    Facts,
    applied,
    elements,
    expand_marks,
    facts_for,
    is_literal,
    label,
    module_facts,
    parameters,
    skip_marks,
)
from .model import Finding
from .pyindex import Index, Module, Unit, dump, span

_SYMMETRIC = ("eq", "ne", "is", "isnot")
_ORDER = ("gt", "ge", "lt", "le")
_CALL_RANK = {"assert_called": 1, "assert_awaited": 1, "assert_called_once": 2, "assert_awaited_once": 2,
              "assert_any_call": 2, "assert_any_await": 2, "assert_called_with": 3, "assert_awaited_with": 3,
              "assert_has_calls": 3, "assert_called_once_with": 4, "assert_awaited_once_with": 4}
_KNOWN_DECORATORS = ("pytest.", "unittest.", "mock.", "functools.", "contextlib.", "hypothesis.", "typing.", "abc.",
                     "asyncio.", "parameterized.", "ddt.", "freezegun.", "pytest_asyncio.", "typing_extensions.")
_BUILTIN_DECORATORS = frozenset({"staticmethod", "classmethod", "property"})


def _finding(code: str, base: Unit | None, candidate: Unit | None, kind: str, before=None, after=None,
             material: str = "", test: str = "", file: str = "") -> Finding:
    anchor = base or candidate
    return Finding(code, file=file or (anchor.module.path if anchor else ""), test=test or (anchor.id if anchor else ""),
                   kind=kind, baseline=before, candidate=after,
                   candidate_file=candidate.module.path if candidate else "",
                   material=material + "|" + (candidate.digest if candidate else ""))


# Checks ---------------------------------------------------------------------------------------

def _shares_side(a: Check, b: Check) -> bool:
    if a.op != b.op or a.op not in _SYMMETRIC:
        return False
    sides_a = [(a.s, a.subject), (a.e, a.expected)]
    sides_b = {b.s, b.e}
    return any(text in sides_b and node is not None and not is_literal(node) for text, node in sides_a)


def _same_subject(a: Check, b: Check) -> bool:
    if a.op == b.op == "raises":
        return a.s == b.s or a.rs == b.rs
    return a.subject is not None and b.subject is not None and (a.s == b.s or a.rs == b.rs or a.op == b.op and _shares_side(a, b))


def _contains(outer: Check, inner: Check) -> bool:
    """True when the subject of ``inner`` is part of the subject of ``outer``."""
    return inner.subject is not None and outer.subject is not None and (inner.s in outer.s or inner.rs in outer.rs)


def _implied(a: Check, b: Check) -> bool:
    """True when candidate check ``b`` still establishes everything baseline check ``a`` did."""
    if a.op in ("truth", "exists") and b.op not in ("falsy", "vacuous") and _contains(b, a):
        return b.op not in PRESENCE or a.op == "exists" and (b.op == "truth" or b.s != a.s) or b.s == a.s and a.op == b.op
    if _same_subject(a, b):
        if b.op == "eq" and is_literal(b.expected):
            return a.op in (*_ORDER, "in", "ne", "isinstance", "falsy")
        if a.op == "approx" and b.op == "eq":
            return a.re.find(b.re) >= 0
        if a.op.startswith("call:") and b.op.startswith("call:"):
            before, after = _CALL_RANK.get(a.op[5:]), _CALL_RANK.get(b.op[5:])
            return before is not None and after is not None and after > before and (a.e == b.e or before <= 2 and a.op != "call:assert_any_call")
    return False


def _weaker(a: Check, b: Check) -> int:
    """Rank candidate ``b`` as a weaker replacement of ``a``. Zero means unrelated."""
    if a.op in PRESENCE and b.op in PRESENCE:
        return 3 if _same_subject(a, b) and a.op == "truth" and b.op == "exists" else 0
    if a.op in PRESENCE or a.op in ("raises", "raises-match", "warns", "logs", "fail"):
        return 0
    if a.op.startswith("call:") and b.op.startswith("call:"):
        return 3 if a.s == b.s else 0
    if _same_subject(a, b):
        return 3
    if b.op in (*PRESENCE, "isinstance") and (_contains(a, b) or _contains(b, a)):
        return 2
    if a.op == b.op and a.op in ("eq", "approx") and _contains(b, a) and not is_literal(a.subject):
        return 2  # one part, the length or the sorted form of the original subject
    if b.op in (*PRESENCE, "isinstance") and a.names & b.names - {"self", "cls"}:
        return 1
    return 0


def match_checks(base: list[Check], candidate: list[Check]) -> tuple[list[tuple[Check, Check]], list[tuple[str, str, Check, Check | None]]]:
    """Return retained pairs and (code, kind, before, after) for everything else."""
    left, right = list(base), list(candidate)
    kept: list[tuple[Check, Check]] = []
    changed: list[tuple[str, str, Check, Check | None]] = []

    def take(old: Check, new: Check) -> None:
        left.remove(old)
        right.remove(new)

    for attribute in ("key", "resolved_key"):
        pool: dict[tuple, list[Check]] = {}
        for new in right:
            pool.setdefault(getattr(new, attribute), []).append(new)
        for old in list(left):
            options = pool.get(getattr(old, attribute))
            if options:
                # Prefer the copy that runs under the same conditions.
                new = min(options, key=lambda n: (len(set(n.guards) - set(old.guards)),
                                                  n.swallowed is not None and old.swallowed is None))
                options.remove(new)
                take(old, new)
                kept.append((old, new))

    for old in list(left):  # same operator and subject, different expectation
        new = next((n for n in right if n.op == old.op and _same_subject(old, n)), None)
        if new is not None:
            take(old, new)
            kept.append((old, new))
            if old.op == "raises" or old.re != new.re or old.e != new.e:
                changed.append(("AG008", f"{label(old.op)} expectation changed", old, new))

    for old in list(left):  # an existing or new check that is at least as strong
        if any(_implied(old, new) for new in candidate):
            left.remove(old)

    for old in list(left):  # same comparison with a different literal input
        new = next((n for n in right if n.op == old.op and old.subject is not None and n.subject is not None
                    and old.masked == n.masked and "C(" in old.s), None)
        if new is None and old.op == "raises":
            new = next((n for n in right if n.op == "raises" and n.e == old.e and old.calls and old.calls <= n.calls), None)
            if new is not None:
                take(old, new)
                kept.append((old, new))
                continue
        if new is not None:
            take(old, new)
            kept.append((old, new))
            changed.append(("AG008", f"{label(old.op)} input changed", old, new))

    for rank in (3, 2, 1):
        for old in list(left):
            new = next((n for n in right if _weaker(old, n) == rank), None)
            if new is not None:
                take(old, new)
                kept.append((old, new))
                changed.append(("AG002", f"{label(old.op)} replaced by {label(new.op)}", old, new))

    for old in list(left):  # parts compared one by one, now compared as one whole
        new = next((n for n in right if old.op == n.op == "eq" and _contains(old, n) and n.s != old.s), None)
        if new is not None:
            left.remove(old)
            changed.append(("AG008", "equality folded into a comparison of the whole", old, new))
    changed += [("AG001", f"{label(old.op)} removed", old, None) for old in left]
    return kept, changed


def _expected_value_changed(old: Check, new: Check) -> bool:
    """The assertion text is the same but a constant or variable behind it changed."""
    for before, after, node in ((old.re, new.re, old.expected), (old.rs, new.rs, old.subject)):
        if before == after or node is None:
            continue
        value, scope = node, old.resolved
        for _ in range(4):
            found = scope.lookup(value.id) if isinstance(value, ast.Name) and scope is not None else None
            if found is None:
                break
            value, scope = found
        if value is not node and is_literal(value) and not isinstance(value, ast.Name):
            return True
    return False


def compare_checks(base: Unit, candidate: Unit, old: Facts, new: Facts, index: Index) -> list[Finding]:
    findings: list[Finding] = []
    kept, changed = match_checks(old.checks, new.checks)
    retained_helpers = old.helpers & new.helpers | {h for h in old.helpers if _helper_moved(index, h, new.helpers)}
    for code, kind, before, after in changed:
        if before.origin and before.origin in retained_helpers and (after is None or after.origin):
            continue  # the comparison of the helper itself reports this once
        findings.append(_finding(code, base, candidate, kind, before.span, after.span if after else None,
                                 f"{before.resolved_key}|{after.resolved_key if after else ''}"))
    reported = {(before, after) for _, _, before, after in changed}
    for before, after in kept:
        if (before, after) in reported or before.origin in retained_helpers and not _depends_on_call(before):
            continue
        if _expected_value_changed(before, after):
            findings.append(_finding("AG008", base, candidate, f"{label(before.op)} expectation changed through a name",
                                     before.span, after.span, f"{before.re}|{after.re}|{before.rs}|{after.rs}"))
    for before, after in kept:
        added = Counter(after.guards) - Counter(before.guards)
        if after.op != "fail" and len(after.guards) > len(before.guards) and added:
            findings.append(_finding("ASSERTION_GUARDED", base, candidate, f"{label(before.op)} now conditional",
                                     before.span, after.span, f"{before.resolved_key}|{after.guards}"))
        for (iter_a, scope_a), (iter_b, scope_b) in zip(before.loops, after.loops):
            cases_a, cases_b = elements(iter_a, scope_a), elements(iter_b, scope_b)
            if cases_a is None or dump(iter_a, scope_a) == dump(iter_b, scope_b):
                continue
            kind = "loop cases removed" if cases_b is not None else "loop cases not statically known"
            if cases_b is None or len(cases_b) < len(cases_a):
                findings.append(_finding("AG007", base, candidate, kind, before.span, after.span,
                                         dump(iter_a, scope_a) + "|" + dump(iter_b, scope_b)))
            elif Counter(dump(n, s) for n, s in cases_a) - Counter(dump(n, s) for n, s in cases_b):
                findings.append(_finding("AG008", base, candidate, "loop case changed", before.span, after.span,
                                         dump(iter_a, scope_a) + "|" + dump(iter_b, scope_b)))
    if not old.checks and old.statements and not new.statements and not base.fixture:
        findings.append(_finding("AG001", base, candidate, "exercised code removed", span(base.node), span(candidate.node), base.digest))
    return findings


def _depends_on_call(check: Check) -> bool:
    return check.surface is not None and any(
        isinstance(n, ast.Name) and n.id in check.surface.values for side in (check.subject, check.expected) if side is not None
        for n in ast.walk(side))


def _helper_moved(index: Index, helper: str, present: set[str]) -> bool:
    name = helper.rpartition("::")[2]
    return any(item.rpartition("::")[2] == name for item in present)


# Units ------------------------------------------------------------------------------------------

def compare_marks(base: Unit, candidate: Unit, before: list[Applied], after: list[Applied]) -> list[Finding]:
    known = Counter(mark.key for mark in skip_marks(before))
    findings = []
    for mark in skip_marks(after):
        if known[mark.key]:
            known[mark.key] -= 1
            continue
        own = mark.site == candidate.id
        findings.append(_finding("AG003", base if own else None, candidate if own else None,
                                 f"{mark.key.partition(':')[0]} marker added", span(base.node) if own else None, mark.span,
                                 mark.key, test=base.id if own else mark.site,
                                 file=base.module.path if own else mark.site.partition("::")[0]))
    if candidate.condition and candidate.condition != base.condition:
        findings.append(_finding("AG003", base, candidate, "test defined only under a condition", span(base.node),
                                 span(candidate.node), candidate.condition))
    return findings


def compare_parameters(base: Unit, candidate: Unit, before: list[Applied], after: list[Applied]) -> list[Finding]:
    findings = []
    remaining = parameters(after)
    for old in parameters(before):
        new = next((p for p in remaining if p.key == old.key), None) or \
            next((p for p in remaining if p.site.rpartition("::")[2] == old.site.rpartition("::")[2]), None)
        kind, code = "", "AG007"
        if new is None:
            if old.cases is None or len(old.cases) > 1:
                kind = "parameter set removed"
        else:
            remaining.remove(new)
            if old.cases is None or new.cases is None:
                if (old.cases, old.text) != (new.cases, new.text):
                    kind = "parameter cases not statically known"
            elif len(new.cases) < len(old.cases):
                kind = "parameter cases removed"
            elif Counter(old.cases) - Counter(new.cases):
                kind, code = "parameter case changed", "AG008"
            if new.skipped > old.skipped:
                findings.append(_finding("AG003", base, candidate, "skipped parameter case added", old.span, new.span,
                                         f"{old}|{new}"))
        if kind:
            findings.append(_finding(code, base, candidate, kind, old.span, new.span if new else None, f"{old}|{new}"))
    return findings


def compare_mocks(base: Unit, candidate: Unit, old: Facts, new: Facts) -> list[Finding]:
    known = Counter(m.name for m in old.mocks if m.style == "patch")
    objects = sum(m.style == "object" for m in old.mocks)
    before = old.dependencies | set(old.calls) | base.parameters
    after = new.dependencies | set(new.calls) | candidate.parameters
    vanished = {n for n in before - after if n not in ("self", "cls")}
    findings = []
    for mock in new.mocks:
        if mock.style == "patch":
            if known[mock.name]:
                known[mock.name] -= 1
                continue
            kind = "dependency patched"
        else:
            if objects:
                objects -= 1
                continue
            if not vanished:
                continue
            kind = "mock object in place of a used name"
        findings.append(_finding("AG005", base, candidate, kind, span(base.node), mock.span, mock.name + kind))
    stand_ins = {p for p in candidate.parameters - base.parameters if any(w in p.lower() for w in ("mock", "fake", "stub"))
                 and p != "mocker" and not any(m.style == "patch" for m in new.mocks)}
    if stand_ins and base.parameters - candidate.parameters:
        findings.append(_finding("AG005", base, candidate, "fixture replaced by a stand-in", span(base.node), span(candidate.node),
                                 ",".join(sorted(stand_ins))))
    return findings


def compare_handlers(base: Unit | None, candidate: Unit | None, old: Facts, new: Facts, **place) -> list[Finding]:
    known = Counter((h.label, h.names, h.checks) for h in old.handlers)
    expected = {name for c in old.checks if c.op == "raises" and c.expected is not None
                for n in ast.walk(c.expected) if (name := getattr(n, "id", getattr(n, "attr", "")))}
    findings = []
    for handler in new.handlers:
        key = (handler.label, handler.names, handler.checks)
        if known[key]:
            known[key] -= 1
            continue
        exercised = handler.calls & set(old.calls)
        if handler.checks or handler.broad and exercised or handler.names & expected:
            findings.append(_finding("AG006", base, candidate, f"{handler.label} added", span(base.node) if base else None,
                                     handler.span, f"{sorted(handler.names)}{handler.checks}", **place))
    return findings


def compare_inline_skips(base: Unit | None, candidate: Unit | None, old: Facts, new: Facts, **place) -> list[Finding]:
    known = Counter(mark.key for mark in old.skips)
    findings = []
    for mark in new.skips:
        if known[mark.key]:
            known[mark.key] -= 1
            continue
        findings.append(_finding("AG003", base, candidate, f"{mark.key.partition(':')[0]} call added",
                                 span(base.node) if base else None, mark.span, mark.key, **place))
    return findings


def compare_decorators(base: Unit, candidate: Unit, before: list[Applied], after: list[Applied]) -> list[Finding]:
    known = Counter(mark.name for mark in before)
    findings = []
    for mark in after:
        if known[mark.name]:
            known[mark.name] -= 1
            continue
        if mark.name in _BUILTIN_DECORATORS or (mark.name + ".").startswith(_KNOWN_DECORATORS):
            continue
        findings.append(_finding("DECORATOR_UNRESOLVED", base, candidate, "decorator added", span(base.node), mark.span, mark.name))
    return findings


def compare_deselection(base: Unit, candidate: Unit, before: list[Applied], after: list[Applied], names: frozenset[str]) -> list[Finding]:
    """A new marker that the configured selection expression mentions can deselect the test."""
    added = {m.last for m in after if m.name.startswith("pytest.mark.")} ^ {m.last for m in before if m.name.startswith("pytest.mark.")}
    if not added & names:
        return []
    return [_finding("AG010", base, candidate, "marker named by the selection expression changed", span(base.node),
                     span(candidate.node), ",".join(sorted(added & names)))]


def compare_units(old_index: Index, new_index: Index, base: Unit, candidate: Unit, is_test: bool,
                  selection: frozenset[str] = frozenset()) -> list[Finding]:
    before, after = applied(old_index, base), applied(new_index, candidate)
    findings = compare_marks(base, candidate, before, after)
    findings += compare_parameters(base, candidate, before, after)
    if is_test:
        findings += compare_decorators(base, candidate, before, after)
        findings += compare_deselection(base, candidate, before, after, selection)
    if base.inherited or candidate.inherited:
        return findings  # the defining function is compared once, on its own
    old, new = facts_for(old_index, base), facts_for(new_index, candidate)
    findings += compare_checks(base, candidate, old, new, new_index)
    findings += compare_inline_skips(base, candidate, old, new)
    findings += compare_mocks(base, candidate, old, new)
    findings += compare_handlers(base, candidate, old, new)
    if base.fixture is not None and not findings and base.digest != candidate.digest:
        findings.append(_finding("FIXTURE_CHANGED", base, candidate, "fixture changed", span(base.node), span(candidate.node), base.digest))
    return findings


def removed_helper(index: Index, unit: Unit) -> list[Finding]:
    """A helper that runs without being called takes its checks with it."""
    if unit.fixture is not None and not unit.implicit:
        return [_finding("FIXTURE_CHANGED", unit, None, "fixture removed", span(unit.node), None, unit.digest)]
    if not unit.implicit:
        return []
    return [_finding("AG001", unit, None, f"{label(c.op)} removed", c.span, None, str(c.resolved_key))
            for c in facts_for(index, unit).checks]


def added_fixture(index: Index, unit: Unit, overrides: bool) -> list[Finding]:
    if unit.fixture is None or not (unit.autouse or overrides):
        return []
    facts = facts_for(index, unit)
    kind = "automatic fixture added" if unit.autouse else "fixture override added"
    if facts.skips:
        return [_finding("AG003", None, unit, "skip call added in a fixture", None, m.span, m.key) for m in facts.skips]
    if facts.mocks:
        return [_finding("AG005", None, unit, "dependency patched in a fixture", None, m.span, m.name) for m in facts.mocks]
    return [_finding("FIXTURE_CHANGED", None, unit, kind, None, span(unit.node), unit.digest)]


def compare_modules(old_index: Index, new_index: Index, base: Module | None, candidate: Module, shared: bool,
                    mentioned) -> list[Finding]:
    """Compare import-time behavior and shared constants."""
    old = module_facts(old_index, base) if base is not None else Facts()
    new = module_facts(new_index, candidate)
    place = {"file": candidate.path, "test": candidate.path}
    findings = compare_inline_skips(None, None, old, new, **place)
    findings += compare_handlers(None, None, old, new, **place)
    if base is None or not shared:
        return findings
    for name, (before, _) in base.scope.values.items():
        after = candidate.scope.values.get(name)
        if after is None or dump(before, base.scope) == dump(after[0], candidate.scope):
            continue
        where = (before.lineno, before.end_lineno or before.lineno), (after[0].lineno, after[0].end_lineno or after[0].lineno)
        material = f"{name}|{dump(before, base.scope)}|{dump(after[0], candidate.scope)}"
        marks_a = {m.key for m in skip_marks(_named_marks(base, before))}
        marks_b = {m.key for m in skip_marks(_named_marks(candidate, after[0]))}
        if marks_b - marks_a:
            findings.append(_finding("AG003", None, None, "shared marker broadened", *where, material, **place))
        elif is_literal(before) and mentioned(name):
            cases_a, cases_b = elements(before, base.scope), elements(after[0], candidate.scope)
            listed = isinstance(before, (ast.List, ast.Tuple, ast.Set, ast.Dict)) and cases_a is not None
            fewer = listed and (cases_b is None or len(cases_b) < len(cases_a))
            findings.append(_finding("AG007" if fewer else "AG008", None, None,
                                     "shared cases removed" if fewer else "shared constant changed", *where, material, **place))
    return findings


def _named_marks(module: Module, node) -> list[Applied]:
    return [Applied(name, call, origin, (node.lineno, node.end_lineno or node.lineno), module.path)
            for name, call, _, origin in expand_marks(module, node, module.scope)]


def removed_test(unit: Unit) -> Finding:
    where = span(unit.owner.node) if unit.inherited and unit.owner is not None else span(unit.node)
    return _finding("AG004", unit, None, "test removed", where, None, unit.digest)


def ambiguous_move(unit: Unit) -> Finding:
    return _finding("AMBIGUOUS_MOVE", unit, None, "several identical candidates", span(unit.node), None, unit.digest)
