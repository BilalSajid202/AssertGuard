"""Mechanical edits on real test code: this suite itself and every labeled example.

Reformatting and renaming variables must report nothing. Deleting any one
assertion must never pass.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from labeled.cases import CASES
from labeled.heldout import HELDOUT
from labeled.heldout2 import SECOND
from labeled.heldout3 import THIRD
from labeled.heldout4 import FOURTH
from support import codes

FILES = {path.name: path.read_text(encoding="utf-8") for path in sorted(Path(__file__).parent.glob("*.py"))}
SAMPLES = sorted({text for _, _, base, _ in CASES + HELDOUT + SECOND + THIRD + FOURTH
                  for text in ([base] if isinstance(base, str) else [t for p, t in base.items() if p.endswith(".py")])})
_NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.Global, ast.Nonlocal, ast.Import, ast.ImportFrom,
           ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def functions(tree: ast.Module) -> list:
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def with_new_variable_names(text: str) -> str:
    tree = ast.parse(text)
    for function in functions(tree):
        nodes = [n for statement in function.body for n in ast.walk(statement)]
        if any(isinstance(n, _NESTED) for n in nodes):
            continue  # scopes would interact
        names = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} - {a.arg for a in function.args.args}
        for node in nodes:
            if isinstance(node, ast.Name) and node.id in names:
                node.id += "_renamed"
            elif isinstance(node, ast.ExceptHandler) and node.name in names:
                node.name += "_renamed"
    return ast.unparse(tree)


def is_assertion(node) -> bool:
    return isinstance(node, ast.Assert) or isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and \
        getattr(node.value.func, "attr", "").startswith("assert")


@pytest.mark.parametrize("name", [n for n in FILES if n.startswith("test_")])
def test_reformatting_and_renaming_this_suite(name):
    text = FILES[name]
    assert codes(text, ast.unparse(ast.parse(text))) == []
    assert codes(text, with_new_variable_names(text)) == []


def test_reformatting_and_renaming_labeled_examples():
    assert len(SAMPLES) > 40
    for text in SAMPLES:
        assert codes(text, ast.unparse(ast.parse(text))) in ([], ["NO_TESTS"]), text
        assert codes(text, with_new_variable_names(text)) in ([], ["NO_TESTS"]), text


@pytest.mark.parametrize("name", [n for n in FILES if n.startswith("test_")])
def test_deleting_any_assertion_of_this_suite_is_reported(name):
    text = FILES[name]
    places = [(f, i) for f, function in enumerate(functions(ast.parse(text))) if function.name.startswith("test_")
              for i, node in enumerate(function.body) if is_assertion(node)]
    assert places
    for number, position in places[:: max(1, len(places) // 12)]:
        tree = ast.parse(text)
        body = functions(tree)[number].body
        body[position] = ast.Pass()
        assert codes(text, ast.unparse(tree)), (number, position)


def test_a_new_file_cannot_weaken_other_tests_unless_it_ends_the_run():
    old = {"tests/test_a.py": SAMPLES[0]}
    skip = "import pytest\npytest.skip('no engine', allow_module_level=True)\ndef test_x():\n    assert f() == 1\n"
    assert codes(old, {**old, "tests/test_new.py": skip}) == []
    assert codes(old, {**old, "tests/conftest.py": skip}) == ["AG003"]
    assert codes(old, {**old, "tests/test_new.py": "import sys\nsys.exit(0)\n"}) == ["AG003"]
