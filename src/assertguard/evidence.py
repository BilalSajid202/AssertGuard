"""Find checks that moved to another test of the same file (AG-02, AG-03).

Splitting one test or merging copies into parameters leaves every check in place
under another test ID. A check counts as still present only when an added or
changed test of the same file contains it with the same resolved inputs, runs it
unconditionally and repeats the setup of the original test.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from .assertions import Applied, Check, applied, elements, facts_for, parameters, skip_marks
from .pyindex import Index, Scope, Unit, digest, dump, strip_docstring

_MAX_CASES = 500


@dataclass(frozen=True)
class Evidence:
    keys: frozenset[str]
    complete: bool  # every check of the test is in ``keys``
    setup: frozenset[str]

    def covers(self, key: str, setup: frozenset[str]) -> bool:
        return key in self.keys and setup <= self.setup


def evidence(index: Index, unit: Unit) -> Evidence:
    """Return the checks a test certainly performs, with parameter cases filled in."""
    nothing = Evidence(frozenset(), False, frozenset())
    if unit.inherited or unit.fixture is not None or unit.generator or isinstance(unit.node, ast.AsyncFunctionDef):
        return nothing
    facts, marks = facts_for(index, unit), applied(index, unit)
    cases, complete = _cases(marks)
    if unit.condition or facts.skips or skip_marks(marks) or not cases:
        return nothing
    keys: set[str] = set()
    setup: set[str] = set()
    for case in cases:
        scope = unit.scope.with_values(case)
        texts = []
        for check in facts.checks:
            if check.guards or check.loops or check.swallowed or check.origin or not _certain(check, scope, unit):
                complete = False
                continue
            filled = Check(check.op, check.subject, check.expected, check.span, None, scope)
            texts.append(str(filled.resolved_key))
            keys.add(check_id(filled))
        setup |= _setup(unit, scope, texts)
    return Evidence(frozenset(keys), complete, frozenset(setup))


def already_used(index: Index, unit: Unit, keys: frozenset[str]) -> list[int]:
    """For each check of a test, how many of its cases are among checks that were found again elsewhere."""
    checks = facts_for(index, unit).checks
    if not keys or evidence(index, unit).keys.isdisjoint(keys):
        return [0] * len(checks)
    scopes = [unit.scope.with_values(case) for case in _cases(applied(index, unit))[0]]
    return [sum(check_id(Check(c.op, c.subject, c.expected, c.span, None, scope)) in keys for scope in scopes) for c in checks]


def check_id(check: Check) -> str:
    return digest(str(check.resolved_key))


def _certain(check: Check, scope: Scope, unit: Unit) -> bool:
    """False when a local name in the check has no single known value."""
    pending = [(side, scope) for side in (check.subject, check.expected) if side is not None]
    for _ in range(200):
        if not pending:
            return True
        node, where = pending.pop()
        for item in ast.walk(node):
            if isinstance(item, ast.Name):
                found = where.lookup(item.id)
                if found is not None:
                    pending.append(found)
                elif where is scope and item.id in scope.bound and item.id not in unit.parameters:
                    return False
    return False


def _setup(unit: Unit, scope: Scope, checks: list[str]) -> set[str]:
    """Statements other than checks. A value that a check already contains is not repeated here."""
    found = set()
    for node in strip_docstring(unit.node.body):
        if isinstance(node, (ast.Assert, ast.Pass)):
            continue
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            text = dump(node.value, scope)
            if not any(text in check for check in checks):
                found.add(digest(text))
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and _is_check(node.value.func):
            continue
        if isinstance(node, (ast.With, ast.AsyncWith)) and all(
                isinstance(i.context_expr, ast.Call) and _is_check(i.context_expr.func) for i in node.items):
            continue
        found.add(digest(dump(node, scope)))
    return found


def _is_check(function) -> bool:
    name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
    return name.startswith("assert") or name == "raises"


def _cases(marks: list[Applied]) -> tuple[list[dict], bool]:
    """Return one set of names for each parameter case, and whether these are all cases."""
    generating = [m for m in marks if m.last == "parametrize"]
    if not generating:
        return ([], False) if parameters(marks) else ([{}], True)
    call = generating[0].call
    if len(generating) > 1 or call is None or len(parameters(marks)) != 1:
        return [], False
    named = {k.arg: k.value for k in call.keywords}
    if len(call.args) > 2 or set(named) - {"ids", "argnames", "argvalues"}:
        return [], False
    names = call.args[0] if call.args else named["argnames"]
    if isinstance(names, ast.Constant) and isinstance(names.value, str):
        keys = [part.strip() for part in names.value.split(",") if part.strip()]
    elif isinstance(names, (ast.List, ast.Tuple)) and all(isinstance(e, ast.Constant) for e in names.elts):
        keys = [str(e.value) for e in names.elts]
    else:
        return [], False
    values = call.args[1] if len(call.args) > 1 else named["argvalues"]
    items = elements(values, generating[0].module.scope)
    if items is None or len(items) > _MAX_CASES:
        return [], False
    cases, complete = [], True
    for item, scope in items:
        if isinstance(item, ast.Call) and getattr(item.func, "attr", getattr(item.func, "id", "")) == "param":
            if any(k.arg != "id" for k in item.keywords):
                complete = False
                continue
            parts = item.args
        else:
            parts = [item] if len(keys) == 1 else item.elts if isinstance(item, (ast.Tuple, ast.List)) else []
        if len(parts) != len(keys):
            return [], False
        cases.append({key: (part, scope) for key, part in zip(keys, parts)})
    return cases, complete
