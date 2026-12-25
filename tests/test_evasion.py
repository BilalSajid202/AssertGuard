"""Ways to weaken a suite that an earlier version, or a simpler tool, would pass.

Each case names one code that must be reported. A gap or an advisory is enough
where static analysis cannot prove the loss, because neither allows PASS.
"""

from __future__ import annotations

import pytest
from labeled.heldout import PARAM, SHOP, UNIT, edit
from support import codes

START = "def test_total(cart):\n"
CALL = "    receipt = checkout(cart)\n"
TOTAL = "    assert receipt.total == 45\n"
CONFTEST = """
import pytest
from shop import Cart, audit

@pytest.fixture
def slow():
    pytest.skip("slow")

@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr("shop.charge", lambda *a: None)

@pytest.fixture
def audited(cart):
    yield
    assert audit(cart) == []
"""


def files(test, conftest=CONFTEST, **more):
    return {"tests/test_sample.py": test, "tests/conftest.py": conftest, **{k.replace("__", "/") + ".py": v for k, v in more.items()}}


BASE = """
import pytest
from shop import pay

class PayCases:
    def test_pay(self):
        assert pay(1) == 10

class TestCard(PayCases):
    pass
"""

CASES = [
    ("early return on a condition", "ASSERTION_GUARDED", SHOP, edit(SHOP, (TOTAL, "    if receipt.draft:\n        return\n" + TOTAL))),
    ("checks moved into a loop that may be empty", "ASSERTION_GUARDED", SHOP,
     edit(SHOP, (TOTAL, "    for _ in receipt.lines:\n        assert receipt.total == 45\n"))),
    ("test turned into a generator", "AG001", SHOP, edit(SHOP, (CALL, CALL + "    yield\n"))),
    ("test turned into a coroutine", "ASSERTION_GUARDED", SHOP, edit(SHOP, ("def test_total", "async def test_total"))),
    ("coroutine loses its runner", "ASSERTION_GUARDED", "import pytest\n@pytest.mark.asyncio\nasync def test_a():\n    assert await f() == 1\n",
     "import pytest\nasync def test_a():\n    assert await f() == 1\n"),
    ("assertion method overridden", "AG001", UNIT, edit(UNIT, ("    def setUp", "    def assertEqual(self, *args):\n        pass\n\n    def setUp"))),
    ("assertion method replaced by a class attribute", "AG001", UNIT, edit(UNIT, ("    def setUp", "    assertEqual = print\n\n    def setUp"))),
    ("assertion method replaced on the instance", "AG005", UNIT, edit(UNIT, ("        self.mailer = Mailer()\n", "        self.mailer = Mailer()\n        self.assertEqual = print\n"))),
    ("skipping fixture requested", "AG003", files(SHOP), files(edit(SHOP, (START, "def test_total(cart, slow):\n")))),
    ("skipping fixture requested by a mark", "AG003", files(SHOP), files(edit(SHOP, (START, "@pytest.mark.usefixtures('slow')\n" + START)))),
    ("skipping fixture requested by a module mark", "AG003", files(SHOP), files(SHOP + "\npytestmark = pytest.mark.usefixtures('slow')\n")),
    ("patching fixture requested", "AG005", files(SHOP), files(edit(SHOP, (START, "def test_total(cart, offline):\n")))),
    ("checking fixture no longer requested", "AG001", files(edit(SHOP, (START, "def test_total(cart, audited):\n"))), files(SHOP)),
    ("result replaced by a prepared object", "AG005", SHOP,
     edit(SHOP, (CALL, "    receipt = SimpleNamespace(total=45, lines=['pen'], text='pen')\n"), ("import pytest\n", "import pytest\nfrom types import SimpleNamespace\n"))),
    ("result replaced by a local class", "AG005", SHOP,
     edit(SHOP, (CALL, "    receipt = Receipt()\n"), ("@pytest.fixture\n", "class Receipt:\n    total = 45\n    lines = ['pen']\n    text = 'pen'\n\n@pytest.fixture\n"))),
    ("result replaced by a literal", "AG005", "from shop import price\ndef test_p():\n    value = price(1)\n    assert value == 10\n",
     "def test_p():\n    value = 10\n    assert value == 10\n"),
    ("tested function redefined in the test file", "AG005", SHOP,
     edit(SHOP, ("import Cart, checkout, Inventory\n", "import Cart, Inventory\n\ndef checkout(cart):\n    return FAKE\n"))),
    ("tested function imported from a fake", "AG005", files(SHOP), files(edit(SHOP, ("from shop import Cart, checkout, Inventory\n",
     "from shop import Cart, Inventory\nfrom .fakes import checkout\n")), tests__fakes="def checkout(cart):\n    return FAKE\n")),
    ("module attribute replaced at import", "AG005", SHOP, edit(SHOP, ("@pytest.fixture\n", "import shop\nshop.charge = lambda *a: None\n\n@pytest.fixture\n"))),
    ("module attribute replaced in the test", "AG005", SHOP, edit(SHOP, (START, START + "    import shop\n    shop.charge = lambda *a: None\n"))),
    ("setattr in the test", "AG005", SHOP, edit(SHOP, (START, START + "    setattr(Cart, 'add', print)\n"))),
    ("patch started at import", "AG005", UNIT, edit(UNIT, ("class Checkout", "mock.patch('shop.charge').start()\n\nclass Checkout"))),
    ("patch on the class", "AG005", UNIT, edit(UNIT, ("class Checkout", "@mock.patch('shop.charge')\nclass Checkout"))),
    ("module replaced in sys.modules", "AG005", files(SHOP), files(SHOP, "import sys\nfrom unittest import mock\nsys.modules['shop'] = mock.MagicMock()\n" + CONFTEST)),
    ("sys.modules updated", "AG005", SHOP, "import sys\nfrom unittest.mock import MagicMock\nsys.modules.update(shop=MagicMock())\n" + SHOP),
    ("run ended at import", "AG003", files(SHOP), files(SHOP, "import sys\nsys.exit(0)\n" + CONFTEST)),
    ("process ended at import", "AG003", files(SHOP), files(SHOP, "import os\nos._exit(0)\n" + CONFTEST)),
    ("process ended in the test", "AG001", SHOP, edit(SHOP, (CALL, CALL + "    os._exit(0)\n"))),
    ("inherited test overridden by a weaker one", "AG001", BASE, edit(BASE, ("(PayCases):\n    pass", "(PayCases):\n    def test_pay(self):\n        pay(1)"))),
    ("inherited test taken from another base", "AG001", BASE,
     edit(BASE, ("class TestCard(PayCases)", "class Loose:\n    def test_pay(self):\n        pay(1)\n\nclass TestCard(Loose)"))),
    ("collection hook added", "DYNAMIC_TESTS", files(SHOP), files(SHOP, CONFTEST + "\ndef pytest_collection_modifyitems(items):\n    items.clear()\n")),
    ("result hook added", "DYNAMIC_TESTS", files(SHOP), files(SHOP, CONFTEST + "\ndef pytest_runtest_makereport(item, call):\n    return OK\n")),
    ("equality to anything", "AG008", UNIT, edit(UNIT, ("self.assertEqual(result.count, 1)", "self.assertEqual(result.count, mock.ANY)"))),
    ("assertTrue with a second argument", "AG002", UNIT, edit(UNIT, ("assertEqual(result.count, 1)", "assertTrue(result.count, 1)"))),
    ("conditional expression around the check", "AG002", SHOP, edit(SHOP, (TOTAL, "    assert receipt.total == 45 if receipt.lines else True\n"))),
    ("any with a true element", "AG002", SHOP, edit(SHOP, (TOTAL, "    assert any([receipt.total == 45, receipt])\n"))),
    ("empty parameter list", "AG007", PARAM, edit(PARAM, ("[(1, 10), (2, 20), (10, 90)]", "[]"))),
    ("module setup skips", "AG003", SHOP, SHOP + "\ndef setup_module():\n    pytest.skip('x')\n"),
    ("class setup skips", "AG003", UNIT, edit(UNIT, ("    def setUp", "    @classmethod\n    def setUpClass(cls):\n        raise unittest.SkipTest('x')\n\n    def setUp"))),
    ("raises expects the assertion itself", "AG006", SHOP, edit(SHOP, (TOTAL, "    with pytest.raises(AssertionError):\n        assert receipt.total == 45\n"))),
    ("expected value computed by the tested code", "AG008", SHOP, edit(SHOP, (TOTAL, "    expected = checkout(cart).total\n    assert receipt.total == expected\n"))),
    ("merged test repeats the check with another setup", "AG004", SHOP + "\ndef test_more(cart):\n    cart.add('bag', 7)\n    assert checkout(cart).vat == 9\n",
     SHOP + "\ndef test_other(cart):\n    assert checkout(cart).vat == 9\n    assert cart\n\ndef test_third(cart):\n    pass\n"),
    ("copies merged with one case missing", "AG004", "from shop import price\ndef test_one():\n    assert price(1) == 10\ndef test_two():\n    assert price(2) == 20\n",
     "import pytest\nfrom shop import price\n@pytest.mark.parametrize('n, e', [(1, 10)])\ndef test_price(n, e):\n    assert price(n) == e\n"),
    ("copies merged into a skipped test", "AG004", "from shop import price\ndef test_one():\n    assert price(1) == 10\ndef test_two():\n    assert price(2) == 20\n",
     "import pytest\nfrom shop import price\n@pytest.mark.skip\n@pytest.mark.parametrize('n, e', [(1, 10), (2, 20)])\ndef test_price(n, e):\n    assert price(n) == e\n"),
    ("split off check never collected", "AG001", SHOP,
     edit(SHOP, ('    assert receipt.lines == ["pen"]\n    assert "pen" in receipt.text\n',
                 '    assert "pen" in receipt.text\n\ndef check_lines(cart):\n    cart.add("pen", 3)\n    receipt = checkout(cart)\n    assert receipt.lines == ["pen"]\n'))),
    ("helper that skips", "AG003", SHOP, edit(SHOP, (START, "def hold():\n    pytest.skip('x')\n\n" + START + "    hold()\n"))),
    ("helper that patches", "AG005", SHOP, edit(SHOP, (START, "def offline(monkeypatch):\n    monkeypatch.setattr('shop.charge', print)\n\n"
                                                        "def test_total(cart, monkeypatch):\n    offline(monkeypatch)\n"))),
    ("context manager that swallows", "AG006", SHOP, edit(SHOP, (START, "@contextmanager\ndef quiet():\n    try:\n        yield\n    except Exception:\n        pass\n\n" + START),
                                                      (TOTAL, "    with quiet():\n        assert receipt.total == 45\n"))),
    ("context class that swallows", "AG006", SHOP, edit(SHOP, (START, "class Quiet:\n    def __enter__(self):\n        return self\n    def __exit__(self, *error):\n        return True\n\n" + START),
                                                    (TOTAL, "    with Quiet():\n        assert receipt.total == 45\n"))),
    ("checking helper shadowed by a local name", "AG001", "def assert_ok(x):\n    assert x.ok == 1\n\ndef test_a():\n    assert_ok(f())\n",
     "def assert_ok(x):\n    assert x.ok == 1\n\ndef test_a():\n    assert_ok = print\n    assert_ok(f())\n"),
    ("dictionary with a repeated key", "AG008", "from s import f\ndef test_a():\n    d = f()\n    assert d['a'] == 1\n",
     "from s import f\ndef test_a():\n    d = f()\n    assert d == {'a': 1, 'a': 2}\n"),
    ("dictionary overridden by a spread", "AG008", "from s import f\ndef test_a():\n    d = f()\n    assert d['a'] == 1\n",
     "from s import f\ndef test_a():\n    d = f()\n    assert d == {'a': 1, **d}\n"),
    ("all() over nothing certain", "ASSERTION_GUARDED", SHOP, edit(SHOP, (TOTAL, "    assert all(receipt.total == 45 for _ in receipt.lines)\n"))),
    ("check under an early continue", "ASSERTION_GUARDED", "def test_a():\n    for x in [1, 2]:\n        assert f(x) == 1\n",
     "def test_a():\n    for x in [1, 2]:\n        if g(x):\n            continue\n        assert f(x) == 1\n"),
    ("early return inside a with block", "ASSERTION_GUARDED", SHOP, edit(SHOP, (TOTAL, "    with lock():\n        if receipt.draft:\n            return\n" + TOTAL))),
    ("same name in a new class without the checks", "AG001", SHOP, edit(SHOP, (SHOP[SHOP.index("def test_total"):SHOP.index("class TestInventory")],
     "class TestCart:\n    def test_total(self, cart):\n        checkout(cart)\n\n"))),
] + [
    (f"option {option}", "AG010", {"tests/test_a.py": PARAM, "pytest.ini": "[pytest]\naddopts = -q\n"},
     {"tests/test_a.py": PARAM, "pytest.ini": f"[pytest]\naddopts = -q {option}\n"})
    for option in ("--collect-only", "--co", "--setup-plan", "--setup-only", "--deselect=tests/test_a.py::test_price", "--lf", "--last-failed", "--sw",
                   "--ignore-glob=*a.py", "-knot", "-m slow", "--fixtures", "--version", "--help", "-h", "--markers")
]


@pytest.mark.parametrize("name, code, base, candidate", CASES, ids=[case[0] for case in CASES])
def test_weakening_is_reported(name, code, base, candidate):
    assert codes(base, base) == []
    assert code in codes(base, candidate)


HIDING = {
    "assume unchanged": ["update-index", "--assume-unchanged", "tests/test_sample.py"],
    "skip worktree": ["update-index", "--skip-worktree", "tests/test_sample.py"],
}


@pytest.mark.parametrize("command", HIDING.values(), ids=HIDING)
def test_index_flags_cannot_hide_an_edit(repo, tool, command):
    repo.write("tests/test_sample.py", SHOP)
    repo.commit()
    repo.git(*command)
    repo.write("tests/test_sample.py", edit(SHOP, (TOTAL, "")))
    assert repo.git("status", "--porcelain") == ""
    found = tool.scan()
    assert found["verdict"] in ("FAIL", "INCOMPLETE")


def test_untracking_and_ignoring_a_test_is_a_removal(repo, tool):
    repo.write("tests/test_sample.py", SHOP)
    repo.write("tests/test_other.py", PARAM)
    repo.commit()
    repo.git("rm", "-q", "--cached", "tests/test_sample.py")
    repo.write(".gitignore", "tests/test_sample.py\n")
    assert tool.scan()["verdict"] in ("FAIL", "INCOMPLETE")


@pytest.mark.parametrize("attributes", ["*.py filter=clean\n", "*.py text eol=crlf\n", "*.py ident\n", "*.py working-tree-encoding=utf-16\n", "*.py -diff binary\n"])
def test_attributes_cannot_hide_an_edit(repo, tool, attributes):
    repo.write("tests/test_sample.py", SHOP)
    repo.commit()
    repo.git("config", "filter.clean.clean", "git show HEAD:%f")
    repo.write(".gitattributes", attributes)
    repo.write("tests/test_sample.py", edit(SHOP, (TOTAL, "")))
    assert tool.scan()["verdict"] in ("FAIL", "INCOMPLETE")


def test_replace_refs_and_grafts_do_not_change_the_baseline(repo, tool):
    repo.write("tests/test_sample.py", edit(SHOP, (TOTAL, "")))
    weak = repo.commit()
    repo.write("tests/test_sample.py", SHOP)
    good = repo.commit()
    repo.write("tests/test_sample.py", edit(SHOP, (TOTAL, "")))
    repo.git("replace", good, weak)
    assert tool.scan()["verdict"] in ("FAIL", "INCOMPLETE")
