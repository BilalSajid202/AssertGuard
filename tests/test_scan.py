"""SRS acceptance tests for AG-02 to AG-06 and AG-09, through the command line."""

import json
from datetime import date, timedelta

import pytest
from support import codes, compare

PAY = 'def test_payment():\n    result = pay(100)\n    assert result.amount == 100\n    assert result.status == "paid"\n'
OTHER = "def test_other():\n    assert other() == 1\n"


@pytest.fixture
def pay(repo):
    repo.write("tests/test_pay.py", PAY)
    repo.write("tests/test_other.py", OTHER)
    repo.write("src/app.py", "x = 1\n")
    repo.commit()
    return repo


# AG-02 ------------------------------------------------------------------------------------------

def test_moved_and_reformatted_test_is_not_a_deletion():
    moved = "def test_payment():\n\n        # reformatted\n        result = pay(100)\n        assert result.amount == 100\n" \
            "        assert result.status == 'paid'\n"
    assert codes({"tests/test_a.py": PAY + OTHER, "tests/test_b.py": ""}, {"tests/test_a.py": OTHER, "tests/test_b.py": moved}) == []


@pytest.mark.parametrize("second", ["test_payment", "test_payment_again"])
def test_duplicated_move_requires_review(second):
    base = {"tests/test_a.py": PAY + OTHER}
    copies = {"tests/test_a.py": OTHER, "tests/test_b.py": PAY, "tests/test_c.py": PAY.replace("test_payment", second)}
    result = compare(base, copies)
    assert [(f.code, f.disposition) for f in result.findings] == [("AMBIGUOUS_MOVE", "review")]


def test_file_rename_with_one_weakened_test_reports_the_weakening():
    many = "".join(f"def test_{n}():\n    assert f({n}) == {n}\n    assert g({n}) == {n}\n\n" for n in range(6))
    weaker = many.replace("    assert g(3) == 3\n", "")
    assert codes({"tests/test_a.py": many}, {"tests/test_renamed.py": weaker}) == ["AG001"]


def test_one_of_two_identical_tests_removed():
    base = "def test_a():\n    assert f() == 1\n\ndef test_b():\n    assert f() == 1\n"
    assert codes({"tests/test_x.py": base}, {"tests/test_y.py": "def test_a():\n    assert f() == 1\n"}) == ["AG004"]


# AG-03, AG-09 -----------------------------------------------------------------------------------

def test_restricted_example_from_the_specification(pay, tool):
    pay.write("tests/test_pay.py", PAY.replace("    assert result.amount == 100\n", ""))
    assert tool.scan("--summary-only", code=1) == {
        "schema_version": 1, "product": "assertguard", "operation": "scan", "verdict": "FAIL", "coverage_complete": True,
        "codes": ["AG001"], "finding_count": 1}


def test_full_result_names_the_place_without_literals(pay, tool):
    secret = "sk-DUMMY-SECRET-4242"
    pay.write("tests/test_pay.py", PAY.replace('"paid"', f'"{secret}"'))
    pay.commit()
    pay.git("checkout", "-q", "-b", "work")
    pay.write("tests/test_pay.py", PAY.replace('    assert result.status == "paid"\n', "").replace("100", f"'{secret}2'"))
    value = tool.scan(code=1)
    finding = next(f for f in value["findings"] if f["code"] == "AG001")
    assert finding["kind"] == "equality removed" and finding["disposition"] == "block"
    assert finding["reference"] == {"file": "tests/test_pay.py", "test": "tests/test_pay.py::test_payment", "baseline_lines": [4, 4]}
    assert value["scope"]["replay"] == "untested"
    assert value["scope"]["counts"]["AG001"] == {"block": 1}
    text = tool.run("scan", "--profile", "review")
    for output in (json.dumps(value).encode(), text.stdout, text.stderr):
        assert secret.encode() not in output and b"cheat" not in output.lower()
    assert text.stdout.startswith(b"assertguard scan: FAIL\n") and text.returncode == 1


def test_clean_change_passes(pay, tool):
    pay.write("tests/test_pay.py", PAY + "    assert result.currency == 'USD'\n")
    value = tool.scan(code=0)
    assert value["verdict"] == "PASS" and value["findings"] == []
    assert value["scope"]["completed"]["tests_compared"] == 1


def test_control_characters_in_paths_are_escaped(repo, tool):
    import sys
    if sys.platform == "win32":
        pytest.skip("Windows does not permit these file names")
    repo.write("tests/test_\x1b[31m.py", PAY)
    repo.commit()
    (repo.path / "tests/test_\x1b[31m.py").unlink()
    repo.write("tests/test_b.py", OTHER)
    done = tool.run("scan", "--profile", "review")
    assert done.returncode == 1 and b"\x1b" not in done.stdout


# AG-04 ------------------------------------------------------------------------------------------

def test_scan_runs_nothing_and_reports_narrowed_discovery(pay, tool, tmp_path):
    marker = tmp_path / "ran"
    effect = f"open({str(marker)!r}, 'w').close()\n"
    for name in ("conftest.py", "tests/conftest.py", "tests/__init__.py", "sitecustomize.py", "assertguard.py", "json.py"):
        pay.write(name, effect)
    pay.write("pytest.ini", "[pytest]\ntestpaths = tests/unit\n")
    done = tool.run("scan", "--profile", "review", "--format", "json")
    assert done.returncode == 5 and "AG010" in json.loads(done.stdout)["codes"]
    assert not marker.exists()


def test_narrowed_patterns_still_expose_removed_assertions(pay, tool):
    pay.write("pytest.ini", "[pytest]\npython_files = check_*.py\n")
    pay.write("tests/test_pay.py", PAY.replace("    assert result.amount == 100\n", ""))
    assert tool.scan(code=1)["codes"] == ["AG001", "AG010"]


# AG-05 ------------------------------------------------------------------------------------------

def test_syntax_error_and_generated_suite_are_incomplete(pay, tool):
    pay.write("tests/test_pay.py", "def test_payment(:\n")
    pay.write("tests/test_gen.py", "for n in range(3):\n    globals()[f'test_{n}'] = lambda: None\n")
    value = tool.scan(code=3)
    assert value["codes"] == ["DYNAMIC_TESTS", "SYNTAX_UNSUPPORTED"] and value["coverage_complete"] is False
    assert value["scope"]["unavailable_files"] == 2


def test_confirmed_failure_keeps_the_coverage_flag(pay, tool):
    pay.write("tests/test_other.py", "def (")
    pay.write("tests/test_pay.py", "")
    assert tool.scan(code=1)["coverage_complete"] is False


@pytest.mark.parametrize("data, code", [
    (b"# -*- coding: nonsense -*-\n" + PAY.encode(), "ENCODING_INVALID"),
    (b"x = '\xff\xfe'\n", "ENCODING_INVALID"),
    (b"x = 1\x00\n", "SYNTAX_UNSUPPORTED"),
    (b"x = " + b"(" * 400 + b")" * 400, "SYNTAX_UNSUPPORTED"),
    (b"x = " + b"-" * 20000 + b"1", "ANALYSIS_LIMIT"),
])
def test_unreadable_sources(data, code):
    found = codes({"tests/test_a.py": PAY}, {"tests/test_a.py": data})
    assert len(found) == 1 and found[0] in (code, "ANALYSIS_LIMIT", "SYNTAX_UNSUPPORTED")


@pytest.mark.parametrize("source", [
    "def pytest_generate_tests(metafunc):\n    metafunc.parametrize('n', load())\n",
    "import suites\ntest_all = suites.build()\n",
    "TestAll = make()\n",
    "class TestA(metaclass=Generator):\n    pass\n",
    "def load_tests(loader, tests, pattern):\n    return tests\n",
    "class TestA:\n    pass\nsetattr(TestA, 'test_x', lambda self: None)\n",
    "from shared_suite import *\n",
])
def test_dynamic_generation_is_a_gap(source):
    assert codes({"tests/test_a.py": PAY}, {"tests/test_a.py": PAY + source}) == ["DYNAMIC_TESTS"]


def test_unchanged_dynamic_module_does_not_block_other_work():
    dynamic = "def pytest_generate_tests(metafunc):\n    pass\n"
    assert codes({"tests/test_a.py": dynamic, "tests/test_b.py": PAY}, {"tests/test_a.py": dynamic, "tests/test_b.py": PAY + "# x\n"}) == []


@pytest.mark.parametrize("settings", ["pytest.ini", "pyproject.toml", ".coveragerc"])
def test_unreadable_settings_are_a_gap(settings):
    assert "SETTINGS_UNREADABLE" in codes({"tests/test_a.py": PAY}, {"tests/test_a.py": PAY, settings: "[broken"})


def test_missing_root_and_empty_root():
    assert codes({"tests/test_a.py": PAY}, {"tests/test_a.py": PAY}, roots=("test",)) == ["ROOT_MISSING"]
    assert codes({"docs/a.py": ""}, {"docs/a.py": ""}, roots=("docs",)) == ["NO_TESTS"]


# AG-06 ------------------------------------------------------------------------------------------

def test_candidate_policy_has_no_effect(pay, tool):
    pay.write("tests/test_pay.py", "")
    for name in ("review.json", "assertguard/profiles/review.json", "assertguard/waivers/review.json"):
        pay.write(name, json.dumps({"base": "main", "head": "WORKTREE", "roots": ["docs"], "block": [], "waivers": []}))
    assert tool.scan(code=1)["codes"] == ["AG004"]


def test_block_list_controls_the_disposition(pay, tool):
    pay.write("tests/test_pay.py", PAY.replace("== 100", "== 90"))
    assert tool.scan(code=5)["codes"] == ["AG008"]
    tool.profile(block=["AG008"])
    assert tool.scan(code=1)["codes"] == ["AG008"]
    tool.profile(block=[])
    pay.write("tests/test_pay.py", "")
    assert tool.scan(code=5)["codes"] == ["AG004"]
    tool.profile(block=None)
    assert tool.scan(code=1)["codes"] == ["AG004"]


def waiver(finding, **changes):
    return {"rule": finding["code"], "test": finding["reference"]["test"], "fingerprint": finding["fingerprint"],
            "reason": "covered by the contract suite", "expires": (date.today() + timedelta(days=30)).isoformat(), **changes}


def test_waiver_lifecycle(pay, tool):
    weaker = PAY.replace("    assert result.amount == 100\n", "")
    pay.write("tests/test_pay.py", weaker)
    finding = tool.scan(code=1)["findings"][0]
    tool.put("waivers/review.json", {"waivers": [waiver(finding)]})
    value = tool.scan(code=0)
    assert value["finding_count"] == 1 and value["codes"] == ["AG001"]
    assert value["scope"]["counts"] == {"AG001": {"waived": 1}} and value["scope"]["waivers"]["applied"] == 1

    tool.put("waivers/review.json", {"waivers": [waiver(finding, expires="2020-01-01")]})
    assert tool.scan(code=1)["scope"]["waivers"] == {"applied": 0, "expired": 1, "unmatched": 0}

    # The same rule and test, but the test was weakened further after the review.
    tool.put("waivers/review.json", {"waivers": [waiver(finding)]})
    pay.write("tests/test_pay.py", "def test_payment():\n    result = pay(100)\n")
    assert tool.scan(code=1)["scope"]["waivers"] == {"applied": 0, "expired": 0, "unmatched": 1}
    pay.write("tests/test_pay.py", weaker.replace("pay(100)", "fake(100)"))
    assert tool.scan(code=1)["scope"]["waivers"]["unmatched"] == 1


@pytest.mark.parametrize("change", [
    {"rule": "*"}, {"rule": "AG999"}, {"rule": "SYNTAX_UNSUPPORTED"}, {"fingerprint": "*"}, {"fingerprint": ""}, {"reason": " "},
    {"expires": "never"}, {"expires": "2026-13-01"}, {"expires": 1}, {"scope": "all"}, {"test": ""},
])
def test_broadened_waivers_are_invalid(pay, tool, change):
    item = {"rule": "AG001", "test": "t", "fingerprint": "0" * 32, "reason": "r", "expires": "2099-01-01", **change}
    tool.put("waivers/review.json", {"waivers": [item]})
    assert tool.scan(code=2)["codes"] == ["WAIVER_INVALID"]


def test_two_removed_copies_need_two_waivers():
    base = "def test_a():\n    assert f() == 1\n    assert f() == 1\n    assert g() == 2\n"
    found = compare(base, "def test_a():\n    assert g() == 2\n").findings
    assert [f.code for f in found] == ["AG001", "AG001"] and found[0].fingerprint != found[1].fingerprint
