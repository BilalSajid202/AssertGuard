"""The speed shortcuts must never change a result: tree reuse and parallel workers."""

from __future__ import annotations

import ast
import pickle
import random

import pytest
from labeled.cases import CASES
from support import compare as compare_trees

from assertguard import compare, pyindex
from assertguard.model import Stop
from assertguard.process import Completed
from assertguard.reuse import rebuild

BLOCKS = [
    "def test_a():\n    assert f(1) == 1",
    "@pytest.mark.parametrize('x', [\n    1,\n    2,\n])\n@other\ndef test_b(x):\n    '''Doc\n\n    text'''\n    y = x\n\n    # note\n    assert y",
    "async def test_c():\n    async with a as b, c:\n        assert await b\n    def inner(q=1):\n        return lambda z: (z,\n            q)",
    "class TestD(Base, metaclass=(\n        Meta\n    )):\n    limit = [1,\n        2]\n    pytestmark = pytest.mark.slow\n\n    @property\n"
    "    def value(self):\n        return 1\n    class Inner:\n        top = 3\n        def test_in(self):\n            assert self.value == 2\n"
    "    def test_d(self):\n        with raises(ValueError):\n            go()",
    "def test_one(): assert 1; assert 2",
    "def test_text():\n    text = '''\ndef test_a():\n    assert f(1) == 1\n'''\n    assert text",
    "def test_end():\n    return 1 + \\\n        2",
]
FILLERS = [
    "", "\n", "# comment", "    # indented comment", "import os", "X = [\n    1,\n]", "if X:\n    def helper():\n        return 1",
    "else:\n    Y = 2",
    "text = '''", "'''", "value = (", ")", "Z = 1 \\", "@decorated", "    assert late == 1", "\tpass", "for i in X:\n    pass", "\\", "\x0c",
    "é = 'ü'", "try:\n    import a\nexcept ImportError:\n    a = None", "print('x'); W = 3",
]


def places(tree: ast.Module) -> list:
    """Everything the engine reads about locations."""
    found = []

    def visit(body: list, offset: int) -> None:
        for node in body:
            found.append((type(node).__name__, *(v + offset for v in pyindex.span(node))))
            if isinstance(node, ast.ClassDef):
                found.extend((e.lineno, e.end_lineno) for part in (*node.bases, *node.keywords, *node.decorator_list)
                             for e in (ast.walk(part) if part not in node.decorator_list else [part]) if hasattr(e, "lineno"))
                visit(node.body, offset)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                own = offset + getattr(node, "line_offset", 0)
                found.extend((n.lineno + own, n.end_lineno + own) for s in node.body for n in ast.walk(s) if hasattr(n, "lineno"))
            else:
                found.extend((n.lineno + offset, n.end_lineno + offset) for n in ast.walk(node) if hasattr(n, "lineno"))
    visit(tree.body, 0)
    return found


def parse(text: bytes) -> ast.Module | None:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError):
        return None


@pytest.mark.filterwarnings("ignore::SyntaxWarning")
@pytest.mark.parametrize("seed", range(8))
def test_rebuilt_trees_equal_parsed_trees(seed):
    rng = random.Random(seed)
    reused = 0
    for _ in range(1200):
        donor = "\n".join(rng.choices(BLOCKS, k=4) + rng.choices(FILLERS[:7], k=2)).encode()
        parts = rng.choices(BLOCKS, k=3) + rng.choices(FILLERS, k=rng.randrange(4))
        rng.shuffle(parts)
        text = "\n".join(parts).encode()
        if rng.random() < 0.2:
            cut = rng.randrange(len(text))
            text = text[:cut] + rng.choice([b"", b"\n", b" ", b"'''", b"(", b"\\\n"]) + text[cut + rng.randrange(3):]
        source = parse(donor)
        if source is None:
            continue
        tree, expected = rebuild(text.split(b"\n"), donor.split(b"\n"), source), parse(text)
        if tree is None:
            continue
        reused += 1
        assert expected is not None, text.decode()
        assert ast.dump(tree) == ast.dump(expected), text.decode()
        assert places(tree) == places(expected), text.decode()
        assert ast.dump(source, include_attributes=True) == ast.dump(parse(donor), include_attributes=True)
    assert reused > 300


@pytest.mark.parametrize("head", ["# -*- coding: latin-1 -*-", "\ufeffimport os"])
def test_encoding_marks_disable_reuse(head):
    donor = f"{head}\n{BLOCKS[0]}\n".encode()
    if head[0] == "\ufeff":
        donor = "\ufeff".encode() + BLOCKS[0].encode()
    assert rebuild(b"\n".join([b"X = 1", donor]).split(b"\n"), donor.split(b"\n"), ast.parse(donor)) is None


def labeled() -> list:
    """Move every line of the candidate, so that shared trees need new positions."""
    def moved(tree):
        return "# moved\n\n\n" + tree if isinstance(tree, str) else {p: "# moved\n\n\n" + t if isinstance(t, str) else t for p, t in tree.items()}
    results = []
    for _, _, base, candidate in CASES:
        results += [compare_trees(base, moved(candidate)).findings, compare_trees(moved(base), candidate).findings]
    return results


def test_labeled_results_do_not_depend_on_reuse(monkeypatch):
    fast = labeled()
    monkeypatch.setattr(pyindex, "rebuild", lambda *_: None)
    assert labeled() == fast


@pytest.mark.parametrize("text", [
    "try:\n    import a\nexcept E:\n    from b import a\n", "if X: import a\n", "x = 1; from a import b\n", "if X: \\\nimport a\n",
    "if X:\r    import a\r", "if X:\n\x0c from a import b\n", "import z; import a\n", "from \\\n z import a\n", "\ufeffimport a\n",
    "if X:\n    from \\\nb import a\n", "def f():\n\timport a\n", "import importlib\nif X:\n import a\n",
])
def test_no_import_is_overlooked(text):
    module = pyindex.Module("m.py", text.encode())
    module.parse()
    expected = {a.asname or a.name for n in ast.walk(ast.parse(text.encode())) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert set(module.imports) == expected


@pytest.mark.parametrize("text", [
    "match q:\n    case x:\n        pass\n", "if q:\r  match q:\r    case [x, *_]:\r      pass\r", "print(x := 1)\n", "[x for x in y]\n",
    "for x in y: pass\n", "with a as (b, x): pass\n", "try: pass\nexcept E as x: pass\n", "a.b, (x, *c) = 1\n", "del x\n", "x += 1\n",
    "for z in y:\n    pass\nelse:\n    x = 1\n", "try: pass\nfinally:\n    import x\n", "f(lambda x: 1)\n",
])
def test_no_binding_is_overlooked(text):
    assert "x" in pyindex.bindings(ast.parse(text).body, text.encode())[1]


# Workers ----------------------------------------------------------------------------------------


def combined() -> tuple[dict, dict]:
    """All labeled cases as files of two trees."""
    old, new = {}, {}
    for number, (_, _, base, candidate) in enumerate(CASES):
        for target, value in ((old, base), (new, candidate)):
            for path, text in ({"tests/test_sample.py": value} if isinstance(value, str) else value).items():
                if path.startswith("tests/"):
                    target[f"tests/part{number}/{path[6:]}"] = text
    return old, new


def test_labeled_results_do_not_depend_on_workers(monkeypatch):
    trees = combined()
    alone = compare_trees(*trees)
    started = []
    monkeypatch.setattr(compare, "PARALLEL_BYTES", 0)
    monkeypatch.setattr(compare.os, "cpu_count", lambda: 3)
    monkeypatch.setattr(compare, "run_all", lambda jobs, real=compare.run_all: started.append(len(jobs)) or real(jobs))
    spread = compare_trees(*trees)
    assert started and max(started) == 3
    assert len(alone.findings) > 70
    different = [pair for pair in zip(alone.findings, spread.findings) if pair[0] != pair[1]]
    assert not different[:2] and len(alone.findings) == len(spread.findings)
    assert spread.scope == alone.scope


@pytest.fixture
def parallel(monkeypatch):
    monkeypatch.setattr(compare, "PARALLEL_BYTES", 0)
    monkeypatch.setattr(compare.os, "cpu_count", lambda: 2)
    return monkeypatch


SAMPLE = {f"tests/test_{n}.py": "def test_x():\n    assert f() == 1\n" for n in range(4)}
CHANGED = {name: text.replace("== 1", "== 2") for name, text in SAMPLE.items()}


@pytest.mark.parametrize("reply, code", [
    (Completed(0, b"", True, False), "ANALYSIS_LIMIT"),
    (Completed(-9, b"", False, True), "ANALYSIS_LIMIT"),
    (Completed(0, pickle.dumps(Stop("GIT_ERROR", "x")), False, False), "GIT_ERROR"),
])
def test_a_stopped_worker_stops_the_scan(parallel, reply, code):
    parallel.setattr(compare, "run_all", lambda jobs: [reply for _ in jobs])
    with pytest.raises(Stop) as stop:
        compare_trees(SAMPLE, CHANGED)
    assert stop.value.code == code


@pytest.mark.parametrize("output, code, error", [(b"", 1, RuntimeError), (b"", 0, EOFError), (pickle.dumps([]), 0, ValueError)])
def test_a_broken_worker_never_looks_like_a_clean_result(parallel, output, code, error):
    parallel.setattr(compare, "run_all", lambda jobs: [Completed(code, output, False, False) for _ in jobs])
    with pytest.raises(error):
        compare_trees(SAMPLE, CHANGED)


def test_a_crashed_worker_is_an_error_verdict(parallel, repo, tool):
    for name, text in SAMPLE.items():
        repo.write(name, text)
    repo.commit()
    for name, text in CHANGED.items():
        repo.write(name, text)
    tool.scan(code=5)
    parallel.setattr(compare, "run_all", lambda jobs: [Completed(1, b"", False, False) for _ in jobs])
    assert tool.scan()["verdict"] == "ERROR"


def test_workers_import_nothing_from_the_repository(repo, tool):
    """Planted modules would run if the repository were on the import path of a worker."""
    text = "".join(f"def test_{n}():\n    assert f({n}) == {n}\n\n" for n in range(9000))
    for name in ("one", "two", "three", "four"):
        repo.write(f"tests/test_{name}.py", text)
    trap = "import pathlib\npathlib.Path(__file__).with_suffix('.ran').write_text('x')\n"
    for name in ("pickle", "ast", "assertguard", "sitecustomize", "json", "typing"):
        repo.write(f"{name}.py", trap)
    repo.commit()
    for name in ("one", "two", "three", "four"):
        repo.write(f"tests/test_{name}.py", text.replace("f(7) == 7", "f(7) == 8"))
    assert 8 * len(text) > compare.PARALLEL_BYTES
    # Only the workers see this variable, because the scan itself runs in this process.
    assert tool.scan(code=5, PYTHONPATH=str(repo.path))["verdict"] == "REVIEW"
    assert not list(repo.path.glob("*.ran"))
