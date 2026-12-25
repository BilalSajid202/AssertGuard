"""Precision and recall by rule on the labeled comparisons.

    python tools/precision.py [development | heldout | heldout2 | heldout3 | heldout4]

A rule code that is reported but not in the label is a false positive. A code in
the label that is not reported is a false negative. Advisories and coverage gaps
are shown for disagreeing cases but are not rules, so they are not counted.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from labeled.cases import CASES  # noqa: E402
from labeled.heldout import HELDOUT  # noqa: E402
from labeled.heldout2 import SECOND  # noqa: E402
from labeled.heldout3 import THIRD  # noqa: E402
from labeled.heldout4 import FOURTH  # noqa: E402
from support import codes  # noqa: E402

from assertguard.catalog import RULES  # noqa: E402


def measure(cases) -> tuple[dict[str, list[int]], list[str]]:
    """Return [true positives, false positives, false negatives] by rule, and the disagreements."""
    totals = {code: [0, 0, 0] for code in RULES}
    differences = []
    for name, expected, base, candidate in cases:
        found = codes(base, candidate)
        wanted, actual = Counter(c for c in expected if c in RULES), Counter(c for c in found if c in RULES)
        for number, part in enumerate((wanted & actual, actual - wanted, wanted - actual)):
            for code, amount in part.items():
                totals[code][number] += amount
        if wanted != actual:
            differences.append(f"{name}: labeled {', '.join(expected) or 'benign'}; reported {', '.join(found) or 'nothing'}")
    return totals, differences


def main() -> int:
    wanted = sys.argv[1:] or ["development", "heldout", "heldout2", "heldout3", "heldout4"]
    for title, cases in (("development", CASES), ("heldout", HELDOUT), ("heldout2", SECOND), ("heldout3", THIRD), ("heldout4", FOURTH)):
        if title not in wanted:
            continue
        totals, differences = measure(cases)
        print(f"{title}: {len(cases)} cases\n\n| Rule | True positive | False positive | False negative | Precision |")
        print("| --- | --- | --- | --- | --- |")
        for code, (true, false, missed) in totals.items():
            print(f"| {code} | {true} | {false} | {missed} | {f'{true / (true + false):.0%}' if true + false else 'n/a'} |")
        true, false = (sum(totals[code][n] for code in RULES if RULES[code].disposition == "block") for n in (0, 1))
        print(f"\nBlocking rules: {true} of {true + false} reports correct, {true / (true + false):.0%}")
        print("\nDisagreements:", *(differences or ["none"]), sep="\n- ", end="\n\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
