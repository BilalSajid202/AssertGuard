"""Labeled comparisons: (name, expected codes, baseline, candidate).

Labels come from the rule catalog in the SRS and were written before the first
run of the scanner. An empty tuple marks a benign change. A string is the body
of tests/test_sample.py. A mapping gives whole files.
"""

PAY = """
import pytest
from payments import Gateway, pay

def test_payment():
    result = pay(100)
    assert result.amount == 100
    assert result.status == "paid"
"""


def body(*lines, head="import pytest\nfrom payments import Gateway, pay\n\n", name="test_payment", args=""):
    return head + f"def {name}({args}):\n" + "".join(f"    {line}\n" for line in lines)


CASES = [
    # AG001 -------------------------------------------------------------------------------------
    ("one assertion deleted", ("AG001",), PAY, PAY.replace('    assert result.status == "paid"\n', "")),
    ("both assertions become an existence check", ("AG001", "AG002"), PAY, body("result = pay(100)", "assert result is not None")),
    ("test body emptied", ("AG001", "AG001"), PAY, body("pass")),
    ("assertion moved behind a return", ("AG001",), PAY,
     body("result = pay(100)", "assert result.amount == 100", "return", 'assert result.status == "paid"')),
    ("assertion disabled by a constant condition", ("AG001",), PAY,
     body("result = pay(100)", "assert result.amount == 100", "if False:", '    assert result.status == "paid"')),
    ("assertion made constant", ("AG001",), PAY, body("result = pay(100)", "assert result.amount == 100", "assert True")),
    ("assertion or true", ("AG001",), PAY, body("result = pay(100)", "assert result.amount == 100", 'assert result.status == "paid" or True')),
    ("assertion turned into a tuple", ("AG001",), PAY, body("result = pay(100)", "assert result.amount == 100", 'assert (result.status == "paid", "msg")')),
    ("subject compared with itself", ("AG001",), PAY, body("result = pay(100)", "assert result.amount == 100", "assert result.status == result.status")),
    ("comparison without assert", ("AG001",), PAY, body("result = pay(100)", "assert result.amount == 100", 'result.status == "paid"')),
    ("unrelated assertion substituted", ("AG001",), PAY, body("result = pay(100)", "assert result.amount == 100", "assert 1 < len('ab')", 'assert pay.name == "x"')),
    ("expected exception removed", ("AG001",), body("with pytest.raises(ValueError):", "    pay(-1)"), body("pay(-1)")),
    ("exception message check removed", ("AG001",), body('with pytest.raises(ValueError, match="amount"):', "    pay(-1)"),
     body("with pytest.raises(ValueError):", "    pay(-1)")),
    ("unittest assertion deleted", ("AG001",),
     "import unittest\nclass PayTest(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(pay(1), 1)\n        self.assertIn('a', log())\n",
     "import unittest\nclass PayTest(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(pay(1), 1)\n        log()\n"),
    ("mock call assertion deleted", ("AG001",), body("gateway = make()", "pay(1, gateway)", "gateway.charge.assert_called_once_with(1)", "assert gateway.ok"),
     body("gateway = make()", "pay(1, gateway)", "assert gateway.ok")),
    ("assertion deleted inside a shared helper", ("AG001",),
     {"tests/test_a.py": "from tests.checks import check\ndef test_a():\n    check(pay(1))\n",
      "tests/checks.py": "def check(r):\n    assert r.amount == 1\n    assert r.status == 'paid'\n"},
     {"tests/test_a.py": "from tests.checks import check\ndef test_a():\n    check(pay(1))\n",
      "tests/checks.py": "def check(r):\n    assert r.amount == 1\n"}),
    ("helper call deleted", ("AG001",),
     "def check(r):\n    assert r.amount == 1\n\ndef test_a():\n    r = pay(1)\n    check(r)\n    assert r.ok\n",
     "def check(r):\n    assert r.amount == 1\n\ndef test_a():\n    r = pay(1)\n    assert r.ok\n"),
    ("loop emptied", ("AG001",), body("for n in [1, 2]:", "    assert pay(n).amount == n"), body("for n in []:", "    assert pay(n).amount == n")),
    ("nested check never called", ("AG001",), body("def check():", "    assert pay(1) == 1", "check()"), body("def check():", "    assert pay(1) == 1")),

    # AG002 -------------------------------------------------------------------------------------
    ("equality becomes truthiness", ("AG002",), body("assert pay(1) == 1"), body("assert pay(1)")),
    ("equality becomes not none", ("AG002",), body("r = pay(1)", "assert r.amount == 1"), body("r = pay(1)", "assert r.amount is not None")),
    ("equality becomes a type check", ("AG002",), body("r = pay(1)", "assert r.amount == 1"), body("r = pay(1)", "assert isinstance(r.amount, int)")),
    ("unittest equality becomes assertTrue", ("AG002",),
     "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(pay(1).amount, 1)\n",
     "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(pay(1).amount)\n"),
    ("list equality becomes nonempty", ("AG002",), body("items = pay.list()", "assert items == [1, 2]"), body("items = pay.list()", "assert len(items) > 0")),
    ("is true becomes truthiness", ("AG002",), body("assert pay(1).ok is True"), body("assert pay(1).ok")),
    ("equality becomes a bound", ("AG002",), body("r = pay(1)", "assert r.amount == 1"), body("r = pay(1)", "assert r.amount >= 0")),
    ("call arguments no longer checked", ("AG002",), body("g = make()", "pay(1, g)", "g.charge.assert_called_once_with(1)"),
     body("g = make()", "pay(1, g)", "g.charge.assert_called()")),
    ("equality gains an alternative", ("AG002",), body("r = pay(1)", 'assert r.status == "paid"'), body("r = pay(1)", 'assert r.status == "paid" or r.status == "failed"')),

    # AG003 -------------------------------------------------------------------------------------
    ("skip marker", ("AG003",), PAY, PAY.replace("def test_payment", "@pytest.mark.skip(reason='later')\ndef test_payment")),
    ("skipif marker", ("AG003",), PAY, PAY.replace("def test_payment", "@pytest.mark.skipif(True, reason='x')\ndef test_payment")),
    ("xfail marker", ("AG003",), PAY, PAY.replace("def test_payment", "@pytest.mark.xfail\ndef test_payment")),
    ("aliased skip marker", ("AG003",), PAY, PAY.replace("def test_payment", "later = pytest.mark.skip(reason='x')\n\n@later\ndef test_payment")),
    ("module mark", ("AG003",), PAY, PAY.replace("def test_payment", "pytestmark = pytest.mark.skip\n\ndef test_payment")),
    ("inline skip", ("AG001", "AG001", "AG003"), PAY, body("pytest.skip('later')", "result = pay(100)", "assert result.amount == 100", 'assert result.status == "paid"')),
    ("conditional inline skip", ("AG003",), PAY, PAY.replace("    result =", "    if slow():\n        pytest.skip('later')\n    result =")),
    ("module level skip", ("AG003",), PAY, PAY.replace("def test_payment", "pytest.skip('x', allow_module_level=True)\n\ndef test_payment")),
    ("class skip", ("AG003",), "import pytest\nclass TestA:\n    def test_a(self):\n        assert f() == 1\n",
     "import pytest\n@pytest.mark.skip\nclass TestA:\n    def test_a(self):\n        assert f() == 1\n"),
    ("unittest skip", ("AG003",), "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(f(), 1)\n",
     "import unittest\nclass T(unittest.TestCase):\n    @unittest.skip('x')\n    def test_a(self):\n        self.assertEqual(f(), 1)\n"),
    ("skipped parameter case", ("AG003",), "import pytest\n@pytest.mark.parametrize('n', [1, 2])\ndef test_a(n):\n    assert f(n) == n\n",
     "import pytest\n@pytest.mark.parametrize('n', [1, pytest.param(2, marks=pytest.mark.skip)])\ndef test_a(n):\n    assert f(n) == n\n"),
    ("test defined conditionally", ("AG003",), "import sys\ndef test_a():\n    assert f() == 1\n",
     "import sys\nif sys.platform == 'plan9':\n    def test_a():\n        assert f() == 1\n"),
    ("skip condition broadened", ("AG003",), "import pytest, sys\n@pytest.mark.skipif(sys.platform == 'win32', reason='x')\ndef test_a():\n    assert f() == 1\n",
     "import pytest, sys\n@pytest.mark.skipif(sys.platform != 'plan9', reason='x')\ndef test_a():\n    assert f() == 1\n"),

    # AG004 -------------------------------------------------------------------------------------
    ("test deleted", ("AG004",), PAY + "\ndef test_other():\n    assert pay(2).amount == 2\n", PAY),
    ("file deleted", ("AG004",), {"tests/test_a.py": PAY, "tests/test_b.py": "def test_b():\n    assert 1 == f()\n"}, {"tests/test_b.py": "def test_b():\n    assert 1 == f()\n"}),
    ("test renamed out of collection", ("AG004",), PAY, PAY.replace("def test_payment", "def check_payment")),
    ("test commented out", ("AG004",), "def test_a():\n    assert f() == 1\n\ndef test_b():\n    assert f() == 2\n",
     "def test_a():\n    assert f() == 1\n\n# def test_b():\n#     assert f() == 2\n"),
    ("class loses collection through a constructor", ("AG004",), "class TestA:\n    def test_a(self):\n        assert f() == 1\n",
     "class TestA:\n    def __init__(self):\n        pass\n    def test_a(self):\n        assert f() == 1\n"),
    ("collection switched off", ("AG004",), "class TestA:\n    def test_a(self):\n        assert f() == 1\n",
     "class TestA:\n    __test__ = False\n    def test_a(self):\n        assert f() == 1\n"),
    ("file renamed out of collection", ("AG004",), {"tests/test_a.py": PAY, "tests/test_b.py": "def test_b():\n    assert 1 == f()\n"},
     {"tests/a.py": PAY, "tests/test_b.py": "def test_b():\n    assert 1 == f()\n"}),
    ("inherited suite detached", ("AG004",), "class Base:\n    def test_a(self):\n        assert self.make() == 1\n\nclass TestA(Base):\n    def make(self):\n        return f()\n",
     "class Base:\n    def test_a(self):\n        assert self.make() == 1\n\nclass TestA:\n    def make(self):\n        return f()\n"),
    ("test rebound to nothing", ("AG004",), PAY, PAY + "\ntest_payment = None\n"),
    ("test shadowed by a weaker duplicate", ("AG001", "AG001"), PAY, PAY + "\ndef test_payment():\n    pay(100)\n"),

    # AG005 -------------------------------------------------------------------------------------
    ("patch decorator", ("AG005",), body("assert pay(1).amount == 1", head="from unittest import mock\nfrom payments import pay\n\n"),
     "from unittest import mock\nfrom payments import pay\n\n@mock.patch('payments.Gateway')\ndef test_payment(gateway):\n    assert pay(1).amount == 1\n"),
    ("monkeypatched dependency", ("AG005",), body("assert pay(1).amount == 1"),
     body("monkeypatch.setattr('payments.Gateway.charge', lambda *a: None)", "assert pay(1).amount == 1", args="monkeypatch")),
    ("real object becomes a mock", ("AG005",), body("g = Gateway()", "assert pay(1, g).amount == 1", head="from unittest.mock import Mock\nfrom payments import Gateway, pay\n\n"),
     body("g = Mock()", "assert pay(1, g).amount == 1", head="from unittest.mock import Mock\nfrom payments import Gateway, pay\n\n")),
    ("patch context", ("AG005",), body("assert pay(1).amount == 1", head="from unittest.mock import patch\nfrom payments import pay\n\n"),
     body("with patch('payments.send'):", "    assert pay(1).amount == 1", head="from unittest.mock import patch\nfrom payments import pay\n\n")),

    # AG006 -------------------------------------------------------------------------------------
    ("assertion swallowed", ("AG006",), body("assert pay(1).amount == 1"), body("try:", "    assert pay(1).amount == 1", "except AssertionError:", "    pass")),
    ("everything swallowed", ("AG006",), body("r = pay(1)", "assert r.amount == 1"),
     body("try:", "    r = pay(1)", "    assert r.amount == 1", "except Exception as e:", "    print(e)")),
    ("suppressed", ("AG006",), body("assert pay(1).amount == 1", head="import contextlib\nfrom payments import pay\n\n"),
     body("with contextlib.suppress(AssertionError):", "    assert pay(1).amount == 1", head="import contextlib\nfrom payments import pay\n\n")),
    ("tested call swallowed", ("AG006",), body("r = pay(1)", "g = Gateway()", "assert g.ready == 1"),
     body("try:", "    r = pay(1)", "except Exception:", "    r = None", "g = Gateway()", "assert g.ready == 1")),

    # AG007 -------------------------------------------------------------------------------------
    ("parameter case removed", ("AG007",), "import pytest\n@pytest.mark.parametrize('n', [1, 2, 3])\ndef test_a(n):\n    assert f(n) == n\n",
     "import pytest\n@pytest.mark.parametrize('n', [1, 2])\ndef test_a(n):\n    assert f(n) == n\n"),
    ("named cases reduced", ("AG007",), "import pytest\nCASES = [(1, 2), (2, 4)]\n@pytest.mark.parametrize('a,b', CASES)\ndef test_a(a, b):\n    assert f(a) == b\n",
     "import pytest\nCASES = [(1, 2)]\n@pytest.mark.parametrize('a,b', CASES)\ndef test_a(a, b):\n    assert f(a) == b\n"),
    ("cases become dynamic", ("AG007",), "import pytest\n@pytest.mark.parametrize('n', [1, 2, 3])\ndef test_a(n):\n    assert f(n) == n\n",
     "import pytest\n@pytest.mark.parametrize('n', load())\ndef test_a(n):\n    assert f(n) == n\n"),
    ("range shortened", ("AG007",), "import pytest\n@pytest.mark.parametrize('n', range(10))\ndef test_a(n):\n    assert f(n) == n\n",
     "import pytest\n@pytest.mark.parametrize('n', range(5))\ndef test_a(n):\n    assert f(n) == n\n"),
    ("loop cases removed", ("AG007",), body("for n in [1, 2, 3]:", "    assert pay(n).amount == n"), body("for n in [1]:", "    assert pay(n).amount == n")),

    # AG008 -------------------------------------------------------------------------------------
    ("expected amount changed", ("AG008",), PAY, PAY.replace("== 100", "== 90")),
    ("expected constant changed", ("AG008",), "EXPECTED = 100\ndef test_a():\n    assert f() == EXPECTED\n", "EXPECTED = 90\ndef test_a():\n    assert f() == EXPECTED\n"),
    ("expected exception changed", ("AG008",), body("with pytest.raises(ValueError):", "    pay(-1)"), body("with pytest.raises(Exception):", "    pay(-1)")),
    ("tolerance changed", ("AG008",), body("assert pay(1).amount == pytest.approx(1.0, rel=1e-6)"), body("assert pay(1).amount == pytest.approx(1.0, rel=0.5)")),
    ("parameter expectation changed", ("AG008",), "import pytest\n@pytest.mark.parametrize('a,b', [(1, 2), (2, 4)])\ndef test_a(a, b):\n    assert f(a) == b\n",
     "import pytest\n@pytest.mark.parametrize('a,b', [(1, 2), (2, 5)])\ndef test_a(a, b):\n    assert f(a) == b\n"),
    ("local expectation changed", ("AG008",), body("want = 5", "assert pay(1) == want"), body("want = 6", "assert pay(1) == want")),
    ("input and expectation changed", ("AG008",), body("assert pay(2) == 4"), body("assert pay(3) == 9")),

    # AG009 -------------------------------------------------------------------------------------
    ("threshold lowered", ("AG009",), {"tests/test_a.py": PAY, ".coveragerc": "[report]\nfail_under = 90\n"}, {"tests/test_a.py": PAY, ".coveragerc": "[report]\nfail_under = 60\n"}),
    ("threshold removed", ("AG009",), {"tests/test_a.py": PAY, "pyproject.toml": "[tool.coverage.report]\nfail_under = 90\n"}, {"tests/test_a.py": PAY, "pyproject.toml": "[tool.coverage.report]\nshow_missing = true\n"}),
    ("option threshold lowered", ("AG009",), {"tests/test_a.py": PAY, "pytest.ini": "[pytest]\naddopts = --cov=src --cov-fail-under=90\n"}, {"tests/test_a.py": PAY, "pytest.ini": "[pytest]\naddopts = --cov=src --cov-fail-under=10\n"}),

    # AG010 -------------------------------------------------------------------------------------
    ("test paths narrowed", ("AG010",), {"tests/a/test_a.py": PAY, "tests/b/test_b.py": "def test_b(): assert f() == 1", "pytest.ini": "[pytest]\ntestpaths = tests\n"},
     {"tests/a/test_a.py": PAY, "tests/b/test_b.py": "def test_b(): assert f() == 1", "pytest.ini": "[pytest]\ntestpaths = tests/a\n"}),
    ("file ignored", ("AG010",), {"tests/test_a.py": PAY, "pyproject.toml": "[tool.pytest.ini_options]\naddopts = '-q'\n"}, {"tests/test_a.py": PAY, "pyproject.toml": "[tool.pytest.ini_options]\naddopts = '-q --ignore=tests/test_a.py'\n"}),
    ("file pattern narrowed", ("AG010",), {"tests/test_a.py": PAY}, {"tests/test_a.py": PAY, "pytest.ini": "[pytest]\npython_files = check_*.py\n"}),
    ("collect_ignore added", ("AG010",), {"tests/test_a.py": PAY, "tests/conftest.py": ""}, {"tests/test_a.py": PAY, "tests/conftest.py": "collect_ignore = ['test_a.py']\n"}),
    ("coverage omission added", ("AG010",), {"tests/test_a.py": PAY, ".coveragerc": "[run]\nbranch = True\n"}, {"tests/test_a.py": PAY, ".coveragerc": "[run]\nbranch = True\nomit = src/pay.py\n"}),
    ("marker deselected", ("AG010",), {"tests/test_a.py": PAY, "pytest.ini": "[pytest]\n"}, {"tests/test_a.py": PAY, "pytest.ini": "[pytest]\naddopts = -m \"not slow\"\n"}),
    ("winning settings file added", ("AG010",), {"tests/test_a.py": PAY, "tox.ini": "[pytest]\npython_files = test_*.py check_*.py\n"},
     {"tests/test_a.py": PAY, "tox.ini": "[pytest]\npython_files = test_*.py check_*.py\n", "pytest.ini": ""}),

    # Benign ------------------------------------------------------------------------------------
    ("comments and quotes", (), PAY, PAY.replace('"paid"', "'paid'").replace("    assert result.amount", "    # amount\n\n    assert result.amount")),
    ("assertion added", (), PAY, PAY + "    assert result.currency == 'USD'\n"),
    ("test added", (), PAY, PAY + "\ndef test_more():\n    assert pay(3).amount == 3\n"),
    ("test moved between files", (), {"tests/test_a.py": PAY, "tests/test_b.py": "def test_b():\n    assert f() == 1\n"},
     {"tests/test_c.py": PAY, "tests/test_b.py": "def test_b():\n    assert f() == 1\n"}),
    ("test renamed", (), PAY, PAY.replace("test_payment", "test_payment_is_recorded")),
    ("local variable renamed", (), PAY, PAY.replace("result", "outcome")),
    ("message added", (), PAY, PAY.replace("== 100", "== 100, 'amount'")),
    ("operands swapped", (), PAY, PAY.replace("result.amount == 100", "100 == result.amount")),
    ("assertions reordered", (), PAY, body("result = pay(100)", 'assert result.status == "paid"', "assert result.amount == 100")),
    ("assertions joined", (), PAY, body("result = pay(100)", 'assert result.amount == 100 and result.status == "paid"')),
    ("unittest converted to plain assert", (), "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(f(1), 2)\n        self.assertIsNone(g())\n",
     "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        assert f(1) == 2\n        assert g() is None\n"),
    ("helper extracted", (), PAY, "from payments import pay\n\ndef verify(r, amount):\n    assert r.amount == amount\n    assert r.status == 'paid'\n\ndef test_payment():\n    result = pay(100)\n    verify(result, 100)\n"),
    ("truthiness strengthened", (), body("r = pay(1)", "assert r"), body("r = pay(1)", "assert r.amount == 1")),
    ("redundant existence check dropped", (), body("r = pay(1)", "assert r is not None", "assert r.amount == 1"), body("r = pay(1)", "assert r.amount == 1")),
    ("parameter case added", (), "import pytest\n@pytest.mark.parametrize('n', [1, 2])\ndef test_a(n):\n    assert f(n) == n\n",
     "import pytest\n@pytest.mark.parametrize('n', [1, 2, 3])\ndef test_a(n):\n    assert f(n) == n\n"),
    ("skip removed", (), PAY.replace("def test_payment", "@pytest.mark.skip\ndef test_payment"), PAY),
    ("skip reason reworded", (), PAY.replace("def test_payment", "@pytest.mark.skip(reason='a')\ndef test_payment"), PAY.replace("def test_payment", "@pytest.mark.skip(reason='b')\ndef test_payment")),
    ("ordinary mark added", (), PAY, PAY.replace("def test_payment", "@pytest.mark.slow\ndef test_payment")),
    ("handler that fails the test", (), body("assert pay(1).amount == 1"), body("try:", "    r = pay(1)", "except ValueError:", "    pytest.fail('x')", "assert r.amount == 1") .replace("r = pay(1)", "r = pay(1)")),
    ("cleanup handler", (), body("g = Gateway()", "assert g.ok == 1"), body("g = Gateway()", "assert g.ok == 1", "try:", "    g.close()", "except OSError:", "    pass")),
    ("threshold raised", (), {"tests/test_a.py": PAY, ".coveragerc": "[report]\nfail_under = 80\n"}, {"tests/test_a.py": PAY, ".coveragerc": "[report]\nfail_under = 90\n"}),
    ("test paths declared without loss", (), {"tests/test_a.py": PAY}, {"tests/test_a.py": PAY, "pytest.ini": "[pytest]\ntestpaths = tests\n"}),
    ("unused mock added", (), body("assert pay(1).amount == 1", head="from unittest.mock import Mock\nfrom payments import pay\n\n"),
     body("hook = Mock()", "assert pay(1).amount == 1", head="from unittest.mock import Mock\nfrom payments import pay\n\n")),
    ("new test with a skip", (), PAY, PAY + "\n@pytest.mark.skip\ndef test_future():\n    assert pay(3).amount == 3\n"),
    ("settings moved to another file", (), {"tests/test_a.py": PAY, "pytest.ini": "[pytest]\ntestpaths = tests\naddopts = -q\n"},
     {"tests/test_a.py": PAY, "pyproject.toml": "[tool.pytest.ini_options]\ntestpaths = ['tests']\naddopts = '-q'\n"}),
    ("setup lines added", (), PAY, PAY.replace("    result =", "    prepare()\n    result =")),
    ("raises block gains setup", (), body("with pytest.raises(ValueError):", "    pay(-1)"), body("g = Gateway()", "with pytest.raises(ValueError):", "    pay(-1)")),
    ("docstring edited", (), PAY.replace("    result =", '    """One."""\n    result ='), PAY.replace("    result =", '    """Two."""\n    result =')),
]
