"""Where does a skip condition apply? Evaluated from its syntax tree, never by running it."""

from __future__ import annotations

import ast
import operator
from itertools import product

_PLATFORMS = {"linux": ("posix", "Linux"), "win32": ("nt", "Windows"), "darwin": ("posix", "Darwin")}
_VERSIONS = tuple((3, minor, 0, "final", 0) for minor in range(6, 18))
ENVIRONMENTS = tuple(product(_PLATFORMS, _VERSIONS, ("cpython", "pypy")))
_OPERATORS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
              ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b, ast.Is: operator.is_, ast.IsNot: operator.is_not}
_ONLY_POSIX = frozenset({"fork", "getuid", "geteuid", "getpgid"})


class _Unknown(Exception):
    pass


def applies(node, scope) -> frozenset | None:
    """Return the environments in which a condition holds, or None when it depends on anything else."""
    try:
        return frozenset(environment for environment in ENVIRONMENTS if _value(node, scope, environment, 0))
    except (_Unknown, TypeError, ValueError, IndexError, RecursionError):
        return None


def _value(node, scope, environment, depth: int):
    if depth > 30:
        raise _Unknown
    platform, version, implementation = environment

    def value(item):
        return _value(item, scope, environment, depth + 1)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return tuple(value(item) for item in node.elts)
    if isinstance(node, ast.BoolOp):
        results = [value(item) for item in node.values]
        return all(results) if isinstance(node.op, ast.And) else any(results)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not value(node.operand)
    if isinstance(node, ast.Compare):
        sides = [value(item) for item in (node.left, *node.comparators)]
        return all(_OPERATORS[type(op)](a, b) for op, a, b in zip(node.ops, sides, sides[1:]))
    if isinstance(node, ast.Subscript):
        index = node.slice
        if isinstance(index, ast.Slice):
            return value(node.value)[slice(*(value(part) if part is not None else None for part in (index.lower, index.upper, index.step)))]
        return value(node.value)[value(index)]
    if isinstance(node, ast.Name):
        found = scope.lookup(node.id) if scope is not None else None
        if found is not None:
            return _value(found[0], found[1], environment, depth + 1)
    name = _dotted(node, scope)
    known = {"sys.platform": platform, "os.name": _PLATFORMS[platform][0], "sys.version_info": version, "sys.version_info.major": version[0],
             "sys.version_info.minor": version[1], "sys.implementation.name": implementation}
    if name in known:
        return known[name]
    if isinstance(node, ast.Call):
        called = _dotted(node.func, scope)
        if called == "platform.system" and not node.args:
            return _PLATFORMS[platform][1]
        if called == "platform.python_implementation" and not node.args:
            return "PyPy" if implementation == "pypy" else "CPython"
        if called == "sys.platform.startswith" and len(node.args) == 1:
            return platform.startswith(value(node.args[0]))
        if called == "hasattr" and len(node.args) == 2 and isinstance(node.args[1], ast.Constant):
            target = _dotted(node.args[0], scope), node.args[1].value
            if target == ("sys", "pypy_version_info"):
                return implementation == "pypy"
            if target[0] == "os" and target[1] in _ONLY_POSIX:
                return platform != "win32"
    raise _Unknown


def _dotted(node, scope) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    root = (scope.imported(node.id) if scope is not None else "") or node.id
    return ".".join([root, *reversed(parts)])
