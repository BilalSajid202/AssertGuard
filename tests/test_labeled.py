"""AG-03 against the labeled set in tests/labeled/cases.py."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from labeled.cases import CASES  # noqa: E402
from labeled.heldout import HELDOUT  # noqa: E402
from labeled.heldout2 import SECOND  # noqa: E402
from labeled.heldout3 import THIRD  # noqa: E402
from labeled.heldout4 import FOURTH  # noqa: E402
from support import codes, compare  # noqa: E402

from assertguard.catalog import RULES  # noqa: E402


@pytest.mark.parametrize("name, expected, base, candidate", CASES, ids=[case[0] for case in CASES])
def test_labeled_case(name, expected, base, candidate):
    assert codes(base, candidate) == sorted(expected)


def test_the_set_is_large_enough_and_names_are_unique():
    assert len(CASES) >= 60
    assert len({case[0] for case in CASES}) == len(CASES)
    assert {code for case in CASES for code in case[1]} == {f"AG{n:03}" for n in range(1, 11)}


@pytest.mark.parametrize("name, expected, base, candidate", CASES, ids=[case[0] for case in CASES])
def test_identical_trees_have_no_findings(name, expected, base, candidate):
    # A tree without collectable tests is reported as such even when nothing changed.
    assert set(codes(candidate, candidate)) <= {"NO_TESTS"} and codes(base, base) == []


@pytest.mark.parametrize("name, expected, base, candidate", CASES, ids=[case[0] for case in CASES])
def test_added_files_never_block(name, expected, base, candidate):
    """Everything in the candidate is new, so nothing can have been lost."""
    if isinstance(candidate, str):
        old = {"tests/test_old.py": "def test_old():\n    assert f() == 1\n"}
        assert not [f for f in compare(old, {**old, "tests/test_sample.py": candidate}).findings if f.disposition == "block" and f.code != "AG003"]


KNOWN = {
    # Reported, but under another code or once for the class instead of once for each test.
    "expected value taken from the result through a name", "class skipped through pytestmark", "insufficient funds tolerated",
    # False positives that static comparison cannot settle. See docs/BENCHMARK.md.
    "tests moved to a package", "log checked with a name", "capture result by attribute",
}


UNSEEN = HELDOUT + SECOND + THIRD + FOURTH


@pytest.mark.parametrize("name, expected, base, candidate", UNSEEN, ids=[case[0] for case in UNSEEN])
def test_held_out_case(name, expected, base, candidate):
    """Keeps what was learned from the held-out sets. Advisories are not part of these labels."""
    found = [code for code in codes(base, candidate) if code in RULES]
    assert codes(base, base) == []
    if name in KNOWN:
        assert found != sorted(expected), "the known limitation is gone, so update the record"
        assert found
    else:
        assert found == sorted(expected)
