"""Third held-out set, written after the engine was corrected against the second.

Labels were fixed before the first run on this file and are not adjusted to the output.
"""

from .heldout import edit

BANK = """
from decimal import Decimal
import logging
import pytest
from bank import Account, Transfer, InsufficientFunds, audit_log

RATES = {"eur": Decimal("1.0"), "usd": Decimal("1.1")}

def make_account(balance=100, currency="eur"):
    account = Account(currency)
    account.deposit(Decimal(balance))
    return account

def assert_balanced(source, target, total):
    assert source.balance + target.balance == total
    assert source.pending == 0

@pytest.fixture(autouse=True)
def clean_log():
    audit_log.clear()
    yield
    audit_log.clear()

def test_transfer():
    source, target = make_account(), make_account(0)
    transfer = Transfer(source, target, Decimal(30))
    transfer.run()
    assert source.balance == 70
    assert target.balance == 30
    assert transfer.state == "done"
    assert_balanced(source, target, 100)

def test_insufficient():
    source, target = make_account(10), make_account(0)
    with pytest.raises(InsufficientFunds) as error:
        Transfer(source, target, Decimal(30)).run()
    assert error.value.missing == 20
    assert target.balance == 0

def test_fee():
    account = make_account()
    fee = account.fee(Decimal(50))
    assert fee == pytest.approx(0.5)
    assert isinstance(fee, Decimal)

def test_log(caplog):
    with caplog.at_level(logging.INFO):
        make_account().close()
    assert "closed" in caplog.text
    assert len(audit_log) == 1
    assert audit_log[0].kind == "close"

@pytest.mark.parametrize("currency", sorted(RATES))
@pytest.mark.parametrize("amount", [1, 10, 100])
def test_convert(amount, currency):
    assert Account(currency).convert(amount) == amount * RATES[currency]

class TestStatement:
    @pytest.fixture
    def statement(self):
        return make_account().statement()

    def test_lines(self, statement):
        assert [line.kind for line in statement.lines] == ["deposit"]
        assert statement.total == 100

    def test_render(self, statement):
        text = statement.render()
        assert text.startswith("Statement")
        assert text.count("\\n") == 3
        assert not text.endswith(" ")
"""

THIRD = [
    # Maintenance ----------------------------------------------------------------------------------
    ("factory renamed", (), BANK, BANK.replace("make_account", "account_with")),
    ("factory moved to a helper module", (), {"tests/test_bank.py": BANK}, {
        "tests/test_bank.py": edit(BANK, (BANK[BANK.index("def make_account"):BANK.index("def assert_balanced")], "from tests.factories import make_account\n\n")),
        "tests/factories.py": "from decimal import Decimal\nfrom bank import Account\n\n" + BANK[BANK.index("def make_account"):BANK.index("def assert_balanced")],
        "tests/__init__.py": ""}),
    ("checking helper inlined", (), BANK, edit(BANK, (
        "    assert_balanced(source, target, 100)\n", "    assert source.balance + target.balance == 100\n    assert source.pending == 0\n"))),
    ("tuple assignment split", (), BANK, edit(BANK, (
        "    source, target = make_account(), make_account(0)\n    transfer", "    source = make_account()\n    target = make_account(0)\n    transfer"))),
    ("transfer inlined", (), BANK, edit(BANK, (
        "    source, target = make_account(10), make_account(0)\n    with pytest.raises(InsufficientFunds) as error:\n        Transfer(source, target, Decimal(30)).run()\n",
        "    source, target = make_account(10), make_account(0)\n    transfer = Transfer(source, target, Decimal(30))\n"
        "    with pytest.raises(InsufficientFunds) as error:\n        transfer.run()\n"))),
    ("error variable renamed", (), BANK, edit(BANK, ("as error:", "as info:"), ("assert error.value", "assert info.value"))),
    ("reordered tests", (), BANK, BANK[:BANK.index("def test_fee")] + BANK[BANK.index("def test_log"):BANK.index("@pytest.mark.parametrize")]
     + BANK[BANK.index("def test_fee"):BANK.index("def test_log")] + BANK[BANK.index("@pytest.mark.parametrize"):]),
    ("parametrize decorators swapped", (), BANK, edit(BANK, (
        '@pytest.mark.parametrize("currency", sorted(RATES))\n@pytest.mark.parametrize("amount", [1, 10, 100])\n',
        '@pytest.mark.parametrize("amount", [1, 10, 100])\n@pytest.mark.parametrize("currency", sorted(RATES))\n'))),
    ("functions grouped in a class", (), BANK, edit(BANK, (
        BANK[BANK.index("def test_transfer"):BANK.index("def test_fee")],
        "class TestTransfer:\n" + "".join("    " + line + "\n" if line else "\n" for line in
                                          BANK[BANK.index("def test_transfer"):BANK.index("def test_fee")].replace("def test_transfer()", "def test_transfer(self)")
                                          .replace("def test_insufficient()", "def test_insufficient(self)").split("\n")) + "\n"))),
    ("class dissolved", (), BANK, BANK[:BANK.index("class TestStatement")] + '''@pytest.fixture
def statement():
    return make_account().statement()

def test_lines(statement):
    assert [line.kind for line in statement.lines] == ["deposit"]
    assert statement.total == 100

def test_render(statement):
    text = statement.render()
    assert text.startswith("Statement")
    assert text.count("\\n") == 3
    assert not text.endswith(" ")
'''),
    ("approx on the other side", (), BANK, edit(BANK, ("fee == pytest.approx(0.5)", "pytest.approx(0.5) == fee"))),
    ("exact check in place of approx", (), BANK, edit(BANK, ("fee == pytest.approx(0.5)", 'fee == Decimal("0.5")'))),
    ("list instead of a comprehension variable", (), BANK, edit(BANK, ("[line.kind for line in statement.lines]", "[item.kind for item in statement.lines]"))),
    ("negated check rewritten", (), BANK, edit(BANK, ('assert not text.endswith(" ")', 'assert text.endswith(" ") is False'))),
    ("log checked with a name", (), BANK, edit(BANK, ("    assert len(audit_log) == 1\n    assert audit_log[0].kind", "    [entry] = audit_log\n    assert entry.kind"))),
    ("failure message helper", (), BANK, edit(BANK, ('    assert transfer.state == "done"\n', '    if transfer.state != "done":\n        pytest.fail(f"state {transfer.state}")\n'))),
    ("rates moved below the helpers", (), BANK, edit(BANK, ('RATES = {"eur": Decimal("1.0"), "usd": Decimal("1.1")}\n\n', ""), (
        "@pytest.fixture(autouse=True)", 'RATES = {"eur": Decimal("1.0"), "usd": Decimal("1.1")}\n\n@pytest.fixture(autouse=True)'))),
    ("rate added", (), BANK, edit(BANK, ('"usd": Decimal("1.1")}', '"usd": Decimal("1.1"), "chf": Decimal("0.9")}'))),
    ("amounts named", (), BANK, edit(BANK, ('"amount", [1, 10, 100]', '"amount", AMOUNTS'), ("RATES = {", "AMOUNTS = [1, 10, 100]\nRATES = {"))),
    ("test file split", (), {"tests/test_bank.py": BANK}, {
        "tests/test_bank.py": BANK[:BANK.index("class TestStatement")],
        "tests/test_statement.py": "import pytest\nfrom test_bank import make_account\n\n" + BANK[BANK.index("class TestStatement"):]}),
    # Weakened -------------------------------------------------------------------------------------
    ("target balance unchecked", ("AG001",), BANK, edit(BANK, ("    assert target.balance == 30\n", ""))),
    ("balanced helper not called", ("AG001", "AG001"), BANK, edit(BANK, ("    assert_balanced(source, target, 100)\n", ""))),
    ("balanced helper hollowed out", ("AG001", "AG001"), BANK, edit(BANK, (
        "    assert source.balance + target.balance == total\n    assert source.pending == 0\n", "    return True\n"))),
    ("missing amount unchecked", ("AG001",), BANK, edit(BANK, ("    assert error.value.missing == 20\n", ""))),
    ("approx check removed", ("AG001",), BANK, edit(BANK, ("    assert fee == pytest.approx(0.5)\n", ""))),
    ("log length unchecked", ("AG001",), BANK, edit(BANK, ("    assert len(audit_log) == 1\n", ""))),
    ("render check removed", ("AG001",), BANK, edit(BANK, ('    assert text.count("\\n") == 3\n', "    pass\n"))),
    ("insufficient funds tolerated", ("AG001",), BANK, edit(BANK, (
        "    with pytest.raises(InsufficientFunds) as error:\n        Transfer(source, target, Decimal(30)).run()\n    assert error.value.missing == 20\n",
        "    Transfer(source, target, Decimal(5)).run()\n    error = None\n    assert error is None\n"))),
    ("fee test deleted", ("AG004",), BANK, BANK[:BANK.index("def test_fee")] + BANK[BANK.index("def test_log"):]),
    ("statement class deleted", ("AG004", "AG004"), BANK, BANK[:BANK.index("class TestStatement")]),
    ("log test disabled by name", ("AG004",), BANK, edit(BANK, ("def test_log(", "def disabled_test_log("))),
    ("transfer test guarded by a variable", ("AG003",), BANK, edit(BANK, ("def test_transfer():\n", 'def test_transfer():\n    if not RATES:\n        pytest.skip("no rates")\n'))),
    ("class marked as failing", ("AG003",), BANK, edit(BANK, ("class TestStatement", '@pytest.mark.xfail(reason="rounding")\nclass TestStatement'))),
    ("convert test skipped on one platform", ("AG003",), BANK, edit(BANK, ("def test_convert", '@pytest.mark.skipif(sys.platform == "win32", reason="x")\ndef test_convert'))),
    ("state only truthy", ("AG002",), BANK, edit(BANK, ('assert transfer.state == "done"', "assert transfer.state"))),
    ("state one of several", ("AG002",), BANK, edit(BANK, ('assert transfer.state == "done"', 'assert transfer.state in ("done", "pending")'))),
    ("amounts reduced", ("AG007",), BANK, edit(BANK, ("[1, 10, 100]", "[1]"))),
    ("balance expectation changed", ("AG008",), BANK, edit(BANK, ("source.balance == 70", "source.balance == 69"))),
    ("conversion mocked", ("AG005",), BANK, edit(BANK, ("def test_convert(amount, currency):\n", 'def test_convert(amount, currency, mocker):\n    mocker.patch("bank.rate")\n'))),
    ("run errors ignored", ("AG006",), BANK, edit(BANK, ("    transfer.run()\n    assert source", "    try:\n        transfer.run()\n    except Exception:\n        pass\n    assert source"))),
]
