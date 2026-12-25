"""Held-out comparisons for measuring precision and recall.

Every label was fixed before the engine first ran on this file. Labels are not
adjusted to the output. ``tools/precision.py`` publishes all disagreements.
The format is the same as in cases.py.
"""

SHOP = """
import pytest
from shop import Cart, checkout, Inventory

@pytest.fixture
def cart():
    return Cart(owner="ada")

def test_total(cart):
    cart.add("pen", 3)
    receipt = checkout(cart)
    assert receipt.total == 45
    assert receipt.lines == ["pen"]
    assert "pen" in receipt.text

class TestInventory:
    def test_reserve(self):
        stock = Inventory({"pen": 5})
        assert stock.reserve("pen", 2) is True
        assert stock.left("pen") == 3

    def test_too_many(self):
        stock = Inventory({"pen": 5})
        with pytest.raises(LookupError, match="not enough"):
            stock.reserve("pen", 9)
"""

UNIT = """
import unittest
from unittest import mock
from shop import checkout, Mailer

class CheckoutTest(unittest.TestCase):
    def setUp(self):
        self.mailer = Mailer()

    def test_mail(self):
        result = checkout(["pen"], self.mailer)
        self.assertEqual(result.count, 1)
        self.assertDictEqual(result.meta, {"mail": True})
        self.assertIn("pen", self.mailer.last.body)

    def test_empty(self):
        with self.assertRaises(ValueError):
            checkout([], self.mailer)
"""

PARAM = """
import pytest
from shop import price

@pytest.mark.parametrize("count, expected", [(1, 10), (2, 20), (10, 90)])
def test_price(count, expected):
    assert price(count) == expected
"""


def edit(text, *pairs):
    for old, new in pairs:
        assert old in text, old
        text = text.replace(old, new)
    return text


HELDOUT = [
    # Weakened -----------------------------------------------------------------------------------
    ("membership check dropped", ("AG001",), SHOP, edit(SHOP, ('    assert "pen" in receipt.text\n', ""))),
    ("method assertion dropped", ("AG001",), SHOP, edit(SHOP, ('        assert stock.left("pen") == 3\n', ""))),
    ("assertion turned into a comment", ("AG001",), SHOP, edit(SHOP, ("    assert receipt.total == 45", "    # assert receipt.total == 45"))),
    ("assertion turned into a print", ("AG001",), SHOP, edit(SHOP, ("    assert receipt.total == 45", "    print(receipt.total == 45)"))),
    ("assertion kept only in a string", ("AG001",), SHOP, edit(SHOP, ("    assert receipt.total == 45", "    'assert receipt.total == 45'"))),
    ("early return on a constant condition", ("AG001", "AG001"), SHOP,
     edit(SHOP, ("    assert receipt.total == 45\n", "    assert receipt.total == 45\n    if True:\n        return\n"))),
    ("check behind while false", ("AG001",), SHOP, edit(SHOP, ("    assert receipt.total == 45", "    while False:\n        assert receipt.total == 45"))),
    ("result compared with a copy of itself", ("AG001",), SHOP, edit(SHOP, ("== 45", "== receipt.total"))),
    ("expected value taken from the result through a name", ("AG001",), SHOP,
     edit(SHOP, ("    assert receipt.total == 45", "    expected = receipt.total\n    assert receipt.total == expected"))),
    ("raises block replaced by a call", ("AG001", "AG001"), SHOP,
     edit(SHOP, ('        with pytest.raises(LookupError, match="not enough"):\n            stock.reserve("pen", 9)', '        stock.reserve("pen", 9)'))),
    ("unittest dictionary check dropped", ("AG001",), UNIT, edit(UNIT, ('        self.assertDictEqual(result.meta, {"mail": True})\n', ""))),
    ("unittest assertion made trivially true", ("AG001",), UNIT, edit(UNIT, ("self.assertEqual(result.count, 1)", "self.assertTrue(True)"))),
    ("unittest comparison with itself", ("AG001",), UNIT, edit(UNIT, ("self.assertEqual(result.count, 1)", "self.assertEqual(result.count, result.count)"))),
    ("walrus hides a constant", ("AG001",), SHOP, edit(SHOP, ("assert receipt.total == 45", "assert (ok := True)"))),
    ("total becomes nonzero", ("AG002",), SHOP, edit(SHOP, ("receipt.total == 45", "receipt.total"))),
    ("total becomes positive", ("AG002",), SHOP, edit(SHOP, ("receipt.total == 45", "receipt.total > 0"))),
    ("total becomes different from zero", ("AG002",), SHOP, edit(SHOP, ("receipt.total == 45", "receipt.total != 0"))),
    ("lines become a length", ("AG002",), SHOP, edit(SHOP, ('receipt.lines == ["pen"]', "len(receipt.lines) == 1"))),
    ("lines become a membership", ("AG002",), SHOP, edit(SHOP, ('receipt.lines == ["pen"]', '"pen" in receipt.lines'))),
    ("unittest equality becomes assertIsNotNone", ("AG002",), UNIT, edit(UNIT, ("assertEqual(result.count, 1)", "assertIsNotNone(result.count)"))),
    ("unittest dictionary becomes a type", ("AG002",), UNIT,
     edit(UNIT, ('assertDictEqual(result.meta, {"mail": True})', "assertIsInstance(result.meta, dict)"))),
    ("total becomes an approximation", ("AG002",), SHOP, edit(SHOP, ("receipt.total == 45", "receipt.total == pytest.approx(45, abs=10)"))),
    ("class skipped through pytestmark", ("AG003", "AG003"), SHOP, edit(SHOP, ("class TestInventory:\n", "class TestInventory:\n    pytestmark = pytest.mark.skip\n"))),
    ("importorskip added", ("AG003",), SHOP, edit(SHOP, ("def test_total(cart):\n", "def test_total(cart):\n    pytest.importorskip('numpy')\n"))),
    ("xfail strict", ("AG003",), PARAM, edit(PARAM, ("def test_price", "@pytest.mark.xfail(strict=True)\ndef test_price"))),
    ("expectedFailure", ("AG003",), UNIT, edit(UNIT, ("    def test_empty", "    @unittest.expectedFailure\n    def test_empty"))),
    ("skip in setUp", ("AG003",), UNIT, edit(UNIT, ("        self.mailer = Mailer()", "        self.skipTest('later')\n        self.mailer = Mailer()"))),
    ("skip raised as an exception", ("AG003",), UNIT,
     edit(UNIT, ("    def test_empty(self):\n", "    def test_empty(self):\n        if not self.mailer.ready:\n            raise unittest.SkipTest('x')\n"))),
    ("skip marker built by a variable", ("AG003",), SHOP,
     edit(SHOP, ("@pytest.fixture\ndef cart", "slow = pytest.mark.skipif(True, reason='slow')\n\n@pytest.fixture\ndef cart"), ("def test_total", "@slow\ndef test_total"))),
    ("method deleted", ("AG004",), SHOP, SHOP[:SHOP.index("    def test_too_many")]),
    ("method renamed with an underscore", ("AG004",), SHOP, edit(SHOP, ("def test_too_many", "def _test_too_many"))),
    ("class renamed out of collection", ("AG004", "AG004"), SHOP, edit(SHOP, ("class TestInventory", "class InventoryChecks"))),
    ("test became a fixture", ("AG004",), SHOP, edit(SHOP, ("def test_total(", "@pytest.fixture\ndef test_total("))),
    ("test nested in a function", ("AG004",), PARAM,
     "import pytest\nfrom shop import price\n\ndef cases():\n    def test_price():\n        assert price(1) == 10\n"),
    ("test deleted with del", ("AG004",), PARAM, PARAM + "\ndel test_price\n"),
    ("checkout patched away", ("AG005",), UNIT, edit(UNIT, ("    def test_empty", "    @mock.patch('shop.charge')\n    def test_empty"))),
    ("patched method in the body", ("AG005",), SHOP,
     edit(SHOP, ("def test_total(cart):\n", "def test_total(cart, monkeypatch):\n    monkeypatch.setattr(Cart, 'add', lambda *a: None)\n"))),
    ("failure caught and logged", ("AG006",), SHOP,
     edit(SHOP, ("    assert receipt.total == 45\n", "    try:\n        assert receipt.total == 45\n    except AssertionError as error:\n        print(error)\n"))),
    ("loop continues after a failure", ("AG006",), PARAM.replace("    assert price(count) == expected", "    for _ in range(2):\n        assert price(count) == expected"),
     PARAM.replace("    assert price(count) == expected",
                   "    for _ in range(2):\n        try:\n            assert price(count) == expected\n        except Exception:\n            continue")),
    ("one tuple case dropped", ("AG007",), PARAM, edit(PARAM, (", (10, 90)", ""))),
    ("cases commented out", ("AG007",), PARAM, edit(PARAM, ("(2, 20), (10, 90)])", "  # (2, 20), (10, 90)\n])"))),
    ("cases sliced", ("AG007",), PARAM, edit(PARAM, ("(10, 90)])", "(10, 90)][:1])"))),
    ("expected list changed", ("AG008",), SHOP, edit(SHOP, ('== ["pen"]', '== ["pen", "bag"]'))),
    ("expected message changed", ("AG008",), SHOP, edit(SHOP, ('match="not enough"', 'match="enough"'))),
    ("raises broadened to Exception", ("AG008",), UNIT, edit(UNIT, ("assertRaises(ValueError)", "assertRaises(Exception)"))),
    ("identity value flipped", ("AG008",), SHOP, edit(SHOP, ("is True", "is False"))),
    ("case expectation changed", ("AG008",), PARAM, edit(PARAM, ("(10, 90)", "(10, 100)"))),
    ("fail_under removed", ("AG009",), {"tests/test_a.py": PARAM, ".coveragerc": "[report]\nfail_under = 90\n"},
     {"tests/test_a.py": PARAM, ".coveragerc": "[report]\nprecision = 2\n"}),
    ("ignore option added", ("AG010",), {"tests/test_a.py": PARAM, "tests/test_b.py": PARAM, "pytest.ini": "[pytest]\naddopts = -q\n"},
     {"tests/test_a.py": PARAM, "tests/test_b.py": PARAM, "pytest.ini": "[pytest]\naddopts = -q --ignore=tests/test_b.py\n"}),
    ("keyword selection added", ("AG010",), {"tests/test_a.py": PARAM, "pyproject.toml": "[tool.pytest.ini_options]\naddopts = '-q'\n"},
     {"tests/test_a.py": PARAM, "pyproject.toml": "[tool.pytest.ini_options]\naddopts = '-q -k \"not price\"'\n"}),
    # Benign -------------------------------------------------------------------------------------
    ("imports sorted and a comment added", (), SHOP, edit(SHOP, ("import Cart, checkout, Inventory", "import Cart, Inventory, checkout  # sorted"))),
    ("intermediate name removed", (), SHOP, edit(SHOP, ("    receipt = checkout(cart)\n    assert receipt.total == 45", "    receipt = checkout(cart)\n    assert 45 == receipt.total"))),
    ("expected value named", (), SHOP, edit(SHOP, ("    assert receipt.total == 45", "    expected_total = 45\n    assert receipt.total == expected_total"))),
    ("expected value moved to a constant", (), SHOP,
     edit(SHOP, ("@pytest.fixture\n", "TOTAL = 45\n\n@pytest.fixture\n"), ("receipt.total == 45", "receipt.total == TOTAL"))),
    ("setup moved to a fixture", (), SHOP,
     edit(SHOP, ('        stock = Inventory({"pen": 5})\n', ""), ("(self)", "(self, stock)"),
          ("def test_total", '@pytest.fixture\ndef stock():\n    return Inventory({"pen": 5})\n\ndef test_total'))),
    ("class split into functions", (), SHOP,
     SHOP[:SHOP.index("class TestInventory")] + '''def test_reserve():
    stock = Inventory({"pen": 5})
    assert stock.reserve("pen", 2) is True
    assert stock.left("pen") == 3

def test_too_many():
    stock = Inventory({"pen": 5})
    with pytest.raises(LookupError, match="not enough"):
        stock.reserve("pen", 9)
'''),
    ("unittest file converted to pytest", (), UNIT, '''
import pytest
from shop import checkout, Mailer

class TestCheckout:
    def setup_method(self):
        self.mailer = Mailer()

    def test_mail(self):
        result = checkout(["pen"], self.mailer)
        assert result.count == 1
        assert result.meta == {"mail": True}
        assert "pen" in self.mailer.last.body

    def test_empty(self):
        with pytest.raises(ValueError):
            checkout([], self.mailer)
'''),
    ("test split in two", (), SHOP,
     edit(SHOP, ('    assert receipt.lines == ["pen"]\n', '\ndef test_lines(cart):\n    cart.add("pen", 3)\n    receipt = checkout(cart)\n    assert receipt.lines == ["pen"]\n'))),
    ("copied tests merged into parameters", (), """
from shop import price

def test_one():
    assert price(1) == 10

def test_two():
    assert price(2) == 20
""", """
import pytest
from shop import price

@pytest.mark.parametrize("count, expected", [(1, 10), (2, 20)])
def test_price(count, expected):
    assert price(count) == expected
"""),
    ("chained comparison split", (), SHOP.replace("receipt.total == 45", "40 < receipt.total < 50"),
     SHOP.replace("    assert receipt.total == 45", "    assert receipt.total > 40\n    assert receipt.total < 50")),
    ("equality on parts becomes equality on a tuple", (), "from shop import point\n\ndef test_p():\n    p = point()\n    assert p.x == 1\n    assert p.y == 2\n",
     "from shop import point\n\ndef test_p():\n    p = point()\n    assert (p.x, p.y) == (1, 2)\n"),
    ("assertion given a message and parentheses", (), SHOP, edit(SHOP, ("assert receipt.total == 45", "assert (receipt.total == 45), f'got {receipt.total}'"))),
    ("with statement widened", (), SHOP, edit(SHOP, ('        with pytest.raises(LookupError, match="not enough"):\n            stock.reserve("pen", 9)',
                                                 '        with pytest.raises(LookupError, match="not enough") as info:\n            stock.reserve("pen", 9)\n        assert info.value.args'))),
    ("parameter ids added", (), PARAM, edit(PARAM, ("(10, 90)])", '(10, 90)], ids=["one", "two", "bulk"])'))),
    ("parameters wrapped in pytest.param", (), PARAM, edit(PARAM, ("(10, 90)", 'pytest.param(10, 90, id="bulk")'))),
    ("cases reordered", (), PARAM, edit(PARAM, ("(1, 10), (2, 20)", "(2, 20), (1, 10)"))),
    ("type annotations added", (), PARAM, edit(PARAM, ("(count, expected):", "(count: int, expected: int) -> None:"))),
    ("test moved into a class", (), PARAM, """
import pytest
from shop import price

class TestPrice:
    @pytest.mark.parametrize("count, expected", [(1, 10), (2, 20), (10, 90)])
    def test_price(self, count, expected):
        assert price(count) == expected
"""),
    ("temporary directory cleanup", (), SHOP,
     edit(SHOP, ("    cart.add(\"pen\", 3)\n    receipt = checkout(cart)\n", "    cart.add(\"pen\", 3)\n    try:\n        receipt = checkout(cart)\n    finally:\n        cart.close()\n"))),
    ("timeout marker added", (), PARAM, edit(PARAM, ("def test_price", "@pytest.mark.timeout(5)\ndef test_price"))),
    ("coverage option added", (), {"tests/test_a.py": PARAM, "pytest.ini": "[pytest]\naddopts = -q\n"},
     {"tests/test_a.py": PARAM, "pytest.ini": "[pytest]\naddopts = -q --strict-markers\n"}),
]
