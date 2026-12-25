"""Parse Python test sources as data and index what pytest and unittest would collect (AG-02).

Nothing here imports or executes the code it reads.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import re
import string
import sys
import warnings
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from functools import cached_property

from .reuse import rebuild
from .snapshot import Side, Snapshot, in_scope

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SKIP_FIELDS = frozenset({"ctx", "kind", "type_comment", "type_ignores", "returns", "annotation", "type_params"})
_BENIGN_HOOKS = frozenset({"pytest_addoption", "pytest_report_header", "pytest_terminal_summary",
                           "pytest_assertrepr_compare", "pytest_make_parametrize_id"})
_TESTCASE = ("TestCase", "IsolatedAsyncioTestCase")
_IMPLICIT = frozenset({"setUp", "tearDown", "setUpClass", "tearDownClass", "asyncSetUp", "asyncTearDown",
                       "setup_method", "teardown_method", "setup_class", "teardown_class", "setup_module",
                       "teardown_module", "setup_function", "teardown_function", "setUpModule", "tearDownModule"})
_RESOLVE_DEPTH = 8
_DOCUMENTED = frozenset({*FUNCTIONS, ast.ClassDef})
_FIELDS: dict[type, tuple[str, ...]] = {}
_LONG = 2000
_BUILDERS = {"set": ast.SetComp, "list": ast.ListComp}
_COMPREHENSIONS = frozenset({ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp})


class Scope:
    """Names that have exactly one known value. Other bound names block the lookup."""

    __slots__ = ("values", "bound", "order", "parent", "texts")

    def __init__(self, values: dict, bound: Iterable[str], parent=None) -> None:
        self.values = values  # name -> (node, scope)
        self.order = tuple(bound)  # in order of the first binding
        self.bound = frozenset(self.order)
        self.texts: dict[str, str] | None = {}  # normalized values, since most checks share a variable
        self.parent = parent

    def lookup(self, name: str):
        if name in self.values:
            return self.values[name]
        if name in self.bound or self.parent is None:
            return None
        return self.parent.lookup(name)

    def with_values(self, extra: dict) -> Scope:
        """Copy a function scope with additional values that its own values can also see."""
        result = Scope({}, self.order, self.parent)
        result.values = {**{name: (value, result) for name, (value, _) in self.values.items()}, **extra}
        return result

    def imported(self, name: str) -> str:
        """The full dotted name behind an import, unless a local name hides it."""
        return "" if name in self.bound or self.parent is None else self.parent.imported(name)


def strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def dump(node, scope=None, depth: int = 0) -> str:
    """Normalized text of an AST. Formatting, quotes, comments, docstrings and annotations vanish.

    Every node is fully parenthesized, so a substring that is itself a dump is a
    sub-expression. Constants cannot forge one because their parentheses are replaced.
    """
    kind = type(node)
    if kind is ast.Name:
        if scope is not None and depth < _RESOLVE_DEPTH:
            if depth == 0 and scope.texts and node.id in scope.texts:
                return scope.texts[node.id]
            found = scope.lookup(node.id)
            if found is not None:
                text = dump(found[0], found[1], depth + 1)
                if len(text) > _LONG:
                    text = "#(" + digest(text) + ")"
                if depth == 0 and scope.texts is not None:
                    scope.texts[node.id] = text
                return text
            first, *rest = scope.imported(node.id).split(".")
            if first:  # ``from a import b`` and ``import a`` name the same thing
                text = f"N({first})"
                for part in rest:
                    text = f"A({text},{part})"
                return text
        return f"N({node.id})"
    if kind is ast.Constant:
        text = repr(node.value).replace("(", "\x01").replace(")", "\x02")
        return f"C({type(node.value).__name__}:{text})"
    if kind is ast.Attribute:
        return f"A({dump(node.value, scope, depth)},{node.attr})"
    if kind is ast.Call and len(node.args) == 1 and type(node.args[0]) is ast.GeneratorExp and type(node.func) is ast.Name and \
            node.func.id in _BUILDERS:
        node = _BUILDERS[node.func.id](node.args[0].elt, node.args[0].generators)
        kind = type(node)
    elif kind is ast.Call and type(node.func) is ast.Attribute and node.func.attr == "format" or \
            kind is ast.BinOp and type(node.op) is ast.Mod:
        node = _as_fstring(node)
        kind = type(node)
    if kind in _COMPREHENSIONS:
        scope = _comprehension_scope(node, scope, depth)
    if kind is list:
        return "[" + ",".join([dump(item, scope, depth) for item in node]) + "]"
    fields = _FIELDS.get(kind)
    if fields is None:
        if not isinstance(node, ast.AST):
            return repr(node)
        fields = _FIELDS[kind] = tuple(name for name in kind._fields if name not in _SKIP_FIELDS)
    if not fields:
        return kind.__name__ + "()"
    values = [getattr(node, name, None) for name in fields]
    if kind is ast.ClassDef and len(node.bases) == 1 and getattr(node.bases[0], "id", "") == "object":
        values[fields.index("bases")] = []
    if kind in _DOCUMENTED:
        position = fields.index("body")
        values[position] = strip_docstring(values[position])
    return f"{kind.__name__}({','.join([dump(value, scope, depth) for value in values])})"


def _as_fstring(node):
    """Return simple ``str.format`` calls and ``%s`` formatting as the f-string that means the same."""
    text = node.func.value if isinstance(node, ast.Call) else node.left
    if not isinstance(text, ast.Constant) or not isinstance(text.value, str):
        return node
    values: list[ast.expr] = []

    def add(literal: str, value=None) -> None:
        if literal:
            if values and isinstance(values[-1], ast.Constant):
                literal = values.pop().value + literal
            values.append(ast.Constant(literal))
        if value is not None:
            values.append(ast.FormattedValue(value, -1, None))
    if isinstance(node, ast.BinOp):
        parts = text.value.split("%s")
        single = [node.right] if isinstance(node.right, (ast.Constant, ast.JoinedStr)) else []  # any other value could be a tuple
        given = node.right.elts if isinstance(node.right, ast.Tuple) else single
        if len(parts) != len(given) + 1 or any("%" in part for part in parts) or any(isinstance(g, ast.Starred) for g in given):
            return node
        for part, value in zip(parts, [*given, None]):
            add(part, value)
        return ast.JoinedStr(values)
    named = {k.arg: k.value for k in node.keywords}
    if None in named or any(isinstance(a, ast.Starred) for a in node.args):
        return node
    automatic = 0
    try:
        for literal, place, spec, conversion in string.Formatter().parse(text.value):
            if spec or conversion:
                return node
            if place is None:
                add(literal)
                continue
            if not place:
                place, automatic = str(automatic), automatic + 1
            add(literal, node.args[int(place)] if place.isdecimal() else named[place])
    except (ValueError, KeyError, IndexError):
        return node
    return ast.JoinedStr(values)


def _comprehension_scope(node, scope, depth: int) -> Scope:
    """Name the variables of a comprehension after what they iterate over, so that renaming them changes nothing."""
    values: dict = {}
    inner = Scope(values, set(), scope)
    inner.texts = None  # its values change while it is built
    for generator in node.generators:
        source = digest(dump(generator.iter, inner, depth))
        names = [n.id for n in ast.walk(generator.target) if isinstance(n, ast.Name)]
        values.update({name: (ast.Name(f"#{position}:{source}"), None) for position, name in enumerate(names)})
    return inner


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:32]


def span(node) -> tuple[int, int]:
    first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
    return first, node.end_lineno or node.lineno


def children(node: ast.AST) -> list[ast.AST]:
    """Child nodes that can hold names, calls or statements. Operators and contexts are left out."""
    kind = type(node)
    fields = _FIELDS.get(kind)
    if fields is None:
        fields = _FIELDS[kind] = tuple(name for name in kind._fields if name not in _SKIP_FIELDS)
    result: list[ast.AST] = []
    for name in fields:
        value = getattr(node, name, None)
        if type(value) is list:
            result += [item for item in value if isinstance(item, ast.AST)]
        elif isinstance(value, (ast.expr, ast.stmt, ast.arguments, ast.arg, ast.keyword, ast.slice, ast.pattern)):
            result.append(value)
    return result


def local_nodes(body: list[ast.stmt]) -> Iterator[ast.AST]:
    """Walk statements without entering nested functions, classes or lambdas."""
    stack: list[ast.AST] = list(reversed(body))
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, ast.Lambda):
            stack.append(node.args)  # its parameters shadow outer names
            continue
        if isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            continue
        stack.extend(reversed(children(node)))


_BLOCK_FIELDS = {kind: tuple(name for name in ("body", "orelse", "finalbody", "handlers", "cases") if name in kind._fields)
                 for kind in (*FUNCTIONS, ast.ClassDef, ast.For, ast.AsyncFor, ast.While, ast.If, ast.With, ast.AsyncWith, ast.Try, ast.TryStar,
                              ast.ExceptHandler, ast.Match, ast.match_case)}


def statements(body: list[ast.stmt], nested: bool = True) -> Iterator[ast.stmt]:
    """Walk statements without visiting expressions, which are most of a tree."""
    stack = list(reversed(body))
    while stack:
        node = stack.pop()
        yield node
        if not nested and isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            continue
        for name in _BLOCK_FIELDS.get(type(node), ()):
            stack.extend(getattr(node, name))


_BINDS_IN_EXPRESSIONS = re.compile(rb"for\b|lambda\b|:=")
_MATCH_STATEMENT = re.compile(rb"^[ \t\f]*match\b", re.MULTILINE)


def _may_nest_imports(data: bytes) -> bool:
    """False only when every import statement starts in the first column."""
    if b"\r" in data:
        data = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    if b"\\\nimport" in data or b"\\\nfrom" in data:
        return True
    position = data.find(b"import")
    while position >= 0:
        before = data[data.rfind(b"\n", 0, position) + 1:position]
        if before and not before.startswith((b"from", b"import")) or b":" in before or b";" in before:
            return True
        position = data.find(b"import", position + 6)
    return False


def _may_bind_in_expressions(source: bytes) -> bool:
    if any(word in source for word in (b"for", b"lambda", b":=")) and _BINDS_IN_EXPRESSIONS.search(source):
        return True
    return b"match" in source and _MATCH_STATEMENT.search(source.replace(b"\r", b"\n")) is not None


def _binding_nodes(body: list[ast.stmt], source: bytes) -> Iterator[ast.AST]:
    """Yield the nodes that can bind a name. Most sources need no visit to their expressions."""
    if _may_bind_in_expressions(source):
        yield from local_nodes(body)
        return
    for node in statements(body, nested=False):
        yield node
        targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else \
            [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else \
            [i.optional_vars for i in node.items if i.optional_vars] if isinstance(node, (ast.With, ast.AsyncWith)) else []
        for target in targets:
            if type(target) is ast.Name:
                yield target
            else:
                yield from ast.walk(target)


def _derived(how: str, source: ast.expr) -> ast.expr:
    """Stand for a value that a statement derives from ``source``. The name cannot occur in source code."""
    return ast.Call(ast.Name("#" + how, ast.Load()), [source], [])


def _assigned(target: ast.expr, value: ast.expr, values: dict[str, ast.expr]) -> None:
    if type(target) is ast.Name:
        values[target.id] = value
    elif type(target) in (ast.Tuple, ast.List) and not any(type(e) is ast.Starred for e in target.elts):
        same = type(value) in (ast.Tuple, ast.List) and len(value.elts) == len(target.elts) and \
            not any(type(e) is ast.Starred for e in value.elts)
        for position, item in enumerate(target.elts):
            _assigned(item, value.elts[position] if same else ast.Subscript(value, ast.Constant(position), ast.Load()), values)


def bindings(body: list[ast.stmt], source: bytes, arguments: ast.arguments | None = None) -> tuple[dict[str, ast.expr], Iterable[str]]:
    """Return names assigned exactly once by a plain assignment, and every bound name."""
    counts: dict[str, int] = {}
    values: dict[str, ast.expr] = {}

    def bind(name: str) -> None:
        counts[name] = counts.get(name, 0) + 1

    if arguments is not None:
        for arg in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]:
            if arg is not None:
                bind(arg.arg)
    for node in _binding_nodes(body, source):
        kind = type(node)
        if kind is ast.Name:
            if type(node.ctx) is not ast.Load:
                bind(node.id)
        elif kind is ast.Assign:
            if len(node.targets) == 1:
                _assigned(node.targets[0], node.value, values)
        elif kind is ast.With or kind is ast.AsyncWith:
            for item in node.items:
                if type(item.optional_vars) is ast.Name:
                    values[item.optional_vars.id] = _derived("with", item.context_expr)
        elif kind is ast.For or kind is ast.AsyncFor:
            _assigned(node.target, _derived("each", node.iter), values)
        elif kind is ast.AnnAssign:
            if type(node.target) is ast.Name and node.value is not None:
                values[node.target.id] = node.value
        elif kind is ast.NamedExpr:
            values[node.target.id] = node.value
        elif kind in _DOCUMENTED:
            bind(node.name)
        elif kind is ast.ExceptHandler or kind is ast.MatchAs or kind is ast.MatchStar:
            if node.name:
                bind(node.name)
                if kind is ast.ExceptHandler and node.type is not None:
                    values[node.name] = _derived("caught", node.type)
        elif kind is ast.MatchMapping:
            if node.rest:
                bind(node.rest)
        elif kind is ast.arg:
            bind(node.arg)
        elif kind is ast.Import or kind is ast.ImportFrom:
            for alias in node.names:
                bind(alias.asname or alias.name.partition(".")[0])
    return {name: value for name, value in values.items() if counts.get(name) == 1}, counts.keys()


def constant(node) -> tuple[bool, object]:
    """Evaluate a tiny set of constant conditions."""
    if isinstance(node, ast.Constant):
        return True, node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        known, value = constant(node.operand)
        return known, not value
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)) and not node.elts or isinstance(node, ast.Dict) and not node.keys:
        return True, ()
    return False, None


@dataclass(frozen=True)
class Patterns:
    files: tuple[str, ...] = ("test_*.py", "*_test.py")
    classes: tuple[str, ...] = ("Test",)
    functions: tuple[str, ...] = ("test",)

    def file(self, path: str) -> bool:
        name = path.rpartition("/")[2]
        return name.endswith(".py") and name != "conftest.py" and any(
            fnmatchcase(path if "/" in p else name, p) or "/" in p and fnmatchcase(path, "*/" + p) for p in self.files)

    @staticmethod
    def _named(name: str, patterns: tuple[str, ...]) -> bool:
        return any(name.startswith(p) or any(c in p for c in "*?[") and fnmatchcase(name, p) for p in patterns)

    def function(self, name: str) -> bool:
        return self._named(name, self.functions)

    def cls(self, name: str) -> bool:
        return self._named(name, self.classes)

    def union(self, other: Patterns) -> Patterns:
        return Patterns(tuple(dict.fromkeys(self.files + other.files)), tuple(dict.fromkeys(self.classes + other.classes)),
                        tuple(dict.fromkeys(self.functions + other.functions)))


@dataclass(eq=False)
class Class:
    module: Module
    qual: str
    node: ast.ClassDef
    condition: str
    units: dict[str, Unit] = field(default_factory=dict)
    assigned: dict[str, ast.expr | None] = field(default_factory=dict)
    outer: Class | None = None

    @property
    def id(self) -> str:
        return self.module.path + "::" + self.qual.replace(".", "::")


@dataclass(eq=False)
class Unit:
    """A function or method: a test, a fixture or a helper."""

    module: Module
    qual: str
    node: ast.FunctionDef | ast.AsyncFunctionDef
    cls: Class | None = None
    condition: str = ""
    owner: Class | None = None  # the collected class when the method is inherited

    @property
    def id(self) -> str:
        return self.module.path + "::" + self.qual.replace(".", "::")

    @property
    def name(self) -> str:
        return self.node.name

    @property
    def inherited(self) -> bool:
        return self.owner is not None and self.owner is not self.cls

    @property
    def home(self) -> Module:
        """The module that contains the source of this unit."""
        return self.cls.module if self.cls is not None else self.module

    @property
    def defined(self) -> str:
        """The ID of the definition, which differs from the test ID for inherited and imported tests."""
        return f"{self.cls.id if self.cls is not None else self.home.path}::{self.name}"

    @cached_property
    def generator(self) -> bool:
        return b"yield" in self.source and any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in local_nodes(self.node.body))

    @cached_property
    def source(self) -> bytes:
        first, last = span(self.node)
        return b"\n".join(self.home.lines[first - 1:last])

    @cached_property
    def structure(self) -> str:
        """Identity of the body, arguments and decorators without the name."""
        node = self.node
        args = node.args
        if self.cls is not None and args.args and args.args[0].arg in ("self", "cls"):
            # A body that does not use the instance is the same test outside the class.
            args = copy.copy(args)
            args.args = args.args[1:]
        # Local variables count by position, so renaming them keeps the identity.
        names = Scope({name: (ast.Name(f"#{position}", ast.Load()), None) for position, name in enumerate(self.locals)}, set())
        return digest(dump([type(node).__name__, args, strip_docstring(node.body), node.decorator_list], names))

    @cached_property
    def locals(self) -> list[str]:
        """Local variables in the order of their first binding."""
        return [name for name in self.scope.order if name not in self.parameters and name not in self.home.imports]

    @cached_property
    def digest(self) -> str:
        return digest(dump(self.node))

    @cached_property
    def fixture(self) -> ast.expr | None:
        for decorator in self.node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if (self.module.dotted(target) or "").endswith(("pytest.fixture", "pytest_asyncio.fixture", "pytest.yield_fixture")):
                return decorator
        return None

    @cached_property
    def autouse(self) -> bool:
        return isinstance(self.fixture, ast.Call) and any(
            k.arg == "autouse" and constant(k.value) != (True, False) for k in self.fixture.keywords)

    @property
    def implicit(self) -> bool:
        return self.name in _IMPLICIT or self.autouse

    @cached_property
    def scope(self) -> Scope:
        values, bound = bindings(self.node.body, self.source, self.node.args)
        scope = Scope({}, bound, self.home.scope)
        scope.values = {name: (value, scope) for name, value in values.items()}
        return scope

    @cached_property
    def parameters(self) -> set[str]:
        args = self.node.args
        return {a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)}


class _ModuleScope(Scope):
    """Module constants, following imports of other in-scope modules."""

    __slots__ = ("module",)

    def __init__(self, module: Module) -> None:
        values, bound = bindings(module.body, module.data)
        super().__init__({name: (value, self) for name, value in values.items()}, bound)
        self.module = module

    def lookup(self, name: str):
        if name in self.values:
            return self.values[name]
        origin = self.module.origins.get(name)
        if origin is None or self.module.index is None or not origin[2]:
            return None
        target = self.module.index.module_for(self.module.path, origin[0], origin[1])
        if target is None or target is self.module:
            return None
        value = target.scope.values.get(origin[2])
        return value if value is not None else None

    def imported(self, name: str) -> str:
        found = self.module.imports.get(name, "")
        if not found or found.startswith("."):
            return ""
        origin = self.module.origins.get(name)
        # Helpers of the suite keep their plain name, so moving one to another file changes nothing.
        inside = origin is not None and self.module.index is not None and self.module.index.module_for(self.module.path, origin[0], origin[1])
        return "" if inside else found


@dataclass(eq=False)
class Module:
    path: str
    data: bytes
    index: Index | None = None
    problem: str = ""
    tree: ast.Module | None = None
    units: dict[str, Unit] = field(default_factory=dict)
    classes: dict[str, Class] = field(default_factory=dict)
    assigned: dict[str, ast.expr | None] = field(default_factory=dict)
    imports: dict[str, str] = field(default_factory=dict)
    origins: dict[str, tuple[int, str, str]] = field(default_factory=dict)
    dynamic: dict[str, tuple[int, int]] = field(default_factory=dict)  # normalized construct -> span
    context: list[ast.stmt] = field(default_factory=list)

    @cached_property
    def lines(self) -> list[bytes]:
        return self.data.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")

    @property
    def body(self) -> list[ast.stmt]:
        return self.tree.body if self.tree else []

    @cached_property
    def scope(self) -> _ModuleScope:
        return _ModuleScope(self)

    @cached_property
    def context_key(self) -> bytes:
        """Source of everything that can change the meaning of an unchanged function."""
        return b"\n".join(b"\n".join(self.lines[span(s)[0] - 1:span(s)[1]]) for s in self.context)

    def dotted(self, node, depth: int = 0) -> str | None:
        """Resolve a name through imports and simple aliases, for example ``pytest.mark.skip``."""
        if isinstance(node, ast.Attribute):
            base = self.dotted(node.value, depth)
            return f"{base}.{node.attr}" if base else None
        if isinstance(node, ast.Name):
            if node.id in self.imports:
                return self.imports[node.id]
            if depth < 4 and self.tree is not None:
                found = self.scope.lookup(node.id)
                if found and isinstance(found[0], (ast.Name, ast.Attribute)):
                    return found[1].module.dotted(found[0], depth + 1)
            return node.id
        return None

    # Building ---------------------------------------------------------------------------

    def parse(self, donor: Module | None = None) -> None:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                if donor is not None and donor.tree is not None:
                    self.tree = rebuild(self.lines, donor.lines, donor.tree)
                if self.tree is None:
                    self.tree = ast.parse(self.data)
            self._imports()
            self._collect(self.tree.body, None, "")
        except SyntaxError as error:
            text = str(error.msg)
            bad = "codec" in text or "encoding" in text or "decode" in text
            self._fail("ENCODING_INVALID" if bad else "SYNTAX_UNSUPPORTED")
        except (UnicodeError, LookupError):
            self._fail("ENCODING_INVALID")
        except ValueError:
            self._fail("SYNTAX_UNSUPPORTED")
        except (RecursionError, MemoryError):
            self._fail("ANALYSIS_LIMIT")

    def _fail(self, code: str) -> None:
        self.tree, self.problem = None, code
        self.units, self.classes = {}, {}

    def _imports(self) -> None:
        for node in statements(self.tree.body) if _may_nest_imports(self.data) else self.tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.asname or alias.name.partition(".")[0]
                    self.imports[name] = alias.name if alias.asname else name
                    if alias.asname:
                        self.origins[name] = (0, alias.name, "")
            elif isinstance(node, ast.ImportFrom):
                prefix = "." * node.level + (node.module or "")
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    name = alias.asname or alias.name
                    self.imports[name] = f"{prefix}.{alias.name}" if node.module else prefix + alias.name
                    self.origins[name] = (node.level, node.module or "", alias.name)

    def _dynamic(self, node: ast.AST, label: str) -> None:
        self.dynamic[f"{label}:{digest(dump(node))}"] = span(node)

    def _collect(self, body: list[ast.stmt], owner: Class | None, condition: str) -> None:
        for node in body:
            if isinstance(node, FUNCTIONS):
                self._function(node, owner, condition)
            elif isinstance(node, ast.ClassDef):
                self._class(node, owner, condition)
            else:
                self.context.append(node)
                self._statement(node, owner, condition)

    def _function(self, node, owner: Class | None, condition: str) -> None:
        table = self.units if owner is None else owner.units
        qual = node.name if owner is None else f"{owner.qual}.{node.name}"
        unit = Unit(self, qual, node, owner, condition)
        (self.assigned if owner is None else owner.assigned).pop(node.name, None)
        # A later definition replaces an earlier one, as it does at import time.
        table.pop(node.name, None)
        table[node.name] = unit
        if owner is None and node.name.startswith("pytest_") and node.name not in _BENIGN_HOOKS:
            self._dynamic(node, "hook")
        if owner is None and node.name in ("load_tests", "__getattr__"):
            self._dynamic(node, "protocol")

    def _class(self, node: ast.ClassDef, owner: Class | None, condition: str) -> None:
        qual = node.name if owner is None else f"{owner.qual}.{node.name}"
        item = Class(self, qual, node, condition, outer=owner)
        (self.assigned if owner is None else owner.assigned).pop(node.name, None)
        for known in [q for q in self.classes if q == qual or q.startswith(qual + ".")]:
            del self.classes[known]
        self.classes[qual] = item
        header = ast.Expr(ast.Tuple([*node.decorator_list, *node.bases, *(k.value for k in node.keywords)], ast.Load()))
        first = span(node)[0]
        end = max([node.lineno, *(e.end_lineno or 0 for e in (*node.bases, *(k.value for k in node.keywords)))])
        header.lineno, header.end_lineno = first, end
        self.context.append(header)
        if any(k.arg == "metaclass" and self.dotted(k.value) not in ("abc.ABCMeta", "ABCMeta") for k in node.keywords):
            self._dynamic(header, "metaclass")
        self._collect(node.body, item, condition)

    def _statement(self, node: ast.stmt, owner: Class | None, condition: str) -> None:
        assigned = self.assigned if owner is None else owner.assigned
        units = self.units if owner is None else owner.units
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if node.value is None:
                return
            for target in targets:
                if isinstance(target, ast.Name):
                    self._assign(target.id, node, owner, condition)
                elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                    if target.attr == "__test__" and constant(node.value) == (True, False):
                        units.pop(target.value.id, None)
                        if owner is None and target.value.id in self.classes:
                            self.classes[target.value.id].assigned["__test__"] = node.value
                    elif target.attr.startswith("test") or target.attr == "pytestmark":
                        self._dynamic(node, "attribute")
                elif isinstance(target, ast.Subscript) and self._namespace(target.value):
                    self._dynamic(node, "namespace")
        elif isinstance(node, ast.Delete):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    units.pop(target.id, None)
                    if owner is None:
                        self.classes.pop(target.id, None)
                    assigned[target.id] = None
        elif isinstance(node, ast.If):
            known, value = constant(node.test)
            if self.dotted(node.test) in ("typing.TYPE_CHECKING", "TYPE_CHECKING"):
                known, value = True, False
            text = condition + dump(node.test)
            if not known or value:
                self._collect(node.body, owner, condition if known else text)
            if not known or not value:
                self._collect(node.orelse, owner, condition if known else text + "!")
        elif isinstance(node, (ast.Try, ast.TryStar)):
            self._collect([*node.body, *node.orelse, *node.finalbody], owner, condition)
            for handler in node.handlers:
                self._collect(handler.body, owner, condition + "except")
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            self._collect(node.body, owner, condition)
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.While, ast.Match)):
            if any(isinstance(n, (*FUNCTIONS, ast.ClassDef)) or self._generates(n) for n in ast.walk(node)):
                self._dynamic(node, "loop")
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    self._dynamic(node, "star")
        elif isinstance(node, ast.Expr) and any(self._generates(n) for n in ast.walk(node)):
            self._dynamic(node, "call")

    def _namespace(self, node) -> bool:
        return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("globals", "vars", "locals")

    def _generates(self, node) -> bool:
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            return self._namespace(node.value)
        if not isinstance(node, ast.Call):
            return False
        if isinstance(node.func, ast.Name):
            return node.func.id in ("setattr", "exec", "eval", "delattr")
        return isinstance(node.func, ast.Attribute) and node.func.attr in ("update", "setdefault") and self._namespace(node.func.value)

    def _assign(self, name: str, node, owner: Class | None, condition: str) -> None:
        units = self.units if owner is None else owner.units
        assigned = self.assigned if owner is None else owner.assigned
        value = node.value
        previous = units.get(value.id) if isinstance(value, ast.Name) else None
        units.pop(name, None)
        if owner is None:
            self.classes.pop(name, None)
        assigned[name] = value
        if previous is not None:  # test_b = test_a collects the same function twice
            units[name] = Unit(self, name if owner is None else f"{owner.qual}.{name}", previous.node, owner, condition)
        elif name.startswith(("test", "Test")) and not isinstance(value, (ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.JoinedStr)):
            self._dynamic(node, "assigned")
        elif name == "pytest_plugins":
            self._dynamic(node, "plugins")


class Index:
    """All parsed modules of one snapshot."""

    def __init__(self, snap: Snapshot, side: Side, patterns: Patterns) -> None:
        self.snap = snap
        self.side = side
        self.patterns = patterns
        self.modules: dict[str, Module] = {}
        self._support_loaded = False
        self._found: dict[tuple[str, int, str], str | None] = {}
        roots = [r for r in (*snap.profile.roots, *snap.profile.fixtures) if r != "."]
        parents = [r.rpartition("/")[0] for r in roots]
        self._search = list(dict.fromkeys(["", *roots, *parents]))

    def get(self, path: str, donor: Module | None = None) -> Module | None:
        if path in self.modules:
            return self.modules[path]
        if path not in self.side.files or path in self.side.unavailable:
            return None
        if self.side.files[path].data is None and not self._support_loaded:
            self._support_loaded = True
            self.side.load([p for p in self.side.files
                            if p.endswith(".py") and in_scope(self.snap.profile, p) and not self.patterns.file(p)])
        data = self.side.read(path)
        if data is None:
            return None
        module = Module(path, data, self)
        self.modules[path] = module
        module.parse(donor)
        return module

    def module_for(self, importer: str, level: int, name: str) -> Module | None:
        """Find the in-scope module that an import statement refers to."""
        here = importer.rpartition("/")[0]
        key = here, level, name
        if key not in self._found:
            self._found[key] = self._locate(*key)
        path = self._found[key]
        return self.get(path) if path is not None else None

    def _locate(self, here: str, level: int, name: str) -> str | None:
        parts = name.replace(".", "/")
        if level:
            for _ in range(level - 1):
                here = here.rpartition("/")[0]
            places = [here]
        else:
            places = list(dict.fromkeys([*self._search, here]))
        for place in places:
            stem = "/".join(p for p in (place, parts) if p)
            for path in (stem + ".py", (stem + "/" if stem else "") + "__init__.py"):
                if path in self.side.files and in_scope(self.snap.profile, path):
                    return path
        return None

    def symbol(self, module: Module, name: str, depth: int = 0):
        """Find an in-scope function or class by the name a module knows it under."""
        if name in module.units:
            return module.units[name]
        if name in module.classes:
            return module.classes[name]
        origin = module.origins.get(name)
        if origin is None or not origin[2] or depth > 4:
            return None
        target = self.module_for(module.path, origin[0], origin[1])
        return self.symbol(target, origin[2], depth + 1) if target is not None and target is not module else None

    def lookup(self, module: Module, node):
        """Resolve ``name`` or ``module.name`` to an in-scope function or class."""
        if isinstance(node, ast.Name):
            return self.symbol(module, node.id)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in module.origins:
            level, package, name = module.origins[node.value.id]
            target = self.module_for(module.path, level, ".".join(p for p in (package, name) if p))
            return self.symbol(target, node.attr) if target is not None else None
        if isinstance(node, ast.Attribute):
            text = module.dotted(node.value)
            target = self.module_for(module.path, 0, text) if text and not text.startswith(".") else None
            return self.symbol(target, node.attr) if target is not None else None
        return None

    def fixture(self, unit: Unit, name: str) -> Unit | None:
        """Find a fixture the way pytest does: class, module, then each conftest upwards."""
        for cls in self.ancestry(unit.owner or unit.cls)[0] if unit.cls is not None else ():
            if name in cls.units:
                return cls.units[name] if cls.units[name].fixture is not None else None
        found = self.symbol(unit.module, name)
        if isinstance(found, Unit) and found.fixture is not None and found is not unit:
            return found
        directory = unit.module.path.rpartition("/")[0]
        while True:
            path = f"{directory}/conftest.py" if directory else "conftest.py"
            module = self.get(path) if path != unit.module.path and path in self.side.files else None
            found = self.symbol(module, name) if module is not None else None
            if isinstance(found, Unit) and found.fixture is not None:
                return found
            if not directory:
                return None
            directory = directory.rpartition("/")[0]

    def external(self, module: Module, name: str) -> bool:
        """True when a name is imported from outside the suite and the standard library."""
        origin = module.origins.get(name)
        if origin is None:
            package = module.imports.get(name, "")
            return bool(package) and package.partition(".")[0] not in sys.stdlib_module_names and self.module_for(module.path, 0, package) is None
        level, package, _ = origin
        return (level > 0 or package.partition(".")[0] not in sys.stdlib_module_names) and self.module_for(module.path, level, package) is None

    # Classes ------------------------------------------------------------------------------

    def ancestry(self, cls: Class) -> tuple[list[Class], list[str]]:
        """Return locally resolvable classes in lookup order and the unresolved base names."""
        order: list[Class] = []
        unknown: list[str] = []

        def visit(item: Class) -> None:
            if item in order or len(order) > 64:
                return
            order.append(item)
            for base in item.node.bases:
                target = self.lookup(item.module, base.value if isinstance(base, ast.Subscript) else base)
                if isinstance(target, Class):
                    visit(target)
                else:
                    unknown.append(item.module.dotted(base) or dump(base))
        visit(cls)
        return order, unknown

    def _is_testcase(self, unknown: list[str]) -> bool:
        return any(name.rpartition(".")[2].endswith(_TESTCASE) for name in unknown)

    def class_value(self, cls: Class, name: str):
        for item in self.ancestry(cls)[0]:
            if name in item.assigned:
                return item.assigned[name]
        return None

    def tests(self, module: Module) -> dict[str, Unit]:
        """Return every statically collectable test of a module by its full ID."""
        found: dict[str, Unit] = {}
        if module.tree is None or not self.patterns.file(module.path):
            return found
        off = module.assigned.get("__test__")
        if off is not None and constant(off) == (True, False):
            return found
        for name, unit in module.units.items():
            if self.patterns.function(name) and unit.fixture is None:
                found[unit.id] = unit
        for name, origin in module.origins.items():
            if self.patterns.function(name) and name not in module.units and name not in module.assigned:
                target = self.symbol(module, name)
                if isinstance(target, Unit) and target.fixture is None:
                    unit = Unit(target.module, target.qual, target.node, target.cls, target.condition)
                    found[f"{module.path}::{name}"] = _Imported(unit, module, name)
        for cls in list(module.classes.values()):
            self._class_tests(cls, found)
        for name in module.origins:
            if name not in module.classes and name not in module.assigned:
                target = self.symbol(module, name)
                if isinstance(target, Class):
                    collected: dict[str, Unit] = {}
                    self._class_tests(target, collected)
                    for unit in collected.values():
                        alias = _Imported(unit, module, f"{name}.{unit.name}")
                        found[alias.id] = alias
        return found

    def _class_tests(self, cls: Class, found: dict[str, Unit]) -> None:
        order, unknown = self.ancestry(cls)
        testcase = self._is_testcase(unknown)
        outer = cls.outer
        while outer is not None:
            if not self.patterns.cls(outer.node.name):
                return
            outer = outer.outer
        if not testcase:
            if not self.patterns.cls(cls.node.name):
                return
            if any("__init__" in item.units or "__new__" in item.units for item in order):
                return
        off = self.class_value(cls, "__test__")
        if off is not None and constant(off) == (True, False):
            return
        seen: set[str] = set()
        for item in order:
            for name, unit in item.units.items():
                if name in seen:
                    continue
                seen.add(name)
                wanted = name.startswith("test") if testcase else self.patterns.function(name)
                if not wanted or unit.fixture is not None:
                    continue
                if item is cls:
                    unit.owner = cls
                    found[unit.id] = unit
                else:
                    alias = Unit(cls.module, f"{cls.qual}.{name}", unit.node, item, cls.condition or unit.condition, cls)
                    found[alias.id] = alias
            seen.update(item.assigned)


class _Imported(Unit):
    """A test that a module collects because it imports it."""

    def __init__(self, unit: Unit, module: Module, qual: str) -> None:
        super().__init__(module, qual, unit.node, unit.cls, unit.condition)
        self.source_unit = unit

    @property
    def inherited(self) -> bool:
        return True

    @property
    def home(self) -> Module:
        return self.source_unit.home
