"""Compare matched tests and apply the rule catalog (AG-03).

A finding describes an observable change. It never states why somebody made it.
"""

from __future__ import annotations

import ast
import builtins
import re
from collections import Counter
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from math import prod

from .assertions import (
    ASSERTION_METHODS,
    PRESENCE,
    Applied,
    Check,
    Facts,
    Mark,
    applied,
    elements,
    expand_marks,
    facts_for,
    is_literal,
    label,
    mock_target,
    module_facts,
    parameters,
    skip_marks,
)
from .conditions import applies
from .evidence import check_id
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

_BLOCK_CHECKS = ("raises", "warns", "logs")
_EXACT = frozenset({"eq", "is", "unordered", "approx", "raises", "raises-match", "warns", "logs"})
_TRANSPARENT = frozenset({"len", "str", "list", "sorted", "getattr", "set", "type", "repr", "tuple", "dict", "int", "bool", "any", "all", "next",
                          "iter", "sum", "min", "max", "bytes", "float", "abs", "isinstance", "hasattr", "frozenset", "round"})


_IDENTIFIER = re.compile(r"(?<=\bN\()[^()]*(?=\))|(?<=,)\w+(?=\))")  # in the text that ``dump`` returns


def _strength(op: str) -> int:
    return 3 if op in _EXACT or op.startswith("call:") else 1 if op in PRESENCE else 2


def _leaf(node, scope, depth: int = 0) -> str:
    """The attribute or function that finally produces a value."""
    while isinstance(node, (ast.Await, ast.Subscript, ast.Starred)):
        node = node.value
    if isinstance(node, ast.Call):
        if getattr(node.func, "id", "") in _TRANSPARENT:
            return _leaf(node.args[0], scope, depth) if node.args else ""
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr.strip("_")
    if isinstance(node, ast.Name):
        found = scope.lookup(node.id) if scope is not None and depth < 3 else None
        return _leaf(found[0], found[1], depth + 1) if found is not None else node.id.strip("_")
    return ""


def _leaves(check: Check) -> set[str]:
    sides = [side for side in (check.subject, check.expected) if side is not None and not is_literal(side)]
    return {_leaf(side, scope) for side in sides for scope in (None, check.resolved)} - {""}


def _parts(*sides) -> set[str]:
    """Names, attributes and texts that expressions mention."""
    found = set()
    for side in sides:
        for item in ast.walk(side) if side is not None else ():
            text = getattr(item, "attr", getattr(item, "id", None)) or (item.value if isinstance(item, ast.Constant) else None)
            if isinstance(text, str) and text not in _TRANSPARENT:
                found.add(text.strip("_"))
    return found


def _akin(a: str, b: str) -> bool:
    """True for names such as ``merge_context`` and ``merge_contexts``."""
    if min(len(a), len(b)) < 6:
        return False
    words, others = set(a.lower().split("_")), set(b.lower().split("_"))
    return 5 * len(words & others) >= 3 * len(words | others) or SequenceMatcher(None, a, b).ratio() >= 0.85


def _message_text(old: Check, new: Check) -> bool:
    """True when ``assert text in str(error)`` became ``pytest.raises(..., match=text)``."""
    if old.op != "in" or new.op != "raises-match" or old.rs != new.re or len(new.guards) > len(old.guards):
        return False
    node = old.expected
    if not isinstance(node, ast.Call) or getattr(node.func, "id", "") != "str" or len(node.args) != 1:
        return False
    error = node.args[0]
    return isinstance(error.value if isinstance(error, ast.Attribute) and error.attr == "value" else error, ast.Name)


def _rewritten(old: Check, new: Check) -> bool:
    """True when ``new`` is at least as strict and clearly about the same thing, although it is not the same check."""
    if old.op == "fail" or _strength(new.op) < _strength(old.op) or (old.op in _BLOCK_CHECKS or new.op in _BLOCK_CHECKS) and old.op != new.op:
        return False
    if len(new.guards) > len(old.guards) or new.swallowed and not old.swallowed:
        return False
    before, after = _parts(old.subject, old.expected), _parts(new.subject, new.expected)
    if old.op in _BLOCK_CHECKS:
        return _leaf(old.expected, None) == _leaf(new.expected, None) and bool((before & after) - _parts(old.expected))
    if old.subject is None or new.subject is None:
        return False
    if old.op == new.op == "raises-match" and old.re == new.re:
        return True  # the same message of another exception type
    if new.op == "raises-match" and old.op != "raises-match":
        return old.op == "eq" and old.re == new.re  # the text of the caught exception
    if _leaves(old) & _leaves(new):
        return True
    if (old.re == new.re or old.e == new.e) and any(_akin(a, b) for a in _leaves(old) for b in _leaves(new)):
        return True
    shared = (_mentioned(old) & _mentioned(new)) - {"self", "cls"}
    if old.op == new.op and shared and _shape(old) == _shape(new):
        return True  # only names differ
    return bool(shared) and (old.re == new.re or 10 * len(before & after) >= 7 * len(before))


def _shape(check: Check) -> tuple[str, str]:
    return _IDENTIFIER.sub("", check.s), _IDENTIFIER.sub("", check.e)


def _mentioned(check: Check) -> set[str]:
    found = [_origins(check), _origins(replace(check, subject=check.expected))] if check.expected is not None else [_origins(check)]
    return {name for calls, roots in found for name in calls | roots if name not in _TRANSPARENT and not hasattr(builtins, name)}


def _enumerated(old: Check, new: Check) -> bool:
    """True when ``new`` lists the whole content of a container that ``old`` looked into."""
    if new.op != "eq" or not isinstance(new.expected, (ast.List, ast.Tuple, ast.Set, ast.Dict)) or not is_literal(new.expected):
        return False
    whole = new.subject
    if isinstance(whole, ast.Call) and not whole.args and getattr(whole.func, "attr", "") == "keys":
        whole = whole.func.value
    elif isinstance(whole, ast.Call) and getattr(whole.func, "id", "") in ("list", "set", "sorted", "tuple", "dict") and len(whole.args) == 1:
        whole = whole.args[0]
    text = dump(whole, new.surface)
    items = {dump(item) for item in (new.expected.keys if isinstance(new.expected, ast.Dict) else new.expected.elts)}
    if old.op in ("in", "notin"):
        return old.e == text and is_literal(old.subject) and (old.s in items) == (old.op == "in")
    counted = old.subject.args[0] if isinstance(old.subject, ast.Call) and getattr(old.subject.func, "id", "") == "len" and old.subject.args else None
    return old.op == "eq" and counted is not None and dump(counted, old.surface) == text and _number(old.expected) == len(items)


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
    """True when the subject of ``inner`` is part of the subject of ``outer``. A constant is part of too much to mean anything."""
    return inner.subject is not None and not inner.rs.startswith("C(") and outer.subject is not None and (inner.s in outer.s or inner.rs in outer.rs)


def _number(node) -> float | None:
    """The value of a numeric literal, also inside approx(), Decimal() or a tuple with a tolerance."""
    while isinstance(node, (ast.Call, ast.Tuple)):
        parts = node.args if isinstance(node, ast.Call) else node.elts
        node = parts[0] if parts else None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = _number(node.operand)
        return -value if value is not None else None
    try:
        return float(node.value) if isinstance(node, ast.Constant) and not isinstance(node.value, bool) else None
    except (TypeError, ValueError):
        return None


def _same_source(a: Check, b: Check) -> bool:
    if a.op != b.op or a.op not in ("eq", "approx", *_ORDER) or a.re != b.re or not isinstance(a.expected, ast.expr):
        return False
    (calls, roots), (new_calls, new_roots) = _origins(a), _origins(b)
    return bool(calls) and calls <= new_calls and roots == new_roots


def _implied(a: Check, b: Check) -> bool:
    """True when candidate check ``b`` still establishes everything baseline check ``a`` did."""
    if _enumerated(a, b):
        return True
    if a.op == "isinstance" and b.op == "raises" and a.guards and a.guards[-1].startswith("except "):
        return a.re == b.re  # the type of the caught exception
    if a.op in ("truth", "exists") and b.op not in ("falsy", "vacuous") and _contains(b, a):
        return b.op not in PRESENCE or a.op == "exists" and (b.op == "truth" or b.s != a.s) or b.s == a.s and a.op == b.op
    if _same_subject(a, b):
        if a.op == "approx" and b.op == "eq":
            return a.re.find(b.re) >= 0 or _number(b.expected) is not None and _number(a.expected) == _number(b.expected)
        if b.op == "eq" and is_literal(b.expected):
            return a.op in (*_ORDER, "in", "ne", "isinstance", "falsy")
        if a.op.startswith("call:") and b.op.startswith("call:"):
            before, after = _CALL_RANK.get(a.op[5:]), _CALL_RANK.get(b.op[5:])
            return before is not None and after is not None and after > before and (a.e == b.e or before <= 2 and a.op != "call:assert_any_call")
    return False


def _entry(check: Check) -> tuple[str, str] | None:
    """The container and the constant key when the subject is one element of a container."""
    node = check.subject
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
        return dump(node.value, check.surface), dump(node.slice)
    return None


def _folded(old: Check, new: Check) -> bool:
    """True when a literal dictionary expects the same value under the same key."""
    entry = _entry(old)
    if entry is None or old.op != "eq" or new.op != "eq" or entry[0] != new.s or not isinstance(new.expected, ast.Dict):
        return False
    values = [value for key, value in zip(new.expected.keys, new.expected.values) if key is None or dump(key) == entry[1]]
    # The last value wins, and a spread can replace any key.
    return bool(values) and None not in new.expected.keys and dump(values[-1], new.surface) == old.e


def _weaker(a: Check, b: Check) -> int:
    """Rank candidate ``b`` as a weaker replacement of ``a``. Zero means unrelated."""
    if a.op in PRESENCE and b.op in PRESENCE:
        return 3 if _same_subject(a, b) and a.op == "truth" and b.op == "exists" else 0
    if a.op in PRESENCE or a.op in ("raises", "raises-match", "warns", "logs", "fail"):
        return 0
    if a.op.startswith("call:") and b.op.startswith("call:"):
        return 3 if a.s == b.s else 0
    if a.op in ("eq", "is", "unordered") and b.op == "in" and a.subject is not None and (b.e == a.s or b.re == a.rs):
        return 3  # the whole value was checked, now only one element
    if b.op == "in" and _entry(a) == (b.e, b.s):
        return 3  # the value under a key was checked, now only the key
    if _same_subject(a, b):
        return 3
    counted = b.subject.args[0] if isinstance(b.subject, ast.Call) and getattr(b.subject.func, "id", "") == "len" and b.subject.args else None
    if counted is not None and a.subject is not None and dump(counted, b.resolved) in a.rs:
        return 2  # the elements were checked, now only their number
    if b.op in (*PRESENCE, "isinstance") and (_contains(a, b) or _contains(b, a)):
        return 2
    if a.op == b.op and a.op in ("eq", "approx") and _contains(b, a) and not is_literal(a.subject):
        return 2  # one part, the length or the sorted form of the original subject
    if b.op in (*PRESENCE, "isinstance") and a.names & b.names - {"self", "cls"}:
        return 1
    return 0


def match_checks(base: list[Check], candidate: list[Check], cases: int | dict[int, int] = 1,
                 used: Counter | None = None) -> tuple[list[tuple[Check, Check]], list[tuple[str, str, Check, Check | None]]]:
    """Return retained pairs and (code, kind, before, after) for everything else.

    ``cases`` is how often the candidate test now runs with different parameters, or how many checks each
    candidate check can stand for by its identity. ``used`` counts how many each one stood for.
    """
    used = Counter() if used is None else used
    left, right = list(base), list(candidate)
    kept: list[tuple[Check, Check]] = []
    changed: list[tuple[str, str, Check, Check | None]] = []

    def take(old: Check, new: Check) -> None:
        left.remove(old)
        right.remove(new)
        used[id(new)] += 1

    # A variable that is assigned repeatedly makes different checks look alike, so equal values go first.
    followed = any(c.resolved is not None and c.surface is None and c.resolved is not base[0].resolved for c in base)
    for attribute in ("resolved_key", "key") if followed else ("key", "resolved_key"):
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

    if any(check.op == "raises" for check in base):
        for old in list(left):
            new = next((n for n in right if _message_text(old, n)), None)
            if new is not None:  # one for one, because two blocks can expect the same text
                take(old, new)
                kept.append((old, new))

    for old in list(left):  # entries compared one by one, now inside one literal dictionary
        new = next((n for n in candidate if _folded(old, n)), None)
        if new is not None:
            left.remove(old)
            used[id(new)] += 1

    for old in list(left):  # same operator and subject, different expectation
        new = next((n for n in right if n.op == old.op and _same_subject(old, n)), None)
        if new is not None:
            take(old, new)
            kept.append((old, new))
            if old.op == "raises" or old.re != new.re or old.e != new.e:
                changed.append(("AG008", f"{label(old.op)} expectation changed", old, new))

    for old in list(left):  # an existing or new check that is at least as strong
        new = next((n for n in candidate if _implied(old, n)), None)
        if new is not None:
            left.remove(old)
            used[id(new)] += 1

    for old in list(left):  # same comparison with a different literal input
        new = next((n for n in right if n.op == old.op and old.subject is not None and n.subject is not None
                    and old.masked == n.masked and "C(" in old.s), None)
        if new is None and old.op in ("raises", "warns"):
            new = next((n for n in right if n.op == old.op and n.e == old.e and old.calls and old.calls <= n.calls), None)
            if new is not None:
                take(old, new)
                kept.append((old, new))
                continue
        if new is not None:
            take(old, new)
            kept.append((old, new))
            changed.append(("AG008", f"{label(old.op)} input changed", old, new))

    for old in list(left):  # the same check on another local variable, or on a renamed one
        new = next((n for n in right if old.loose and n.loose == old.loose), None)
        if new is not None:
            take(old, new)
            kept.append((old, new))
            changed.append(("AG008", f"{label(old.op)} on another variable", old, new))

    for rank in (3, 2, 1):
        for old in list(left):
            new = next((n for n in right if _weaker(old, n) == rank), None)
            if new is not None:
                take(old, new)
                kept.append((old, new))
                changed.append(("AG002", f"{label(old.op)} replaced by {label(new.op)}", old, new))

    for old in list(left):  # the same expectation for another part of the same result
        new = next((n for n in right if _same_source(old, n)), None)
        if new is not None:
            take(old, new)
            kept.append((old, new))
            changed.append(("AG008", f"{label(old.op)} on another part of the result", old, new))

    for old in list(left):  # parts compared one by one, now compared as one whole
        new = next((n for n in right if old.op == n.op == "eq" and _contains(old, n) and n.s != old.s), None)
        if new is not None:
            left.remove(old)
            used[id(new)] += 1
            changed.append(("AG008", "equality folded into a comparison of the whole", old, new))
    for old in list(left):  # one check out, one of the same strictness about the same thing in
        new = next((n for n in right if _rewritten(old, n)), None)
        if new is not None:
            take(old, new)
            kept.append((old, new))
            if new.op == "raises-match" and old.op != "raises-match":
                changed.append(("AG002", f"{label(old.op)} replaced by {label(new.op)}", old, new))
            else:
                changed.append(("AG008", f"{label(old.op)} rewritten", old, new))
    room = {id(n): (cases if isinstance(cases, int) else cases[id(n)]) - 1 for n in candidate}
    for old in list(left):  # repeated checks, now one check for several parameter cases
        new = next((n for n in candidate if room[id(n)] > 0 and _rewritten(old, n)), None)
        if new is not None:
            room[id(new)] -= 1
            left.remove(old)
            used[id(new)] += 1
            changed.append(("AG008", f"{label(old.op)} folded into parameter cases", old, new))
    changed += [("AG001", f"{label(old.op)} removed", old, None) for old in left]
    return kept, changed


def _expected_value_changed(old: Check, new: Check) -> bool:
    """The assertion text is the same but a constant or variable behind it changed."""
    for attribute, node in (("re", old.expected), ("rs", old.subject)):
        value, scope = node, old.resolved
        for _ in range(4):
            found = scope.lookup(value.id) if isinstance(value, ast.Name) and scope is not None else None
            if found is None:
                break
            value, scope = found
        if value is not node and not isinstance(value, ast.Name) and is_literal(value) and getattr(old, attribute) != getattr(new, attribute):
            return True
    return False


@dataclass
class Trial:
    """Compare a missing test with a possible counterpart that may also have to stand for others."""

    room: list[int]  # how many missing checks each check of the counterpart can still stand for
    total: int = 0
    lost: int = 0  # missing checks without a replacement of the same strictness

    def open(self, facts: Facts) -> Facts:
        self.left = {id(c): room for c, room in zip(facts.checks, self.room, strict=True)}
        self.checks = facts.checks
        return replace(facts, checks=[c for c, room in zip(facts.checks, self.room) if room > 0])

    def close(self, used: Counter, changed: list, total: int, runs: int) -> None:
        taken: dict[tuple, int] = {}  # copies of one check do not stand for the checks of several tests
        for check in self.checks:
            taken[check.resolved_key] = max(taken.get(check.resolved_key, 0), used[id(check)])
        self.room = [max(0, self.left[id(check)] - taken[check.resolved_key] * runs) for check in self.checks]
        self.total, self.lost = total, sum(code in ("AG001", "AG002") for code, *_ in changed)


def room_for_others(old_index: Index, new_index: Index, base: Unit | None, candidate: Unit) -> list[int]:
    """How many checks of missing tests each check of a new or changed test can stand for."""
    checks = facts_for(new_index, candidate).checks
    after = _runs(applied(new_index, candidate))
    used: Counter = Counter()
    if base is not None:
        marks = applied(old_index, base)
        match_checks(facts_for(old_index, base).checks, checks, max(1, after // _runs(marks)), used)
        used = Counter({key: number * _runs(marks) for key, number in used.items()})
    return [max(0, after - used[id(check)]) for check in checks]


def compare_checks(base: Unit, candidate: Unit, old: Facts, new: Facts, index: Index, cases: int | dict[int, int] = 1,
                   used: Counter | None = None) -> tuple[list[Finding], list[tuple[Check, Check]], list]:
    """Return findings, the retained pairs and everything that ``match_checks`` found changed."""
    findings: list[Finding] = []
    kept, changed = match_checks(old.checks, new.checks, cases, used)
    retained_helpers = old.helpers & new.helpers | {h for h in old.helpers if _helper_moved(index, h, new.helpers)}
    for code, kind, before, after in changed:
        if before.origin and before.origin in retained_helpers and (after is None or after.origin):
            continue  # the comparison of the helper itself reports this once
        findings.append(_finding(code, base, candidate, kind, before.span, after.span if after else None,
                                 f"{before.resolved_key}|{after.resolved_key if after else ''}"))
        findings[-1].lost = check_id(before), None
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
        extra = after.loops[len(before.loops):]
        if any(not elements(node, scope) for node, scope in extra):
            findings.append(_finding("ASSERTION_GUARDED", base, candidate, f"{label(before.op)} now inside a loop", before.span, after.span,
                                     f"{before.resolved_key}|{[dump(*loop) for loop in extra]}"))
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
    return findings, kept, changed


def _origins(check: Check) -> tuple[set[str], set[str]]:
    """Names called for the subject and names it finally depends on, seen through local variables."""
    calls: set[str] = set()
    roots: set[str] = set()
    pending, steps = [(check.subject, check.resolved)], 0
    while pending and steps < 200:
        node, scope = pending.pop()
        steps += 1
        for item in ast.walk(node) if node is not None else ():
            if isinstance(item, ast.Call):
                calls.add(getattr(item.func, "attr", getattr(item.func, "id", "")))
            elif isinstance(item, ast.Name):
                found = scope.lookup(item.id) if scope is not None else None
                if found is not None:
                    pending.append(found)
                elif not item.id.startswith("#"):
                    roots.add(item.id)
    return calls, roots


def _compare_inputs(base: Unit, candidate: Unit, kept: list[tuple[Check, Check]], new: Facts, index: Index) -> list[Finding]:
    """The assertion text is the same, but the checked value is produced by something else."""
    for before, after in kept:
        if before.origin or after.origin or before.s != after.s or before.rs == after.rs or before.op == "raises":
            continue
        (old_calls, old_roots), (_, new_roots) = _origins(before), _origins(after)
        if new_roots & candidate.parameters - old_roots or new_roots & {"self", "cls"} - old_roots:
            continue  # the value now comes from a fixture, which is compared on its own
        renamed = _renamed_helpers(base.home, candidate.home, old_roots - new_roots, new_roots - old_roots)
        if renamed and after.resolved is not None and dump(after.subject, after.resolved.with_values(renamed)) == before.rs:
            continue
        used = {name for name in old_roots if base.home.index.external(base.home, name)}
        if not used:
            continue
        if not used & new_roots and not old_calls & set(new.calls) and all(_own(index, candidate, name) for name in new_roots):
            return [_finding("AG005", base, candidate, "checked value prepared by the test", before.span, after.span, f"{before.rs}|{after.rs}")]
        return [_finding("AG008", base, candidate, "input of the checked value changed", before.span, after.span, f"{before.rs}|{after.rs}")]
    return []


def _renamed_helpers(base: Module, candidate: Module, old: set[str], new: set[str]) -> dict:
    """Helpers of the file that only changed their name, as values for a scope."""
    known = {base.units[name].structure: name for name in sorted(old) if name in base.units}
    return {name: (ast.Name(known[candidate.units[name].structure], ast.Load()), None) for name in sorted(new)
            if name in candidate.units and candidate.units[name].structure in known}


def _own(index: Index, unit: Unit, name: str) -> bool:
    """True for builtins, the standard library and anything the suite defines."""
    module = unit.home
    if name in module.imports:
        return not index.external(module, name)
    return name in module.units or name in module.classes or name in module.assigned or hasattr(builtins, name)


def _depends_on_call(check: Check) -> bool:
    return check.surface is not None and any(
        isinstance(n, ast.Name) and n.id in check.surface.values for side in (check.subject, check.expected) if side is not None
        for n in ast.walk(side))


def _helper_moved(index: Index, helper: str, present: set[str]) -> bool:
    name = helper.rpartition("::")[2]
    return any(item.rpartition("::")[2] == name for item in present)


# Units ------------------------------------------------------------------------------------------

def _new_marks(before: list[Mark], after: list[Mark]) -> list[tuple[Mark, bool]]:
    """Return marks without a counterpart, and whether each only replaces the condition of an existing one."""
    known = Counter(mark.key for mark in before)
    added = []
    for mark in after:
        if known[mark.key]:
            known[mark.key] -= 1
        else:
            added.append(mark)
    spare = []
    for mark in before:
        if known[mark.key]:
            known[mark.key] -= 1
            spare.append(mark)
    result = []
    for mark in added:
        same = [m for m in spare if m.condition is not None and mark.condition is not None and
                m.key.startswith("xfail:") == mark.key.startswith("xfail:") and m.options == mark.options]
        if not same:
            result.append((mark, False))
            continue
        spare.remove(same[0])
        old, new = applies(*same[0].condition), applies(*mark.condition)
        if old is None or new is None:
            result.append((mark, True))
        elif not new <= old:  # it now also applies to other environments
            result.append((mark, False))
    return result


def compare_marks(base: Unit, candidate: Unit, before: list[Applied], after: list[Applied], is_test: bool = True) -> list[Finding]:
    findings = []
    for mark, replaced in _new_marks(skip_marks(before), skip_marks(after)):
        own = mark.site == candidate.id
        kind = mark.key.partition(":")[0]
        findings.append(_finding("SKIP_CHANGED" if replaced else "AG003", base if own else None, candidate if own else None,
                                 f"{kind} condition replaced" if replaced else f"{kind} marker added", span(base.node) if own else None, mark.span,
                                 mark.key, test=base.id if own else mark.site,
                                 file=base.module.path if own else mark.site.partition("::")[0]))
    # A helper that is missing under some condition fails loudly when it is called.
    if candidate.condition and candidate.condition != base.condition and (is_test or candidate.implicit):
        findings.append(_finding("AG003", base, candidate, "test defined only under a condition", span(base.node),
                                 span(candidate.node), candidate.condition))
    return findings


def compare_parameters(base: Unit, candidate: Unit, before: list[Applied], after: list[Applied]) -> list[Finding]:
    findings = []
    remaining = parameters(after)
    for old in parameters(before):
        new = next((p for p in remaining if p.key == old.key), None) or \
            next((p for p in remaining if p.site.rpartition("::")[2] == old.site.rpartition("::")[2] or
                  (old.site, p.site) == (base.id, candidate.id)), None)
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


def _case_names(marks: list[Applied]) -> list[list[str]]:
    return [p.key.split(",") for p in parameters(marks)]


def _gained_cases(before: list[Applied], after: list[Applied]) -> int:
    return max(1, _runs(after) // _runs(before))


def _runs(marks: list[Applied]) -> int:
    return max(1, prod(len(set(p.cases)) - p.skipped if p.cases is not None else 1 for p in parameters(marks)))


def _renamed_parameters(old_index: Index, new_index: Index, base: Unit, candidate: Unit,
                        before: list[Applied], after: list[Applied]) -> tuple[tuple[str, str], ...]:
    """Pairs of (new, old) for parameters that only changed their name."""
    lost, gained = base.parameters - candidate.parameters, candidate.parameters - base.parameters
    pairs: dict[str, str] = {}
    old_cases, new_cases = _case_names(before), _case_names(after)
    for old, new in zip(old_cases, new_cases):
        if len(old) == len(new) and len(old_cases) == len(new_cases):
            pairs.update({b: a for a, b in zip(old, new) if a in lost and b in gained})
    cases = {name for names in (*old_cases, *new_cases) for name in names}
    known = {name: old_index.fixture(base, name) for name in sorted(lost - cases)}
    for name in sorted(gained - cases):
        fixture = new_index.fixture(candidate, name)
        same = [o for o, f in known.items() if f is not None and fixture is not None and f.structure == fixture.structure]
        if len(same) == 1:
            pairs[name] = same[0]
    return tuple(sorted(pairs.items())) if len(set(pairs.values())) == len(pairs) else ()


def _requested(index: Index, unit: Unit, marks: list[Applied]) -> dict[str, Applied | None]:
    """Fixtures a test asks for, directly or through ``usefixtures``."""
    names: dict[str, Applied | None] = dict.fromkeys(unit.parameters)
    for mark in marks:
        if mark.last == "usefixtures" and mark.call is not None:
            names.update({a.value: mark for a in mark.call.args if isinstance(a, ast.Constant) and isinstance(a.value, str)})
    return names


def _with_dependencies(index: Index, unit: Unit, name: str) -> list[Unit]:
    found: list[Unit] = []
    pending = [(unit, name)]
    while pending and len(found) < 50:
        user, wanted = pending.pop()
        fixture = index.fixture(user, wanted)
        if fixture is not None and fixture not in found:
            found.append(fixture)
            pending += [(fixture, parameter) for parameter in sorted(fixture.parameters)]
    return found


def compare_requests(old_index: Index, new_index: Index, base: Unit, candidate: Unit, before: list[Applied], after: list[Applied]) -> list[Finding]:
    """An unchanged fixture can skip, patch or check, so asking for it or not matters."""
    old, new = _requested(old_index, base, before), _requested(new_index, candidate, after)
    findings = []
    for name in new.keys() - old.keys():
        mark = new[name]
        own = mark is None or mark.site == candidate.id
        place = {} if own else {"test": mark.site, "file": mark.site.partition("::")[0]}
        where = mark.span if mark is not None else span(candidate.node)
        used = [facts_for(new_index, fixture) for fixture in _with_dependencies(new_index, candidate, name)]
        for code, kind, found in (("AG003", "skipping fixture requested", any(f.skips for f in used)),
                                  ("AG005", "patching fixture requested", any(m.style == "patch" for f in used for m in f.mocks))):
            if found:
                findings.append(_finding(code, base if own else None, candidate if own else None, kind, span(base.node) if own else None,
                                         where, name, **place))
    for name in old.keys() - new.keys():
        for fixture in _with_dependencies(old_index, base, name)[:1]:
            if facts_for(old_index, fixture).checks and not fixture.autouse:
                findings.append(_finding("AG001", base, candidate, "checking fixture no longer requested", span(base.node), span(candidate.node),
                                         name))
    return findings


def compare_class_patches(base: Unit, candidate: Unit, before: list[Applied], after: list[Applied]) -> list[Finding]:
    def patches(marks: list[Applied], unit: Unit) -> list[tuple[str, Applied]]:
        found = [(mock_target(m.name, m.call), m) for m in marks if m.call is not None and m.site != unit.id]
        return [(target[0], m) for target, m in found if target is not None]
    known = Counter(name for name, _ in patches(before, base))
    findings = []
    for name, mark in patches(after, candidate):
        if known[name]:
            known[name] -= 1
            continue
        findings.append(_finding("AG005", None, None, "dependency patched for a class", None, mark.span, name,
                                 test=mark.site, file=mark.site.partition("::")[0]))
    return findings


def _lacks_runner(index: Index, unit: Unit, marks: list[Applied]) -> bool:
    """Without a plugin nothing awaits a coroutine test, and its assertions never run."""
    if not isinstance(unit.node, ast.AsyncFunctionDef) or any(m.last in ("asyncio", "anyio", "trio", "tornado", "gen_test") for m in marks):
        return False
    cls = unit.owner or unit.cls
    return cls is None or not any(name.endswith("IsolatedAsyncioTestCase") for name in index.ancestry(cls)[1])


def compare_deselection(base: Unit, candidate: Unit, before: list[Applied], after: list[Applied], names: frozenset[str]) -> list[Finding]:
    """A new marker that the configured selection expression mentions can deselect the test."""
    added = {m.last for m in after if m.name.startswith("pytest.mark.")} ^ {m.last for m in before if m.name.startswith("pytest.mark.")}
    if not added & names:
        return []
    return [_finding("AG010", base, candidate, "marker named by the selection expression changed", span(base.node),
                     span(candidate.node), ",".join(sorted(added & names)))]


def compare_units(old_index: Index, new_index: Index, base: Unit, candidate: Unit, is_test: bool,
                  selection: frozenset[str] = frozenset(), trial: Trial | None = None) -> list[Finding]:
    before, after = applied(old_index, base), applied(new_index, candidate)
    findings = compare_marks(base, candidate, before, after, is_test)
    findings += compare_parameters(base, candidate, before, after)
    if is_test:
        findings += compare_decorators(base, candidate, before, after)
        findings += compare_deselection(base, candidate, before, after, selection)
        findings += compare_class_patches(base, candidate, before, after)
        if _lacks_runner(new_index, candidate, after) and not _lacks_runner(old_index, base, before):
            findings.append(_finding("ASSERTION_GUARDED", base, candidate, "coroutine without a visible runner", span(base.node),
                                     span(candidate.node)))
    findings += compare_requests(old_index, new_index, base, candidate, before, after)
    if (base.inherited or candidate.inherited) and base.defined == candidate.defined:
        return findings  # the defining function is compared once, on its own
    renamed = _renamed_parameters(old_index, new_index, base, candidate, before, after) if base.parameters != candidate.parameters else ()
    if not renamed and base.scope.order != candidate.scope.order and base.structure == candidate.structure:
        # The functions are equal except for the names of local variables.
        renamed = tuple((new, old) for new, old in zip(candidate.locals, base.locals) if new != old)
    old, new = facts_for(old_index, base), facts_for(new_index, candidate, renamed)
    if is_test and candidate.generator:
        new = replace(new, checks=[])  # pytest never runs the body of a generator test
        old = replace(old, checks=[]) if base.generator else old
    used: Counter = Counter()
    cases: int | dict[int, int] = _gained_cases(before, after)
    if trial is not None:
        new = trial.open(new)
        cases = trial.left
    changes, kept, changed = compare_checks(base, candidate, old, new, new_index, cases, used)
    if trial is not None:
        trial.close(used, changed, len(old.checks), _runs(before))
    findings += changes
    findings += compare_inline_skips(base, candidate, old, new)
    findings += compare_mocks(base, candidate, old, new)
    if not any(f.code in ("AG005", "AG007", "AG008") for f in findings):  # one finding explains a changed input
        findings += _compare_inputs(base, candidate, kept, new, new_index)
    findings += compare_handlers(base, candidate, old, new)
    if base.fixture is not None and not findings and base.structure != candidate.structure:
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
    if not unit.implicit and (unit.fixture is None or not overrides):
        return []
    facts = facts_for(index, unit)
    kind = "automatic fixture added" if unit.autouse else "fixture override added"
    if facts.skips:
        return [_finding("AG003", None, unit, "skip call added in a fixture", None, m.span, m.key) for m in facts.skips]
    if facts.mocks:
        return [_finding("AG005", None, unit, "dependency patched in a fixture", None, m.span, m.name) for m in facts.mocks]
    return [_finding("FIXTURE_CHANGED", None, unit, kind, None, span(unit.node), unit.digest)] if unit.fixture is not None else []


def replaced_assertions(index: Index, base: Module, candidate: Module) -> list[Finding]:
    """A class can redefine ``assertEqual`` so that unchanged tests check nothing."""
    findings = []
    for qual, cls in candidate.classes.items():
        known = base.classes.get(qual)
        old = {*known.units, *known.assigned} if known is not None else set()
        bases = {getattr(b, "attr", getattr(b, "id", "")) for b in cls.node.bases}
        if "Protocol" in bases:
            continue  # only describes methods to a type checker
        for name in sorted({*cls.units, *cls.assigned} - old):
            if name not in ASSERTION_METHODS or name in ("run", "__call__", "fail") and not bases:
                continue
            checks = name in cls.units and facts_for(index, cls.units[name]).checks
            where = span(cls.units[name].node) if name in cls.units else span(cls.node)
            findings.append(_finding("AG002" if checks else "AG001", None, None, "assertion method redefined", None, where, name,
                                     file=candidate.path, test=f"{cls.id}::{name}"))
    return findings


def compare_modules(old_index: Index, new_index: Index, base: Module | None, candidate: Module, shared: bool,
                    mentioned) -> list[Finding]:
    """Compare import-time behavior and shared constants."""
    old = module_facts(old_index, base) if base is not None else Facts()
    new = module_facts(new_index, candidate)
    place = {"file": candidate.path, "test": candidate.path}
    findings = compare_inline_skips(None, None, old, new, **place)
    if base is None and new_index.patterns.file(candidate.path):  # a new test file can only skip its own new tests
        findings = [f for f in findings if f.kind.startswith("exit")]
    findings += compare_handlers(None, None, old, new, **place)
    known = Counter(m.name for m in old.mocks if m.style == "patch")
    for mock in new.mocks:
        if mock.style == "patch":
            if known[mock.name]:
                known[mock.name] -= 1
                continue
            findings.append(_finding("AG005", None, None, "dependency patched at import", None, mock.span, mock.name, **place))
    if base is None:
        return findings
    findings += replaced_assertions(new_index, base, candidate)
    for name in base.imports:
        if old_index.external(base, name) and _defined_by_suite(new_index, candidate, name):
            findings.append(_finding("AG005", None, None, "imported name now defined by the tests", None, None, name, **place))
    if not shared:
        return findings
    for name, (before, _) in base.scope.values.items():
        after = candidate.scope.values.get(name)
        if after is None or dump(before, base.scope) == dump(after[0], candidate.scope):
            continue
        where = (before.lineno, before.end_lineno or before.lineno), (after[0].lineno, after[0].end_lineno or after[0].lineno)
        material = f"{name}|{dump(before, base.scope)}|{dump(after[0], candidate.scope)}"
        marks = _new_marks(skip_marks(_named_marks(base, before)), skip_marks(_named_marks(candidate, after[0])))
        if marks:
            replaced = all(only_condition for _, only_condition in marks)
            findings.append(_finding("SKIP_CHANGED" if replaced else "AG003", None, None,
                                     "shared condition replaced" if replaced else "shared marker broadened", *where, material, **place))
        elif is_literal(before) and mentioned(name):
            cases_a, cases_b = elements(before, base.scope), elements(after[0], candidate.scope)
            listed = isinstance(before, (ast.List, ast.Tuple, ast.Set, ast.Dict)) and cases_a is not None
            fewer = listed and (cases_b is None or len(cases_b) < len(cases_a))
            findings.append(_finding("AG007" if fewer else "AG008", None, None,
                                     "shared cases removed" if fewer else "shared constant changed", *where, material, **place))
    return findings


def _defined_by_suite(index: Index, module: Module, name: str) -> bool:
    if name in module.units or name in module.classes or module.assigned.get(name) is not None:
        return True
    origin = module.origins.get(name)
    return origin is not None and index.module_for(module.path, origin[0], origin[1]) is not None


def _named_marks(module: Module, node) -> list[Applied]:
    return [Applied(name, call, origin, (node.lineno, node.end_lineno or node.lineno), module.path)
            for name, call, _, origin in expand_marks(module, node, module.scope)]
