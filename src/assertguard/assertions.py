"""Extract the checks, skips, mocks and handlers of one test function.

Checks from ``assert``, unittest methods, pytest helpers and in-scope helper
functions share one form ``(operator, subject, expected)``, so an equivalent
rewrite is not a removal.
"""

from __future__ import annotations

import ast
import copy
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import cached_property

from .pyindex import FUNCTIONS, Class, Index, Module, Scope, Unit, bindings, children, constant, digest, dump, local_nodes

BROAD = frozenset({"AssertionError", "Exception", "BaseException", "Failed"})
PRESENCE = frozenset({"truth", "exists", "falsy"})

_NEGATED = {"eq": "ne", "ne": "eq", "is": "isnot", "isnot": "is", "in": "notin", "notin": "in",
            "gt": "le", "le": "gt", "lt": "ge", "ge": "lt"}
_MIRROR = {"gt": "lt", "lt": "gt", "ge": "le", "le": "ge", "eq": "eq", "ne": "ne", "is": "is", "isnot": "isnot"}
_COMPARE = {ast.Eq: "eq", ast.NotEq: "ne", ast.Is: "is", ast.IsNot: "isnot", ast.In: "in", ast.NotIn: "notin",
            ast.Lt: "lt", ast.LtE: "le", ast.Gt: "gt", ast.GtE: "ge"}
_UNITTEST = {
    **dict.fromkeys(("assertEqual", "assertEquals", "assertListEqual", "assertDictEqual", "assertSetEqual",
                     "assertTupleEqual", "assertSequenceEqual", "assertMultiLineEqual"), "eq"),
    "assertNotEqual": "ne", "assertNotEquals": "ne", "assertIs": "is", "assertIsNot": "isnot", "assertIn": "in",
    "assertNotIn": "notin", "assertGreater": "gt", "assertGreaterEqual": "ge", "assertLess": "lt", "assertLessEqual": "le",
    "assertIsInstance": "isinstance", "assertNotIsInstance": "notisinstance", "assertCountEqual": "unordered",
    "assertAlmostEqual": "approx", "assertAlmostEquals": "approx", "assertNotAlmostEqual": "notapprox",
    "assertRegex": "regex", "assertNotRegex": "notregex",
}
_UNARY = {"assertTrue": True, "assert_": True, "assertFalse": False}
ASSERTION_METHODS = frozenset({*_UNITTEST, *_UNARY, "assertRaises", "assertRaisesRegex", "assertWarns", "assertLogs", "assertIsNone",
                               "assertIsNotNone", "assertRaisesRegexp", "fail", "run", "__call__"})
_LITERAL_CALLS = frozenset({"approx", "Decimal", "Fraction", "date", "datetime", "time", "timedelta", "UUID", "set",
                            "frozenset", "tuple", "list", "dict", "bytes", "str", "int", "float", "bool", "Path"})
_LABELS = {"eq": "equality", "ne": "inequality", "is": "identity", "isnot": "non-identity", "in": "membership",
           "notin": "non-membership", "gt": "ordering", "ge": "ordering", "lt": "ordering", "le": "ordering",
           "truth": "truthiness", "exists": "existence", "falsy": "falsiness", "isinstance": "type",
           "notisinstance": "type", "unordered": "unordered equality", "approx": "approximate equality",
           "notapprox": "approximate inequality", "regex": "pattern", "notregex": "pattern", "raises": "expected exception",
           "raises-match": "exception message", "warns": "expected warning", "logs": "expected log",
           "fail": "explicit failure", "vacuous": "constant"}
_MOCK_TYPES = frozenset({"Mock", "MagicMock", "AsyncMock", "NonCallableMock", "PropertyMock", "create_autospec", "stub"})
_COMPREHENSIONS = frozenset({ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp})
_BLOCKS = frozenset({ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.TryStar, ast.Match})
_MARKS = frozenset({"skip", "skipif", "skipIf", "skipUnless", "xfail", "expectedFailure"})


_AS_SCRIPT = frozenset(dump(ast.parse(text, mode="eval").body) for text in ("__name__ == '__main__'", "'__main__' == __name__"))


def label(op: str) -> str:
    return _LABELS.get(op, "assertion call")


def is_literal(node) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(is_literal(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and is_literal(k) for k in node.keys) and all(is_literal(v) for v in node.values)
    if isinstance(node, ast.UnaryOp):
        return is_literal(node.operand)
    if isinstance(node, ast.BinOp):
        return is_literal(node.left) and is_literal(node.right)
    if isinstance(node, ast.Call):
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        return name in _LITERAL_CALLS and all(is_literal(a) for a in node.args) and all(is_literal(k.value) for k in node.keywords)
    if isinstance(node, ast.Attribute):
        return node.attr.isupper()
    return isinstance(node, ast.Name) and (node.id.isupper() or "expected" in node.id.lower())


def _always_true(node) -> bool:
    known, value = constant(node)
    if known:
        return bool(value)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return any(not isinstance(e, ast.Starred) for e in node.elts)
    if isinstance(node, ast.Dict):
        return any(k is not None for k in node.keys)
    if isinstance(node, ast.BoolOp):
        return (any if isinstance(node.op, ast.Or) else all)(_always_true(v) for v in node.values)
    return isinstance(node, (ast.Lambda, ast.GeneratorExp))


def canonical(node, positive: bool = True) -> list[tuple[str, ast.AST | None, ast.AST | None]]:
    """Split a condition into (operator, subject, expected) checks."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return canonical(node.operand, not positive)
    if isinstance(node, ast.NamedExpr):
        return canonical(node.value, positive)
    if positive and _always_true(node):
        return [("vacuous", None, None)]
    known, value = constant(node)
    if known:
        return [("fail", None, None) if bool(value) != positive else ("vacuous", None, None)]
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And if positive else ast.Or):
        return [check for item in node.values for check in canonical(item, positive)]
    if isinstance(node, ast.Compare):
        if len(node.ops) == 1:
            op = _COMPARE[type(node.ops[0])]
            left, right = node.left, node.comparators[0]
            if op == "eq" and positive and type(left) is type(right) and isinstance(left, (ast.Tuple, ast.List)) and \
                    len(left.elts) == len(right.elts) > 0 and not any(isinstance(e, ast.Starred) for e in (*left.elts, *right.elts)):
                return [_comparison("eq", a, b) for a, b in zip(left.elts, right.elts)]
            return [_comparison(op if positive else _NEGATED[op], node.left, node.comparators[0])]
        if positive:
            sides = [node.left, *node.comparators]
            return [_comparison(_COMPARE[type(op)], a, b) for op, a, b in zip(node.ops, sides, sides[1:])]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        name, args = node.func.id, node.args
        if name == "bool" and len(args) == 1:
            return canonical(args[0], positive)
        if name == "isinstance" and len(args) == 2:
            return [("isinstance" if positive else "notisinstance", args[0], args[1])]
        if name == "hasattr" and len(args) == 2 and positive:
            return [("exists", args[0], args[1])]
        if name == "all" and len(args) == 1 and positive and isinstance(args[0], (ast.List, ast.Tuple)):
            return [check for item in args[0].elts for check in canonical(item)] or [("vacuous", None, None)]
    return [("truth" if positive else "falsy", node, None)]


def _comparison(op: str, left, right) -> tuple[str, ast.AST | None, ast.AST | None]:
    if op in _MIRROR and is_literal(left) and not is_literal(right):
        op, left, right = _MIRROR[op], right, left
    if op in ("eq", "is", "ge", "le") and dump(left) == dump(right):
        return "vacuous", None, None
    if isinstance(right, ast.Constant):
        value = right.value
        if op in ("ne", "isnot") and value is None:
            return "exists", left, None
        if op in ("is", "isnot"):
            op = "eq" if op == "is" else "ne"
        if isinstance(left, ast.Call) and getattr(left.func, "id", "") == "len" and len(left.args) == 1:
            if (op, value) in (("gt", 0), ("ge", 1), ("ne", 0)):
                return "truth", left.args[0], None
    if op == "eq" and isinstance(right, ast.Call):
        name = right.func.attr if isinstance(right.func, ast.Attribute) else getattr(right.func, "id", "")
        if name == "approx":
            op = "approx"
    return op, left, right


def _ordered(op: str, left: str, right: str) -> tuple[str, tuple[str, str]]:
    """One form for comparisons that mean the same with their sides exchanged."""
    if op in ("eq", "ne", "is", "isnot"):
        return op, (min(left, right), max(left, right))
    return (_MIRROR[op], (right, left)) if op in ("gt", "ge") else (op, (left, right))


@dataclass(eq=False)
class Check:
    op: str
    subject: ast.AST | None
    expected: ast.AST | None
    span: tuple[int, int]
    surface: Scope | None  # only helper parameters are replaced
    resolved: Scope | None  # single assignments and constants are replaced as well
    guards: tuple[str, ...] = ()
    loops: tuple[tuple[ast.AST, Scope], ...] = ()
    swallowed: tuple[int, int] | None = None
    origin: str = ""
    parameters: frozenset[str] = frozenset()

    @cached_property
    def s(self) -> str:
        return dump(self.subject, self.surface)

    @cached_property
    def e(self) -> str:
        return dump(self.expected, self.surface)

    @cached_property
    def rs(self) -> str:
        return dump(self.subject, self.resolved)

    @cached_property
    def re(self) -> str:
        return dump(self.expected, self.resolved)

    @cached_property
    def key(self) -> tuple:
        op, pair = _ordered(self.op, self.s, self.e)
        return (op, pair, self.guards if self.op == "fail" else ())

    @cached_property
    def resolved_key(self) -> tuple:
        op, pair = _ordered(self.op, self.rs, self.re)
        return (op, pair, self.guards if self.op == "fail" else ())

    @cached_property
    def loose(self) -> str:
        """The check with every local variable of unknown value under one name."""
        scope = self.resolved
        if scope is None or self.origin:
            return ""
        names = {n.id for side in (self.subject, self.expected) if side is not None for n in ast.walk(side) if isinstance(n, ast.Name)}
        unknown = {n for n in names if n in scope.bound and n not in self.parameters and scope.lookup(n) is None}
        if not unknown:
            return ""
        inner = Scope({n: (ast.Name("#local", ast.Load()), None) for n in unknown}, set(), scope)
        return f"{self.op}|{dump(self.subject, inner)}|{dump(self.expected, inner)}"

    @cached_property
    def masked(self) -> str:
        """The subject with literals removed, so a changed input still matches."""
        return "" if self.subject is None else dump(_masked(self.subject), self.surface)

    @cached_property
    def names(self) -> frozenset[str]:
        found: set[str] = set()

        def collect(node, scope, depth: int) -> None:
            for item in ast.walk(node):
                if isinstance(item, ast.Name):
                    value = scope.lookup(item.id) if scope is not None and depth < 4 else None
                    if value is not None:
                        collect(value[0], value[1], depth + 1)
                    else:
                        found.add(item.id)
        if self.subject is not None:
            collect(self.subject, self.surface, 0)
        return frozenset(found)

    @cached_property
    def calls(self) -> frozenset[str]:
        """Names called inside the subject, for comparing blocks that expect an exception."""
        nodes = ast.walk(self.subject) if self.subject is not None else ()
        return frozenset(filter(None, (_last(n.func) for n in nodes if isinstance(n, ast.Call))))


class _Walrus(ast.NodeTransformer):
    def visit_NamedExpr(self, node):
        return ast.Name(node.target.id, ast.Load())


def _without_walrus(node):
    """``(x := f()).y`` checks the same value as ``x.y`` after an assignment."""
    if isinstance(node, ast.expr) and any(isinstance(n, ast.NamedExpr) for n in ast.walk(node)):
        return _Walrus().visit(copy.deepcopy(node))
    return node


class _Mask(ast.NodeTransformer):
    def visit_Constant(self, node):
        return ast.Constant(value=None)


def _masked(node):
    return _Mask().visit(copy.deepcopy(node))


def _last(node) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


@dataclass(frozen=True)
class Mark:
    """A skip, a conditional skip or an expected failure."""

    key: str
    span: tuple[int, int]
    site: str = ""
    condition: tuple[ast.AST, Scope] | None = field(default=None, compare=False)  # of a skipif, skipIf or xfail
    options: str = ""  # further arguments of an xfail


@dataclass(frozen=True)
class Mock:
    name: str
    style: str  # patch or object
    span: tuple[int, int]


@dataclass(frozen=True)
class Handler:
    names: frozenset[str]
    checks: bool
    calls: frozenset[str]
    span: tuple[int, int]
    label: str

    @property
    def broad(self) -> bool:
        return bool(self.names & BROAD)


@dataclass
class Facts:
    checks: list[Check] = field(default_factory=list)
    skips: list[Mark] = field(default_factory=list)
    mocks: list[Mock] = field(default_factory=list)
    handlers: list[Handler] = field(default_factory=list)
    calls: Counter = field(default_factory=Counter)
    helpers: set[str] = field(default_factory=set)
    dependencies: set[str] = field(default_factory=set)
    statements: int = 0


@dataclass(frozen=True)
class _Context:
    guards: tuple[str, ...] = ()
    loops: tuple[tuple[ast.AST, Scope], ...] = ()
    swallowed: tuple[int, int] | None = None


class Extractor:
    def __init__(self, index: Index, module: Module, cls, surface: Scope | None, resolved: Scope, facts: Facts,
                 origin: str = "", stack: tuple = (), site: tuple[int, int] | None = None, offset: int = 0) -> None:
        self.index, self.module, self.cls = index, module, cls
        self.surface, self.resolved = surface, resolved
        self.facts, self.origin, self.stack = facts, origin, stack
        self.offset = offset  # shift for bodies shared with the other snapshot
        self.site = site  # call site reported for checks found inside a helper
        self.nested: dict[str, ast.AST] = {}
        self.parameters: frozenset[str] = frozenset()
        self.walrus = True  # the source may contain assignment expressions
        self.imported: set[str] = set()  # names imported inside the function
        self.first = resolved
        self.repeated: frozenset[str] = frozenset()  # variables that are assigned more than once
        self.current: dict[str, tuple] = {}  # and the value that some of them have at this point

    # Statements ---------------------------------------------------------------------------

    def _follow(self, node: ast.stmt, keep: bool = True) -> None:
        """Update the values of repeated variables after a statement. Without ``keep`` its effect is uncertain."""
        if not self.repeated:
            return
        values, names = bindings([node], b"for")
        names = self.repeated.intersection(names)
        if names:
            known = {name: value for name, value in self.current.items() if name not in names}
            if keep:
                known.update({name: (values[name], self.resolved) for name in names if name in values})
            self._know(known)

    def _know(self, values: dict[str, tuple]) -> None:
        self.current = values
        self.resolved = Scope({**self.first.values, **values}, self.first.order, self.first.parent) if values else self.first

    def branch(self, body: list[ast.stmt], ctx: _Context) -> bool:
        """Walk a block that may not run or may run repeatedly. What it assigns is unknown afterwards."""
        before = self.current
        ended = self.block(body, ctx)
        if self.current is not before:
            self._know(before)
        return ended

    def block(self, body: list[ast.stmt], ctx: _Context) -> bool:
        """Walk statements in order. Return True when the end cannot be reached."""
        for node in body:
            if isinstance(node, FUNCTIONS):
                self.nested[node.name] = node
        for node in body:
            if not isinstance(node, (ast.Pass, *FUNCTIONS)) and not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
                self.facts.statements += 1
            uncertain = type(node) in _BLOCKS and not isinstance(node, (ast.With, ast.AsyncWith))
            if uncertain:
                self._follow(node, keep=False)
            if self.statement(node, ctx):
                return True
            if not uncertain and not isinstance(node, (ast.With, ast.AsyncWith)):
                self._follow(node)
            left = self._may_leave(node)
            if left:
                ctx = replace(ctx, guards=(*ctx.guards, left))
        return False

    def _may_leave(self, node: ast.stmt) -> str:
        """Describe a condition under which the rest of the block is silently not reached."""
        if type(node) not in _BLOCKS:
            return ""
        loop = isinstance(node, (ast.For, ast.AsyncFor, ast.While))
        body: list[ast.stmt] = [node]
        if isinstance(node, ast.If):
            known, value = constant(node.test)
            body = (node.body if value else node.orelse) if known else [*node.body, *node.orelse]
        kinds = ast.Return if loop else (ast.Return, ast.Break, ast.Continue)
        stack = list(body)
        while stack:
            item = stack.pop()
            if isinstance(item, kinds):
                return "left early " + (self._guard(node.test) if isinstance(node, (ast.If, ast.While)) else digest(dump(node)))
            if type(item) in _BLOCKS and (item is node or not isinstance(item, (ast.For, ast.AsyncFor, ast.While))):
                stack.extend(child for child in ast.iter_child_nodes(item) if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)))
            elif isinstance(item, (ast.ExceptHandler, ast.match_case)):
                stack.extend(item.body)
            elif isinstance(item, (ast.For, ast.AsyncFor, ast.While)) and any(isinstance(n, ast.Return) for n in local_nodes([item])):
                return "left early " + digest(dump(item))
        return ""

    def statement(self, node: ast.stmt, ctx: _Context) -> bool:
        if isinstance(node, ast.Assert):
            self.scan(node.test, ctx)
            self._assertion(node.test, node, ctx)
            return constant(node.test) in ((True, False), (True, None), (True, 0))
        if isinstance(node, (ast.Return, ast.Break, ast.Continue)):
            if getattr(node, "value", None) is not None:
                self.scan(node.value, ctx)
            return True
        if isinstance(node, ast.Raise):
            target = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            name = _last(target)
            if name == "SkipTest" or name == "SystemExit" and not self.stack:
                self.skip("skip" if name == "SkipTest" else "exit", node, ctx, [])
            elif name == "AssertionError":
                self.add([("fail", None, None)], node, ctx)
            elif node.exc is not None:
                self.scan(node.exc, ctx)
            return True
        if isinstance(node, ast.If):
            return self._if(node, ctx)
        if isinstance(node, (ast.For, ast.AsyncFor)):
            self.scan(node.iter, ctx)
            if constant(self._value(node.iter)) != (True, ()):
                self.branch(node.body, replace(ctx, loops=(*ctx.loops, (node.iter, self.resolved))))
            return self.branch(node.orelse, ctx)
        if isinstance(node, ast.While):
            known, value = constant(node.test)
            self.scan(node.test, ctx)
            if not known or value:
                self.branch(node.body, ctx if known else replace(ctx, guards=(*ctx.guards, self._guard(node.test))))
            return self.branch(node.orelse, ctx)
        if isinstance(node, (ast.With, ast.AsyncWith)):
            return self._with(node, ctx)
        if isinstance(node, (ast.Try, ast.TryStar)):
            return self._try(node, ctx)
        if isinstance(node, ast.Match):
            self.scan(node.subject, ctx)
            for case in node.cases:
                self.branch(case.body, replace(ctx, guards=(*ctx.guards, self._guard(node.subject) + dump(case.pattern))))
            return False
        if isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            return False
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            self.imported.update(a.asname or a.name.partition(".")[0] for a in node.names)
        for child in children(node):
            self.scan(child, ctx)
        if isinstance(node, ast.Expr):
            value = node.value.value if isinstance(node.value, ast.Await) else node.value
            if isinstance(value, ast.Call):
                ends = self._ends(value)
                if ends and not self.stack and self.module.dotted(value.func) in ("sys.exit", "os._exit"):
                    self.skip("exit", node, ctx, [])  # at import this ends the whole run
                return ends
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                self._replaced(target, node)
        return False

    def _replaced(self, target, node) -> None:
        """Assigning to an imported object patches it for every test."""
        if isinstance(target, ast.Subscript) and self.module.dotted(target.value) == "sys.modules":
            self.facts.mocks.append(Mock("sys.modules", "patch", self._span(node)))
        if not isinstance(target, ast.Attribute):
            return
        root = target.value
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name) and (root.id in self.module.imports or root.id in self.imported or
                                           root.id in ("self", "cls") and root is target.value and target.attr.startswith("assert")):
            self.facts.mocks.append(Mock(target.attr, "patch", self._span(node)))

    def _assertion(self, test, node: ast.Assert, ctx: _Context) -> None:
        inner = test.args[0] if isinstance(test, ast.Call) and getattr(test.func, "id", "") == "all" and len(test.args) == 1 else None
        if isinstance(inner, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):  # the same check as a loop with an assertion
            loops = tuple((g.iter, self.resolved) for g in inner.generators)
            guards = tuple(self._guard(i) for g in inner.generators for i in g.ifs)
            ctx = replace(ctx, loops=ctx.loops + loops, guards=ctx.guards + guards)
            test = inner.elt
        self.add(canonical(test), node, ctx)

    def _guard(self, node) -> str:
        return dump(node, self.surface)

    def _value(self, node):
        found = self.resolved.lookup(node.id) if isinstance(node, ast.Name) else None
        return found[0] if found else node

    def _if(self, node: ast.If, ctx: _Context) -> bool:
        known, value = constant(node.test)
        if dump(node.test) in _AS_SCRIPT:
            known, value = True, False
        self.scan(node.test, ctx)
        if known:
            return self.branch(node.body if value else node.orelse, ctx)
        if not node.orelse and len(node.body) == 1 and self._fails(node.body[0]):
            self.add(canonical(node.test, False), node, ctx)  # the same as asserting the opposite
            return False
        text = self._guard(node.test)
        first = self.branch(node.body, replace(ctx, guards=(*ctx.guards, text)))
        second = self.branch(node.orelse, replace(ctx, guards=(*ctx.guards, "!" + text)))
        return first and second and bool(node.orelse)

    def _fails(self, node: ast.stmt) -> bool:
        if isinstance(node, ast.Raise):
            return _last(node.exc.func if isinstance(node.exc, ast.Call) else node.exc) == "AssertionError"
        if isinstance(node, ast.Assert):
            known, value = constant(node.test)
            return known and not value
        return isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and self.module.dotted(node.value.func) in ("pytest.fail", "self.fail")

    def _with(self, node, ctx: _Context) -> bool:
        inner, absorbs = ctx, False
        for position, item in enumerate(node.items, 1):
            call = item.context_expr
            name = (self.module.dotted(call.func) or _last(call.func)) if isinstance(call, ast.Call) else ""
            last = name.rpartition(".")[2]
            if last in ("raises", "assertRaises", "assertRaisesRegex", "warns", "assertWarns", "assertWarnsRegex",
                        "deprecated_call", "assertLogs", "assertNoLogs"):
                absorbs = absorbs or "aises" in last
                # ``with a, b:`` means the same as ``with a:`` around ``with b:``.
                rest = [type(node)(node.items[position:], node.body)] if node.items[position:] else node.body
                inner = self._expects(node, call, last, rest, ctx, inner)
            elif last == "suppress" and name in ("contextlib.suppress", "suppress"):
                absorbs = True
                names = frozenset(_last(a) for a in call.args)
                inner = self._absorb(node.body, names, item.context_expr, inner, "suppressed exceptions")
            else:
                self.scan(call, ctx)
                if isinstance(call, ast.Call) and self._swallows(call.func):
                    absorbs = True
                    inner = self._absorb(node.body, frozenset({"BaseException"}), call, inner, "context manager that handles exceptions")
        self._follow(type(node)(node.items, []))
        ended = self.block(node.body, inner)
        if absorbs:
            for item in node.body:  # any of them may have raised
                self._follow(item, keep=False)
        return ended and not absorbs

    def _swallows(self, function) -> bool:
        """True for a context manager of the suite that can suppress an exception."""
        target = self._helper(function)
        if target is not None:
            return target.generator and any(
                isinstance(n, ast.Try) and any(isinstance(y, (ast.Yield, ast.YieldFrom)) for s in n.body for y in ast.walk(s)) and
                any(self._silent(h.body) for h in n.handlers) for n in local_nodes(target.node.body))
        found = self.index.lookup(self.module, function)
        leave = found.units.get("__exit__") or found.units.get("__aexit__") if isinstance(found, Class) else None
        return leave is not None and any(isinstance(n, ast.Return) and n.value is not None and constant(n.value) not in ((True, False), (True, None))
                                         for n in local_nodes(leave.node.body))

    def _expects(self, node, call: ast.Call, last: str, body: list[ast.stmt], ctx: _Context, inner: _Context) -> _Context:
        kind = "raises" if "aises" in last else "logs" if "Log" in last else "warns"
        subject = ast.Module(body, [])
        expected = call.args[0] if call.args else ast.Constant(value=last)
        for argument in [*call.args, *(k.value for k in call.keywords)]:
            self.scan(argument, ctx)
        if kind == "raises" and body and isinstance(body[0], ast.Raise):
            return inner  # the block raises the exception itself
        if kind == "warns" and call.args and constant(expected) == (True, None):
            return inner  # only records warnings
        self.add([(kind, subject, expected)], node, ctx)
        pattern = next((k.value for k in call.keywords if k.arg in ("match", "expected_regex")), None)
        if last.endswith("Regex") and len(call.args) > 1:
            pattern = call.args[1]
        if pattern is not None:
            self.add([("raises-match", expected, pattern)], node, ctx)
        types = expected.elts if isinstance(expected, ast.Tuple) else [expected]
        names = frozenset(_last(t) for t in types)
        if kind == "raises" and names & BROAD:
            return self._absorb(body, names, call, inner, "broad expected exception", only_checks=True)
        return inner

    def _absorb(self, body: list[ast.stmt], names: frozenset[str], node, ctx: _Context, text: str,
                only_checks: bool = False) -> _Context:
        checks = self._has_checks(body)
        if checks or not only_checks:
            calls = frozenset(filter(None, (_last(n.func) for s in body for n in ast.walk(s) if isinstance(n, ast.Call))))
            self.facts.handlers.append(Handler(names, checks, calls, self._span(node), text))
        return replace(ctx, swallowed=self._span(node)) if names & BROAD else ctx

    def _has_checks(self, body: list[ast.stmt]) -> bool:
        for statement in body:
            for node in ast.walk(statement):
                if isinstance(node, ast.Assert) or isinstance(node, ast.Call) and _last(node.func).startswith("assert"):
                    return True
        return False

    def _try(self, node, ctx: _Context) -> bool:
        if len(node.handlers) == 1 and node.handlers[0].type is not None and len(node.orelse) == 1 and self._fails(node.orelse[0]) and \
                not node.finalbody and isinstance(node, ast.Try):
            # Without the exception the else branch fails, so this is ``with pytest.raises(...)`` in long form.
            handler = node.handlers[0]
            self.add([("raises", ast.Module(node.body, []), handler.type)], node, ctx)
            self.branch(node.body, ctx)
            return self.branch(handler.body, ctx)
        inner = ctx
        for handler in node.handlers:
            types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
            names = frozenset(_last(t) if t is not None else "BaseException" for t in types)
            if self._silent(handler.body):
                inner = self._absorb(node.body, names, handler, inner, "exception handler")
        if any(isinstance(n, (ast.Return, ast.Break, ast.Continue)) for s in node.finalbody for n in ast.walk(s)):
            inner = self._absorb([*node.body, *node.orelse], frozenset({"BaseException"}), node.finalbody[0], inner,
                                 "exit from a finally block")
        ended = self.branch(node.body, inner)
        if not ended:
            ended = self.branch(node.orelse, ctx)
        handled = [self.branch(h.body, replace(ctx, guards=(*ctx.guards, "except " + dump(h.type)))) for h in node.handlers]
        final = self.branch(node.finalbody, ctx)
        return final or ended and all(handled)

    def _silent(self, body: list[ast.stmt]) -> bool:
        for statement in body:
            for node in ast.walk(statement):
                if isinstance(node, (ast.Raise, ast.Assert)):
                    return False
                if isinstance(node, ast.Call):
                    name = _last(node.func)
                    if name in ("fail", "skip", "skipTest", "xfail") or name.startswith("assert"):
                        return False
        return True

    # Expressions --------------------------------------------------------------------------

    def _span(self, node) -> tuple[int, int]:
        return self.site or (node.lineno + self.offset, (node.end_lineno or node.lineno) + self.offset)

    def add(self, items, node, ctx: _Context) -> None:
        for op, subject, expected in items:
            if self.walrus:
                subject, expected = _without_walrus(subject), _without_walrus(expected)
            self.facts.checks.append(Check(op, subject, expected, self._span(node), self.surface, self.resolved,
                                           ctx.guards, ctx.loops, ctx.swallowed, self.origin, self.parameters))

    def skip(self, kind: str, node, ctx: _Context, args: list) -> None:
        condition = "".join(dump(a, self.surface) for a in args)
        self.facts.skips.append(Mark(f"{kind}:{condition}:{'|'.join(ctx.guards)}", self._span(node)))

    def _ends(self, call: ast.Call) -> bool:
        name = self.module.dotted(call.func) or ""
        return name in ("pytest.skip", "pytest.fail", "pytest.xfail", "pytest.exit", "sys.exit", "os._exit") or \
            _last(call.func) in ("skipTest",) or name in ("self.fail",)

    def scan(self, node, ctx: _Context) -> None:
        kind = type(node)
        if node is None or kind is ast.Constant or kind is ast.Lambda:
            return
        if kind is ast.Name:
            nested = self.nested.pop(node.id, None)
            if nested is not None:
                self.branch(nested.body, ctx)
            elif isinstance(node.ctx, ast.Load):
                self.facts.dependencies.add(node.id)
            return
        if kind in _COMPREHENSIONS:
            loops = tuple((g.iter, self.resolved) for g in node.generators)
            guards = tuple(self._guard(i) for g in node.generators for i in g.ifs)
            ctx = replace(ctx, loops=ctx.loops + loops, guards=ctx.guards + guards)
        if kind is ast.Call:
            self.call(node, ctx)
        for child in children(node):
            self.scan(child, ctx)

    def call(self, node: ast.Call, ctx: _Context) -> None:
        name = self.module.dotted(node.func) or _last(node.func)
        last = _last(node.func)
        if last:
            self.facts.calls[last] += 1
        args = node.args
        if last in _UNITTEST and len(args) >= 2:
            op = _UNITTEST[last]
            if op in _MIRROR:
                self.add([_comparison(op, args[0], args[1])], node, ctx)
            else:
                left, right = (args[1], args[0]) if op in ("approx", "notapprox") and is_literal(args[0]) else args[:2]
                extra = [*args[2:3], *(k.value for k in node.keywords if k.arg in ("places", "delta"))] if "approx" in op else []
                self.add([(op, left, ast.Tuple([right, *extra], ast.Load()) if extra else right)], node, ctx)
            return
        if last in _UNARY and args:
            self.add(canonical(args[0], _UNARY[last]), node, ctx)
            return
        if last in ("assertIsNone", "assertIsNotNone") and args:
            self.add([_comparison("is" if last == "assertIsNone" else "isnot", args[0], ast.Constant(value=None))], node, ctx)
            return
        if last in ("raises", "assertRaises", "assertRaisesRegex", "warns", "assertWarns") and len(args) >= 2 and \
                (name.startswith(("pytest.", "self.", "cls.")) or name == last):
            function = args[2] if last == "assertRaisesRegex" and len(args) > 2 else args[1]
            rest = args[3:] if last == "assertRaisesRegex" else args[2:]
            if last != "assertRaisesRegex" or len(args) > 2:
                called = ast.Expr(ast.Call(function, rest, [k for k in node.keywords if k.arg != "match"]))
                if isinstance(function, ast.Constant) and isinstance(function.value, str):  # the source text form of old pytest versions
                    try:
                        called = ast.parse(function.value).body[0]
                    except (SyntaxError, ValueError, IndexError):
                        pass
                kind = "warns" if "arns" in last else "raises"
                self.add([(kind, ast.Module([called], []), args[0])], node, ctx)
                if last == "assertRaisesRegex":
                    self.add([("raises-match", args[0], args[1])], node, ctx)
            return
        if name in ("pytest.skip", "pytest.xfail", "pytest.importorskip", "pytest.exit") or last == "skipTest":
            self.skip(last, node, ctx, args if last == "importorskip" else [])
            return
        if name == "pytest.fail" or name == "self.fail":
            self.add([("fail", None, None)], node, ctx)
            return
        if self._mock(node, name, last):
            return
        target = self._helper(node.func)
        if target is not None and self._expand(target, node, ctx):
            return
        if last.startswith("assert") and target is None:
            if isinstance(node.func, ast.Attribute) and not self._is_module(node.func.value):
                subject, rest = node.func.value, args
            else:
                subject, rest = (args[0] if args else None), args[1:]
            named = [ast.Tuple([ast.Constant(value=k.arg), k.value], ast.Load()) for k in node.keywords
                     if k.arg not in ("msg", "message", "err_msg")]
            self.add([("call:" + last, subject, ast.Tuple([*rest, *named], ast.Load()))], node, ctx)

    def _is_module(self, node) -> bool:
        while isinstance(node, ast.Attribute):
            node = node.value
        return isinstance(node, ast.Name) and node.id in self.module.imports

    def _mock(self, node: ast.Call, name: str, last: str) -> bool:
        found = mock_target(name, node)
        if name == "setattr" and node.args and isinstance(node.args[0], ast.Name) and node.args[0].id in self.module.classes:
            found = None  # adding to a class of the suite is reported as generated tests
        if found is not None:
            self.facts.mocks.append(Mock(found[0], found[1], self._span(node)))
        return found is not None

    def _helper(self, func) -> Unit | None:
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in ("self", "cls") and self.cls:
            for item in self.index.ancestry(self.cls)[0]:
                if func.attr in item.units:
                    return item.units[func.attr]
            return None
        root = func
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name) and self.stack and root.id in self.resolved.bound and root.id not in self.imported:
            return None  # a local name hides the helper
        target = self.index.lookup(self.module, func)
        return target if isinstance(target, Unit) else None

    def _expand(self, target: Unit, call: ast.Call, ctx: _Context) -> bool:
        """Read the checks of an in-scope helper as if its body stood at the call."""
        if target.node in self.stack or len(self.stack) >= 4 or target.fixture is not None:
            return False
        args = target.node.args
        names = [a.arg for a in (*args.posonlyargs, *args.args)]
        surface: dict[str, tuple] = {}
        resolved: dict[str, tuple] = {}

        def bind(name: str, node) -> None:
            surface[name] = (node, self.surface)
            resolved[name] = (node, self.resolved)
        values = list(call.args)
        static = any(_last(d) == "staticmethod" for d in target.node.decorator_list)
        if target.cls is not None and not static and isinstance(call.func, ast.Attribute):
            values.insert(0, call.func.value)
        for name, value in zip(names, values):
            if isinstance(value, ast.Starred):
                break
            bind(name, value)
        for keyword in call.keywords:
            if keyword.arg:
                bind(keyword.arg, keyword.value)
        for name, default in [*zip(reversed(names), reversed(args.defaults)),
                              *((a.arg, d) for a, d in zip(args.kwonlyargs, args.kw_defaults) if d is not None)]:
            if name not in surface:
                surface[name] = resolved[name] = (default, target.module.scope)
        bound = target.scope.bound
        inner = Scope({}, bound, target.module.scope)
        inner.values = {**{n: (v, inner) for n, (v, _) in target.scope.values.items()}, **resolved}
        child = Extractor(self.index, target.module, target.cls, Scope(surface, bound), inner, Facts(), target.id,
                          (*self.stack, target.node), self._span(call))
        child.repeated = bound - inner.values.keys() - target.parameters
        child.block(target.node.body, ctx)
        self.facts.skips += child.facts.skips
        self.facts.mocks += [m for m in child.facts.mocks if m.style == "patch"]
        if not child.facts.checks:
            return False
        self.facts.helpers.add(target.id)
        self.facts.checks += child.facts.checks
        return True


def mock_target(name: str, node: ast.Call) -> tuple[str, str] | None:
    """Return the replaced name and the style of a mock call."""
    if any(k.arg == "wraps" for k in node.keywords):
        return None  # the real object still runs
    parts = name.split(".")
    first = node.args[0] if node.args else None

    def last_of(value) -> str:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return value.value.rpartition(".")[2]
        return _last(value) or digest(dump(value))
    if "patch" in parts and parts[0] in ("unittest", "mock", "patch", "mocker") and parts[-1] in ("patch", "object", "dict", "multiple"):
        if parts[-1] in ("object", "multiple") and len(node.args) > 1:
            return last_of(node.args[1]), "patch"
        return last_of(first), "patch"
    if parts[0] == "monkeypatch" and parts[-1] in ("setattr", "delattr", "setitem"):
        textual = isinstance(first, ast.Constant) and parts[-1] != "setitem"
        return last_of(first if textual or len(node.args) < 2 else node.args[1]), "patch"
    if name == "setattr" and len(node.args) > 1 and not (isinstance(first, ast.Name) and first.id in ("self", "cls")):
        return last_of(node.args[1]), "patch"
    if name in ("sys.modules.update", "sys.modules.setdefault", "sys.modules.__setitem__"):
        return "sys.modules", "patch"
    if parts[-1] in _MOCK_TYPES and (parts[0] in ("unittest", "mock", "mocker") or len(parts) == 1):
        return "", "object"
    return None


def facts_for(index: Index, unit: Unit, renamed: tuple[tuple[str, str], ...] = ()) -> Facts:
    """Extract the facts of a unit once. ``renamed`` gives parameters and variables their name in the baseline."""
    known = unit.__dict__.setdefault("_facts", {})
    cached = known.get(renamed)
    if cached is None:
        surface, resolved = None, unit.scope
        if renamed:
            names = {new: (ast.Name(old, ast.Load()), None) for new, old in renamed}
            surface = Scope(names, set())
            resolved = unit.scope.with_values({name: value for name, value in names.items() if name not in unit.scope.values})
        cached = Facts()
        cls = unit.owner or unit.cls
        offset = getattr(unit.node, "line_offset", 0)
        extractor = Extractor(index, unit.home, cls, surface, resolved, cached, stack=(unit.node,), offset=offset)
        extractor.parameters = frozenset(unit.parameters)
        extractor.repeated = unit.scope.bound - unit.scope.values.keys() - extractor.parameters
        extractor.walrus = b":=" in unit.source
        extractor.block(unit.node.body, _Context())
        cached.checks = [c for c in cached.checks if c.op != "vacuous"]
        for decorator in unit.node.decorator_list:
            for node in ast.walk(decorator):
                if isinstance(node, ast.Call):
                    found = mock_target(unit.home.dotted(node.func) or "", node)
                    if found is not None:
                        cached.mocks.append(Mock(found[0], found[1], (decorator.lineno, decorator.end_lineno or decorator.lineno)))
        known[renamed] = cached
    return cached


def module_facts(index: Index, module: Module) -> Facts:
    """Skips, mocks and handlers at import time. Functions and classes are not entered."""
    facts = Facts()
    if module.tree is not None:
        body = [s for s in module.tree.body if not isinstance(s, (*FUNCTIONS, ast.ClassDef))]
        Extractor(index, module, None, None, module.scope, facts).block(body, _Context())
    return facts


# Markers and parameters ---------------------------------------------------------------------

def expand_marks(module: Module, node, scope: Scope, depth: int = 0) -> list[tuple[str, ast.Call | None, ast.AST, Module]]:
    """Resolve a decorator or ``pytestmark`` value to (dotted name, call, node, defining module)."""
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [item for e in node.elts for item in expand_marks(module, e, scope, depth)]
    call = node if isinstance(node, ast.Call) else None
    target = call.func if call else node
    found = None
    if depth < 5 and isinstance(target, ast.Name):
        found = scope.lookup(target.id)
    elif depth < 5 and isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id in module.origins:
        level, package, name = module.origins[target.value.id]
        other = module.index.module_for(module.path, level, ".".join(p for p in (package, name) if p)) if module.index else None
        found = other.scope.values.get(target.attr) if other is not None else None
    if found is not None:
        inner = found[1]
        return expand_marks(getattr(inner, "module", module), found[0], inner, depth + 1)
    return [(module.dotted(target) or "", call, node, module)]


@dataclass(frozen=True)
class Applied:
    """A decorator or mark that applies to a unit, with the place that applies it."""

    name: str
    call: ast.Call | None
    module: Module
    span: tuple[int, int]
    site: str

    @property
    def last(self) -> str:
        return self.name.rpartition(".")[2]


def applied(index: Index, unit: Unit) -> list[Applied]:
    result: list[Applied] = []

    def include(module: Module, nodes, site: str) -> None:
        for node in nodes:
            for name, call, _, origin in expand_marks(module, node, module.scope):
                result.append(Applied(name, call, origin, (node.lineno, node.end_lineno or node.lineno), site))
    include(unit.module, unit.node.decorator_list, unit.id)
    chain = []
    cls = unit.owner or unit.cls
    while cls is not None:
        chain.append(cls)
        cls = cls.outer
    for cls in chain:
        for item in index.ancestry(cls)[0]:
            include(item.module, item.node.decorator_list, item.id)
            if item.assigned.get("pytestmark") is not None:
                include(item.module, [item.assigned["pytestmark"]], item.id)
    if unit.module.assigned.get("pytestmark") is not None:
        include(unit.module, [unit.module.assigned["pytestmark"]], unit.module.path)
    return result


def skip_marks(marks: list[Applied]) -> list[Mark]:
    result = []
    for mark in marks:
        if mark.last not in _MARKS or not (mark.name.startswith(("pytest.", "unittest.")) or "." not in mark.name):
            continue
        arguments = [] if mark.call is None else [
            *mark.call.args, *(k.value for k in mark.call.keywords if k.arg not in ("reason", "msg"))]
        where, options = None, ""
        if mark.last in ("skip", "expectedFailure"):
            condition = ""
        else:
            if mark.last in ("skipIf", "skipUnless"):
                arguments = arguments[:1]
            known, value = constant(arguments[0]) if arguments else (False, None)
            if known and bool(value) == (mark.last == "skipUnless"):
                continue
            stated = [*mark.call.args[:1], *(k.value for k in mark.call.keywords if k.arg == "condition")] if mark.call is not None else []
            if not known and len(stated) == 1:
                options = "".join(dump(a, mark.module.scope) for a in arguments if a is not stated[0])
                node = ast.UnaryOp(ast.Not(), arguments[0]) if mark.last == "skipUnless" else arguments[0]
                where = node, mark.module.scope
            condition = "".join(dump(a, mark.module.scope) for a in arguments)
            if mark.last == "xfail" and mark.call is not None:
                condition += "".join(f"{k.arg};" for k in mark.call.keywords if k.arg != "reason")
        result.append(Mark(f"{mark.last}:{condition}", mark.span, mark.site, where, options))
    return result


@dataclass(frozen=True)
class Parameters:
    key: str
    cases: tuple[str, ...] | None  # None when the cases are not statically known
    text: str
    skipped: int
    span: tuple[int, int]
    site: str


def elements(node, scope: Scope, depth: int = 0) -> list[tuple[ast.AST, Scope]] | None:
    """Enumerate a static iterable, or return None."""
    if depth > 6:
        return None
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        out: list = []
        for item in node.elts:
            if isinstance(item, ast.Starred):
                inner = elements(item.value, scope, depth + 1)
                if inner is None:
                    return None
                out += inner
            else:
                out.append((item, scope))
        return out
    if isinstance(node, ast.Dict):
        return None if None in node.keys else [(k, scope) for k in node.keys]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [(ast.Constant(value=c), scope) for c in node.value]
    if isinstance(node, ast.Name):
        found = scope.lookup(node.id)
        return elements(found[0], found[1], depth + 1) if found else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = elements(node.left, scope, depth + 1), elements(node.right, scope, depth + 1)
        return None if left is None or right is None else left + right
    if isinstance(node, ast.Call) and not node.keywords:
        name = _last(node.func)
        if name == "range" and all(isinstance(a, ast.Constant) and type(a.value) is int for a in node.args) and 1 <= len(node.args) <= 3:
            try:
                values = range(*(a.value for a in node.args))
            except ValueError:
                return None
            return [(ast.Constant(value=v), scope) for v in values] if len(values) <= 10_000 else None
        if name in ("list", "tuple", "sorted", "set", "enumerate", "reversed") and len(node.args) == 1 and isinstance(node.func, ast.Name):
            return elements(node.args[0], scope, depth + 1)
        if name in ("items", "keys", "values") and isinstance(node.func, ast.Attribute) and not node.args:
            target, inner = node.func.value, scope
            if isinstance(target, ast.Name) and (found := scope.lookup(target.id)):
                target, inner = found
            if isinstance(target, ast.Dict) and None not in target.keys:
                return [(ast.Tuple([k, v], ast.Load()), inner) for k, v in zip(target.keys, target.values)]
    return None


def _parameter_set(key: str, node, scope: Scope, mark_span, site: str) -> Parameters:
    items = elements(node, scope)
    if items is None:
        return Parameters(key, None, dump(node, scope), 0, mark_span, site)
    cases, skipped = [], 0
    for item, inner in items:
        if isinstance(item, ast.Call) and _last(item.func) == "param":
            marks = [k.value for k in item.keywords if k.arg == "marks"]
            if any(isinstance(n, ast.Attribute) and n.attr in _MARKS for m in marks for n in ast.walk(m)):
                skipped += 1
            values = item.args[0] if len(item.args) == 1 else ast.Tuple(list(item.args), ast.Load())
            cases.append(dump(values, inner))
        else:
            cases.append(dump(item, inner))
    return Parameters(key, tuple(cases), "", skipped, mark_span, site)


def parameters(marks: list[Applied]) -> list[Parameters]:
    result = []
    for mark in marks:
        call = mark.call
        if call is None:
            continue
        scope = mark.module.scope
        named = {k.arg: k.value for k in call.keywords}
        if mark.last == "parametrize":
            names = call.args[0] if call.args else named.get("argnames")
            values = call.args[1] if len(call.args) > 1 else named.get("argvalues")
            if names is None or values is None:
                continue
            if isinstance(names, ast.Constant) and isinstance(names.value, str):
                key = ",".join(p.strip() for p in names.value.split(","))
            elif isinstance(names, (ast.List, ast.Tuple)) and all(isinstance(e, ast.Constant) for e in names.elts):
                key = ",".join(str(e.value) for e in names.elts)
            else:
                key = dump(names)
        elif mark.last == "fixture" and "params" in named:
            key, values = "params", named["params"]
        elif mark.last in ("expand", "parameterized", "parameterized_class") and "parameterized" in mark.name and call.args:
            key, values = mark.last, call.args[0]
        elif mark.last == "data" and call.args:
            key, values = "data", ast.List(list(call.args), ast.Load())
        else:
            continue
        result.append(_parameter_set(key, values, scope, mark.span, mark.site))
    return result
