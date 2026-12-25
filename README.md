# AssertGuard

**Did a change to the test suite remove evidence that a business requirement still holds?**

A payment test checks the amount and the status. A change replaces both assertions with a check that
the result exists. The suite still passes. AssertGuard reports what was lost.

```text
> assertguard scan --profile review
assertguard scan: FAIL
coverage complete: yes
codes: AG001, AG002
findings: 2

AG001 block: An assertion was removed without a matched replacement.
  kind: equality removed
  file: tests/test_payment.py
  test: tests/test_payment.py::test_payment
  baseline lines: 7
```

It is a local command line for Python test suites that use pytest or unittest. It has no runtime
dependencies, never contacts a network and never runs repository code during a scan.

| Command | What it does |
| --- | --- |
| `assertguard scan --profile review` | Compares tests and test settings with the merge base, statically |
| `assertguard replay --profile review` | Runs the scan, then the protected tests against the changed code in an isolated container |

Exit codes: 0 PASS, 1 FAIL, 2 INVALID, 3 INCOMPLETE, 4 ERROR, 5 REVIEW, 130 interrupted.
Only exit 0 for the exact operation and scope requested is success.

**Status: beta.** On open-source projects it had never seen, 43% of the blocking reports were false alarms.
Use it as advice for a reviewer, not as a required check. See the
[benchmark record](https://github.com/BilalSajid202/AssertGuard/blob/main/docs/BENCHMARK.md).

## Start

1. Run `python -m pip install assertguard` in a virtual environment. For machines without internet, see [Operations](https://github.com/BilalSajid202/AssertGuard/blob/main/docs/OPERATIONS.md) for the offline bundle.
2. Copy [examples/profiles/review.json](https://github.com/BilalSajid202/AssertGuard/blob/main/examples/profiles/review.json) to your profile directory:
   `%APPDATA%\assertguard\profiles\` on Windows, `~/.config/assertguard/profiles/` on Linux,
   `~/Library/Application Support/assertguard/profiles/` on macOS.
3. Run `assertguard scan --profile review` in the work tree.

The policy lives outside the repository on purpose. A change under review cannot edit the rules that review it.

## Documents

- [Operations](https://github.com/BilalSajid202/AssertGuard/blob/main/docs/OPERATIONS.md): installation, profiles, waivers, the runner, recovery, limitations
- [Rule catalog](https://github.com/BilalSajid202/AssertGuard/blob/main/docs/RULES.md)
- [Acceptance record](https://github.com/BilalSajid202/AssertGuard/blob/main/docs/ACCEPTANCE.md) and [benchmark record](https://github.com/BilalSajid202/AssertGuard/blob/main/docs/BENCHMARK.md)
- [Specification](https://github.com/BilalSajid202/AssertGuard/blob/main/AssertGuard-SRS.md) and [implementation plan](https://github.com/BilalSajid202/AssertGuard/blob/main/docs/PLAN.md)

## Development

```text
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest -n 4
```

Container tests need a local Docker engine and an image with Python and pytest, named by
`ASSERTGUARD_TEST_IMAGE` (default `assertguard-dev:3.12`). They are skipped when it is missing.

## License

[MIT](https://github.com/BilalSajid202/AssertGuard/blob/main/LICENSE)
