"""Replaced checks, changed skip conditions and edited moves: what may pass, what needs review and what must block."""

from __future__ import annotations

import ast

import pytest
from support import codes, compare

from assertguard.conditions import ENVIRONMENTS, applies
from assertguard.report import verdict

HEAD = "import os, sys\nimport pytest\nfrom shop import pay, refund, Order\n"


def one(base: str, candidate: str) -> list[str]:
    return codes(HEAD + base, HEAD + candidate)


def skip(condition: str, kind: str = "skipif") -> str:
    return f"@pytest.mark.{kind}({condition}, reason='x')\ndef test_a():\n    assert pay(1) == 1\n"


@pytest.mark.parametrize("before, after", [
    ("def test_a():\n    assert 'n={}'.format(pay(1)) == 'n=1'\n", "def test_a():\n    assert f'n={pay(1)}' == 'n=1'\n"),
    ("def test_a():\n    assert pay('%s-%s' % (1, 2)) == 3\n", "def test_a():\n    assert pay(f'{1}-{2}') == 3\n"),
    ("def test_a():\n    class T(object):\n        x = pay(1)\n    assert T.x == 1\n",
     "def test_a():\n    class T:\n        x = pay(1)\n    assert T.x == 1\n"),
    ("def test_a():\n    try:\n        pay(0)\n    except ValueError:\n        pass\n    else:\n        assert False\n",
     "def test_a():\n    with pytest.raises(ValueError):\n        pay(0)\n"),
    ("def test_a():\n    pytest.raises(ValueError, 'pay(0)')\n", "def test_a():\n    with pytest.raises(ValueError):\n        pay(0)\n"),
    ("def test_a():\n    d = pay(1)\n    assert len(d) == 2\n    assert 'a' in d and 'c' not in d\n",
     "def test_a():\n    d = pay(1)\n    assert list(d) == ['a', 'b']\n"),
    ("def test_a():\n    with pytest.raises(ValueError):\n        with pay(0):\n            refund(1)\n",
     "def test_a():\n    with pytest.raises(ValueError), pay(0):\n        refund(1)\n"),
    ("def test_a():\n    with pytest.raises(ValueError) as e:\n        pay(0)\n    assert 'no' in str(e.value)\n",
     "def test_a():\n    with pytest.raises(ValueError, match='no'):\n        pay(0)\n"),
    ("def test_a():\n    with pytest.warns(None):\n        x = pay(1)\n    assert x == 1\n", "def test_a():\n    x = pay(1)\n    assert x == 1\n"),
    ("def test_a():\n    d = pay(1)\n    assert 'x' not in d\n    assert dict(d) == {}\n",
     "def test_a():\n    d = pay(1)\n    assert dict(d) == {}\n"),
    (skip("sys.platform == 'win32'"), skip("os.name == 'nt'")),
    (skip("sys.version_info < (3, 12)"), skip("sys.version_info < (3, 11)")),
])
def test_equal_checks_are_not_reported(before, after):
    assert one(before, after) == []


@pytest.mark.parametrize("before, after, expected", [
    ("def test_a():\n    assert pay(1).total == 5\n", "def test_a():\n    assert Order(pay(1)).lines.total == 6\n", "AG008"),
    ("def test_a():\n    with pytest.raises(ValueError):\n        pay(0)\n",
     "def test_a():\n    with pytest.raises(ValueError):\n        run(pay, 0)\n", "AG008"),
    ("def test_a():\n    try:\n        pay(0)\n    except ValueError as e:\n        assert str(e) == 'no'\n    else:\n        assert False\n",
     "def test_a():\n    with pytest.raises(ValueError, match='no'):\n        pay(0)\n", "AG002"),
    ("def test_a():\n    assert merge_context(1) == {}\n", "def test_a():\n    assert merge_contexts(2) == {}\n", "AG008"),
    ("def test_a():\n    with pytest.raises(KeyError, match='no'):\n        pay(0)\n",
     "def test_a():\n    with pytest.raises(ValueError, match='no'):\n        pay(0)\n", "AG008"),
    (skip("sys.platform == 'win32'"), skip("not CAN['fork']"), "SKIP_CHANGED"),
])
def test_replaced_checks_need_a_review(before, after, expected):
    assert expected in one(before, after)
    assert verdict(compare(HEAD + before, HEAD + after)) == "REVIEW"


@pytest.mark.parametrize("before, after, expected", [
    # a check about something else, or one that says less, is no replacement
    ("def test_a():\n    assert pay(1) == 1\n", "def test_a():\n    assert 1 == 1\n", "AG001"),
    ("def test_a():\n    assert pay(1) == 1\n", "def test_a():\n    x = 1\n    assert x == 1\n", "AG001"),
    ("def test_a():\n    assert pay(1).total == 5\n    assert refund(1).state == 'done'\n",
     "def test_a():\n    assert pay(1).total == 5\n    assert os.sep == '/'\n", "AG001"),
    ("def test_a():\n    with pytest.raises(ValueError):\n        pay(0)\n",
     "def test_a():\n    with pytest.raises(ValueError):\n        int('x')\n", "AG001"),
    ("def test_a():\n    d = pay(1)\n    assert 'c' in d\n    assert refund(d) == 1\n",
     "def test_a():\n    d = pay(1)\n    assert refund(d) == 1\n", "AG001"),
    # a message check of one block does not stand for that of another block, and unrelated text is no message
    ("def test_a():\n" + 2 * "    with pytest.raises(ValueError) as e:\n        pay(0)\n    assert 'no' in str(e.value)\n",
     "def test_a():\n    with pytest.raises(ValueError, match='no'):\n        pay(0)\n    with pytest.raises(ValueError):\n        pay(0)\n",
     "AG001"),
    ("def test_a():\n    with pytest.raises(ValueError):\n        pay(0)\n    assert 'no' in refund(1)\n",
     "def test_a():\n    with pytest.raises(ValueError, match='no'):\n        pay(0)\n", "AG001"),
    ("def test_a():\n    with pytest.warns(UserWarning):\n        pay(1)\n",
     "def test_a():\n    with pytest.warns(None):\n        pay(1)\n", "AG001"),
    ("def test_a():\n    assert merge_context(1) == {}\n", "def test_a():\n    assert other_result(1) == {}\n", "AG001"),
    # one new check cannot replace two
    ("def test_a():\n    assert pay(1).total == 5\n    assert pay(2).total == 6\n    assert refund(3).total == 7\n",
     "def test_a():\n    assert Order(pay(9)).lines.total == 6\n", "AG001"),
    # the condition now also covers environments that ran the test
    (skip("sys.platform == 'win32'"), skip("sys.platform == 'linux'"), "AG003"),
    (skip("sys.platform == 'win32'"), skip("sys.platform != 'aix'"), "AG003"),
    (skip("sys.version_info < (3, 8)"), skip("sys.version_info < (3, 13)"), "AG003"),
    (skip("sys.platform == 'win32'"), skip("True"), "AG003"),
    (skip("sys.platform == 'win32'"), "@pytest.mark.skip\ndef test_a():\n    assert pay(1) == 1\n", "AG003"),
    (skip("CAN['fork']"), skip("CAN['fork']").replace("def", "@pytest.mark.skipif(CAN['link'], reason='y')\ndef"), "AG003"),
    (skip("sys.platform == 'win32'", "xfail"), skip("sys.platform == 'win32'"), "AG003"),
    (skip("sys.platform == 'win32'"), skip("sys.platform == 'win32'", "xfail"), "AG003"),
])
def test_lost_checks_still_block(before, after, expected):
    assert expected in one(before, after)
    assert verdict(compare(HEAD + before, HEAD + after)) == "FAIL"


BODY = "def {name}():\n    order = Order()\n    order.add('tea', 2)\n    order.add('milk', {milk})\n    order.close()\n{checks}"
CHECKS = "    assert pay(order) == 9\n    assert order.state == 'paid'\n"


def test_an_edited_move_is_compared_check_by_check():
    old = {"tests/test_a.py": HEAD + BODY.format(name="test_pay", milk=1, checks=CHECKS)}

    def moved(path: str, name: str, milk: int, checks: str) -> list[str]:
        return codes(old, {"tests/test_a.py": HEAD + "def test_other():\n    assert pay(1) == 1\n",
                           path: old["tests/test_a.py"].replace(BODY.format(name="test_pay", milk=1, checks=CHECKS), "") +
                           ("" if path.endswith("test_b.py") else "def test_other():\n    assert pay(1) == 1\n") +
                           BODY.format(name=name, milk=milk, checks=checks)})
    assert moved("tests/test_b.py", "test_pay", 1, "    assert pay(order) == 9\n") == ["AG004"]
    assert moved("tests/test_a.py", "test_paying", 1, "    assert pay(order) == 9\n") == ["AG004"]
    # The same checks after a different setup may prove something else, so the removal is never silent.
    assert moved("tests/test_b.py", "test_pay", 7, CHECKS) == ["TEST_REWRITTEN"]
    assert moved("tests/test_a.py", "test_paying", 7, CHECKS) == ["TEST_REWRITTEN"]
    assert moved("tests/test_b.py", "test_unrelated", 7, CHECKS) == ["AG004"]


ITEMS = ("tea", "milk", "bread", "cake", "jam")


def priced(name: str, item: str, price: int) -> str:
    return f"def test_{name}():\n    order = Order('{item}')\n    order.close()\n    assert pay(order) == {price}\n\n"


def prices(cases: object) -> str:
    return (f"@pytest.mark.parametrize('item, price', {cases})\ndef test_prices(item, price):\n    order = Order(item)\n"
            "    order.close()\n    assert pay(order) == price\n\n")


FIVE = "".join(priced(item, item, number) for number, item in enumerate(ITEMS, 2))


@pytest.mark.parametrize("count", range(6))
def test_merged_tests_need_one_case_each(count):
    equal = [(item, number) for number, item in enumerate(ITEMS, 2)][:count]
    assert one(FIVE, prices(equal)) == ["AG004"] * (5 - count)
    changed = [(item, number + 50) for item, number in equal]
    assert one(FIVE, prices(changed)) == ["AG004"] * (5 - count) + ["AG008"] * count
    mixed = equal[:1] + changed[1:]
    assert one(FIVE, prices(mixed)) == ["AG004"] * (5 - count) + ["AG008"] * (count - 1)


def test_every_one_of_many_missing_tests_is_reported():
    before = "".join(priced(f"old_{n}", f"item{n}", n) for n in range(300))
    after = "".join(priced(f"new_{n}", f"item{n}", n + 1) for n in range(300))
    result = compare(HEAD + before, HEAD + after)
    assert len({f.test for f in result.findings}) == 300


def test_an_existing_test_takes_only_the_cases_it_gained():
    before = FIVE + prices([("salt", 1)])
    gained = [("salt", 1), *((item, number + 50) for number, item in enumerate(ITEMS, 2))]
    assert one(before, prices(gained)) == ["AG008"] * 5
    assert one(before, prices(gained[:4])) == ["AG004"] * 2 + ["AG008"] * 3
    assert one(before, prices([("salt", 1)])) == ["AG004"] * 5


def test_two_tests_merged_into_a_longer_one():
    both = ("def test_both():\n    a = Order('tea')\n    a.close()\n    assert pay(a) == 2\n"
            "    b = Order('milk')\n    b.close()\n    assert pay(b) == {price}\n")
    assert one(priced("tea", "tea", 2) + priced("milk", "milk", 3), both.format(price=3)) == []
    assert one(priced("tea", "tea", 2) + priced("milk", "milk", 3), both.format(price=4)) == ["AG008"]


@pytest.mark.parametrize("after", [
    priced("prices", "tea", 7),  # one new test
    prices([("tea", 7)] * 5),  # five copies of one case
    priced("prices", "tea", 7) + "    assert pay(order) == 7\n" * 4,  # five copies of one check
])
def test_copies_do_not_stand_for_several_tests(after):
    assert one(FIVE, after).count("AG004") >= 4


@pytest.mark.parametrize("body, expected", [
    ("    assert pay(order)\n", "AG004"),
    ("    if order.open:\n        assert pay(order) == 2\n", "AG004"),
    ("    try:\n        assert pay(order) == 2\n    except Exception:\n        pass\n", "AG004"),
    ("    pytest.skip('later')\n    assert pay(order) == 2\n", "AG004"),
    ("    pay(order)\n", "AG004"),
])
def test_a_weaker_counterpart_does_not_excuse_a_missing_test(body, expected):
    after = "def test_tea_price():\n    order = Order('tea')\n    order.close()\n" + body
    assert expected in one(priced("tea", "tea", 2), after)


def test_a_counterpart_must_replace_most_checks():
    checks = [f"    assert order.part{n} == {n}\n" for n in range(4)]
    head = "    order = Order('tea')\n    order.close()\n"
    before = "def test_parts():\n" + head + "".join(checks)
    assert one(before, "def test_all_parts():\n" + head + "".join(checks)) == []
    assert one(before, "def test_all_parts():\n" + head + "".join(checks[:3])) == ["AG001"]
    assert one(before, "def test_all_parts():\n" + head + "".join(checks[:2])) == ["AG004"]


def test_a_missing_test_without_checks_needs_its_own_counterpart():
    before = "def test_open():\n    pay(1).open()\n\ndef test_open_twice():\n    pay(1).open()\n    pay(1).open()\n"
    assert one(before, "def test_open_it():\n    pay(1).open(5)\n") == ["AG004", "TEST_REWRITTEN"]


@pytest.mark.parametrize("before, after, expected", [
    ("box.total is box.sum", "box.amount is box.added", ["AG008"]),  # the same check under new names
    ("box.total is box.sum", "box.sum is box.sum", ["AG001"]),  # always true
    ("box.total is box.sum", "bag.amount is bag.added", ["AG001"]),  # about something else
])
def test_renamed_parts_of_a_check(before, after, expected):
    head = "def test_a():\n    box = pay(1)\n    bag = refund(1)\n    assert "
    assert one(head + before + "\n", head + after + "\n") == expected


def test_a_variable_assigned_again_does_not_hide_a_lost_check():
    before = "def test_a():\n    r = pay(1)\n    assert r.total == 1\n    r = pay(2)\n    assert r.total == 1\n"
    assert one(before, "def test_a():\n    r = pay(1)\n    assert r.total == 1\n    s = pay(2)\n    assert s.total == 1\n") == []
    assert one(before, "def test_a():\n    r = pay(2)\n    assert r.total == 1\n") == ["AG001"]
    unsure = "def test_a():\n    r = pay(1)\n    if refund(1):\n        r = pay({n})\n    assert r.total == 1\n"
    assert one(unsure.format(n=2), unsure.format(n=2)) == []


def test_repeated_checks_fold_only_into_enough_cases():
    old = "def test_a():\n" + "".join(f"    r = pay({n})\n    assert r.total == {n}\n" for n in range(4))
    new = "@pytest.mark.parametrize('n', [{}])\ndef test_a(n):\n    r = pay(n)\n    assert r.total == n\n"
    assert "AG001" not in one(old, new.format("0, 1, 2, 3"))
    assert "AG001" in one(old, new.format("0, 1"))


def test_typing_protocols_do_not_redefine_assertions():
    stub = "class Checks({}):\n    def assertEqual(self, a, b): ...\n"
    base = "def test_a():\n    assert pay(1) == 1\n"
    assert one(base, "from typing import Protocol\n" + stub.format("Protocol") + base) == []
    assert "AG001" in one(base, stub.format("Base") + base)


@pytest.mark.parametrize("text, count", [
    ("sys.platform.startswith('win') or sys.version_info[:2] < (3, 7)", None), ("not hasattr(os, 'fork')", None),
    ("platform.python_implementation() == 'PyPy'", len(ENVIRONMENTS) // 2), ("sys.version_info >= (3,)", len(ENVIRONMENTS)),
    ("sys.version_info[0] == 2", 0), ("os.name == 'nt' and sys.platform != 'win32'", 0),
])
def test_environments_of_a_condition(text, count):
    found = applies(ast.parse(text, mode="eval").body, None)
    assert found is not None and 0 <= len(found) <= len(ENVIRONMENTS)
    assert count is None or len(found) == count


@pytest.mark.parametrize("text", ["READY", "find_spec('x') is None", "sys.maxsize > 1", "os.environ['CI']", "1 / 0", "[][3]", "'a' < 1", "f'{x}'"])
def test_unknown_conditions_are_not_guessed(text):
    assert applies(ast.parse(text, mode="eval").body, None) is None
