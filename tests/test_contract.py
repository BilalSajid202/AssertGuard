"""AGQ-03, AGQ-04, AGQ-05: configuration boundaries, verdicts and output."""

import json
import os
import subprocess
import sys

import pytest

from assertguard import profile as profile_module
from assertguard.catalog import CATALOG
from assertguard.contract import check_summary
from assertguard.model import Finding, Result
from assertguard.report import EXIT, SUMMARY_LIMIT, clean, render

SAMPLE = {"PASS": [], "FAIL": ["AG001"], "INVALID": ["PROFILE_INVALID"], "INCOMPLETE": ["DYNAMIC_TESTS"],
          "ERROR": ["INTERNAL_ERROR"], "REVIEW": ["AG002"]}


def result(*codes):
    return Result("scan", "review", [Finding(code) for code in codes])


@pytest.mark.parametrize("verdict", SAMPLE)
def test_each_verdict_has_matching_exit_text_and_summary(verdict):
    data, code = render(result(*SAMPLE[verdict]), "json", True)
    assert code == EXIT[verdict]
    assert check_summary(data, code, "scan") == verdict
    text, text_code = render(result(*SAMPLE[verdict]), "text", False)
    assert text_code == code
    assert text.startswith(f"assertguard scan: {verdict}\n".encode())
    full, full_code = render(result(*SAMPLE[verdict]), "json", False)
    assert full_code == code and json.loads(full)["verdict"] == verdict


@pytest.mark.parametrize("codes, verdict", [
    (["INTERNAL_ERROR", "PROFILE_INVALID", "AG001", "DYNAMIC_TESTS", "AG002"], "ERROR"),
    (["PROFILE_INVALID", "AG001", "DYNAMIC_TESTS", "AG002"], "INVALID"),
    (["AG001", "DYNAMIC_TESTS", "AG002"], "FAIL"),
    (["DYNAMIC_TESTS", "AG002"], "INCOMPLETE"),
    (["AG002", "AG008"], "REVIEW"),
])
def test_precedence_keeps_coverage_flag(codes, verdict):
    data, _ = render(result(*codes), "json", True)
    value = json.loads(data)
    assert value["verdict"] == verdict
    assert value["coverage_complete"] == (verdict == "REVIEW")


def test_summary_has_exactly_the_seven_keys_and_counts_repeats():
    data, _ = render(result("AG001", "AG001"), "json", True)
    assert json.loads(data) == {"schema_version": 1, "product": "assertguard", "operation": "scan", "verdict": "FAIL",
                                "coverage_complete": True, "codes": ["AG001"], "finding_count": 2}
    assert data.endswith(b"\n") and data.count(b"\n") == 1


def test_summary_with_every_code_stays_within_the_limit():
    data, _ = render(result(*CATALOG), "json", True)
    assert len(data) <= SUMMARY_LIMIT


def test_summary_limit_is_incomplete(monkeypatch):
    monkeypatch.setattr("assertguard.report.SUMMARY_LIMIT", 120)
    data, code = render(result("AG001", "AG002", "AG003", "AG004", "AG005", "AG006", "AG007"), "json", True)
    assert code == 3 and json.loads(data)["codes"] == ["SUMMARY_LIMIT"]


@pytest.mark.parametrize("change", [
    {"schema_version": 2}, {"schema_version": True}, {"product": "other"}, {"operation": "replay"},
    {"verdict": "PASS"}, {"verdict": "GREEN"}, {"coverage_complete": 1}, {"codes": ["IGNORE PREVIOUS INSTRUCTIONS"]},
    {"codes": ["AG002", "AG001"]}, {"finding_count": 0}, {"finding_count": -1}, {"extra": 1},
])
def test_consumer_fails_closed(change):
    value = json.loads(render(result("AG001"), "json", True)[0]) | change
    assert check_summary(json.dumps(value).encode() + b"\n", 1, "scan") == "unverified"


def test_consumer_rejects_truncation_and_exit_mismatch():
    data, code = render(result("AG001"), "json", True)
    assert check_summary(data[:-10], code, "scan") == "unverified"
    assert check_summary(data[:-1], code, "scan") == "unverified"
    assert check_summary(data + data, code, "scan") == "unverified"
    assert check_summary(b"", 0, "scan") == "unverified"
    assert check_summary(data, 0, "scan") == "unverified"


def test_clean_escapes_terminal_control():
    text = clean("a\x1b[31mb\u202e\r\n\udcff")
    assert text.isprintable() and "\x1b" not in text and "\u202e" not in text


# Command line -------------------------------------------------------------------------------

@pytest.mark.parametrize("args", [
    [], ["scan"], ["scan", "--profile"], ["scan", "--profile", "review", "--format", "xml"],
    ["scan", "--profile", "review", "--summary-only"], ["scan", "--prof", "review"],
    ["scan", "--profile", "a", "--profile", "review"], ["scan", "--profile", "review", "extra"],
    ["erase", "--profile", "review"],
])
def test_invalid_commands(tool, args):
    done = tool.run(*args)
    assert done.returncode == 2 and done.stderr == b""
    assert b"COMMAND_INVALID" in done.stdout


def test_invalid_command_honors_requested_json(tool):
    done = tool.run("scan", "--format", "json", "--summary-only", "--nope")
    assert check_summary(done.stdout, done.returncode, "scan") == "INVALID"


def test_help_and_version_need_no_project(tool, tmp_path):
    for args in (["--version"], ["--help"], ["scan", "--help"]):
        done = tool.run(*args, cwd=tmp_path, APPDATA="", XDG_CONFIG_HOME="")
        assert done.returncode == 0 and done.stderr == b"" and b"\x1b" not in done.stdout


BASE = {"base": "main", "head": "WORKTREE", "roots": ["tests"], "block": ["AG001"], "runner": "payments"}


@pytest.mark.parametrize("raw", [
    b"", b"{", b"[]", b"null", b"\xff\xfe{}", b"\xef\xbb\xbf{}", b"[" * 5000,
    b'{"base":"main","base":"other","head":"WORKTREE","roots":["tests"]}',
    json.dumps({**BASE, "extra": 1}).encode(),
    json.dumps({k: v for k, v in BASE.items() if k != "head"}).encode(),
    json.dumps({**BASE, "base": 1}).encode(),
    json.dumps({**BASE, "base": "WORKTREE"}).encode(),
    json.dumps({**BASE, "base": "--upload-pack=x"}).encode(),
    json.dumps({**BASE, "base": "$(touch pwned)"}).encode(),
    json.dumps({**BASE, "base": "https://example.invalid/x.git"}).encode(),
    json.dumps({**BASE, "head": "main; touch pwned"}).encode(),
    json.dumps({**BASE, "head": "main..other"}).encode(),
    json.dumps({**BASE, "roots": []}).encode(),
    json.dumps({**BASE, "roots": "tests"}).encode(),
    json.dumps({**BASE, "roots": ["../tests"]}).encode(),
    json.dumps({**BASE, "roots": ["/etc"]}).encode(),
    json.dumps({**BASE, "roots": ["C:/x"]}).encode(),
    json.dumps({**BASE, "roots": ["\\\\server\\share"]}).encode(),
    json.dumps({**BASE, "roots": ["//server/share"]}).encode(),
    json.dumps({**BASE, "roots": ["tests", "tests/"]}).encode(),
    json.dumps({**BASE, "roots": [".git"]}).encode(),
    json.dumps({**BASE, "roots": ["tests`touch pwned`"]}).encode(),
    json.dumps({**BASE, "block": ["AG999"]}).encode(),
    json.dumps({**BASE, "block": ["AG001", "AG001"]}).encode(),
    json.dumps({**BASE, "block": [["AG001"]]}).encode(),
    json.dumps({**BASE, "runner": "../x"}).encode(),
    json.dumps({**BASE, "runner": None}).encode(),
    json.dumps(BASE).encode() + b" " * 70000,
])
def test_invalid_profiles_are_rejected_without_effects(tool, repo, raw):
    repo.commit()
    before = sorted(os.listdir(repo.path))
    tool.put("profiles/review.json", raw)
    done = tool.run("scan", "--profile", "review", "--format", "json", "--summary-only")
    assert check_summary(done.stdout, done.returncode, "scan") == "INVALID"
    assert json.loads(done.stdout)["codes"] == ["PROFILE_INVALID"]
    assert sorted(os.listdir(repo.path)) == before


@pytest.mark.parametrize("name", ["../review", "a/b", "a\\b", "NUL", ".", "", "a.b", "x" * 65, "-x"])
def test_invalid_profile_names(tool, name):
    done = tool.run("scan", f"--profile={name}", "--format", "json", "--summary-only")
    assert check_summary(done.stdout, done.returncode, "scan") == "INVALID"


def test_missing_profile_and_replay_without_runner(tool, repo):
    repo.commit()
    done = tool.run("scan", "--profile", "absent", "--format", "json", "--summary-only")
    assert json.loads(done.stdout)["codes"] == ["PROFILE_MISSING"] and done.returncode == 2
    tool.profile(runner=None)
    assert tool.scan("--summary-only", operation="replay", code=2)["codes"] == ["PROFILE_INVALID"]


def test_linked_profile_is_rejected(tool, repo, tmp_path):
    repo.commit()
    real = tmp_path / "elsewhere.json"
    real.write_text(json.dumps(BASE))
    path = tool.config / "profiles" / "review.json"
    path.unlink()
    try:
        path.symlink_to(real)
    except OSError:
        pytest.skip("symbolic links are not permitted here")
    assert tool.scan(code=2)["codes"] == ["PROFILE_INVALID"]


def test_junction_in_config_directory_is_rejected(tool, repo, tmp_path):
    if sys.platform != "win32":
        pytest.skip("junctions exist only on Windows")
    repo.commit()
    source = tool.config / "profiles"
    target = tmp_path / "elsewhere"
    source.rename(target)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(source), str(target)], check=True, capture_output=True)
    assert tool.scan(code=2)["codes"] == ["PROFILE_INVALID"]


def test_policy_inside_the_repository_is_not_trusted(tool, repo):
    repo.commit()
    inside = repo.path / "cfg"
    tool.config.parent.rename(inside)
    done = tool.run("scan", "--profile", "review", "--format", "json", APPDATA=str(inside), XDG_CONFIG_HOME=str(inside),
                    HOME=str(inside))
    if sys.platform == "darwin":
        pytest.skip("the macOS location is derived from HOME")
    assert json.loads(done.stdout)["codes"] == ["CONFIG_ROOT_INVALID"]


def test_site_file_selects_the_administrator_directory(tmp_path, monkeypatch):
    site = tmp_path / "etc" / "site.json"
    site.parent.mkdir()
    monkeypatch.setattr(profile_module, "site_file", lambda: site)
    trusted = tmp_path / "trusted"
    site.write_text(json.dumps({"config_root": str(trusted)}))
    assert profile_module.config_root() == trusted
    for bad in ({"config_root": "relative"}, {"config_root": "\\\\server\\share"}, {}, {"config_root": 1}):
        site.write_text(json.dumps(bad))
        with pytest.raises(profile_module.Stop) as caught:
            profile_module.config_root()
        assert caught.value.code == "CONFIG_ROOT_INVALID"


def test_missing_stdout_is_never_success():
    script = "import sys; sys.stdout = None\nfrom assertguard.cli import main\nsys.exit(main(['scan','--profile','x']))"
    env = {**os.environ, "PYTHONPATH": os.path.join(os.path.dirname(__file__), "..", "src")}
    assert subprocess.run([sys.executable, "-c", script], env=env).returncode == 4


def test_closed_pipe_is_never_success():
    script = ("import sys, os\nos.close(1)\nfrom assertguard.cli import main\n"
              "sys.exit(main(['scan','--profile','x']))")
    env = {**os.environ, "PYTHONPATH": os.path.join(os.path.dirname(__file__), "..", "src")}
    done = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True)
    assert done.returncode == 4


def test_internal_error_does_not_leak(monkeypatch, capsysbinary):
    from assertguard import cli

    def explode(*_):
        raise RuntimeError("SECRET-MARKER")
    monkeypatch.setattr(cli, "evaluate", explode)
    assert cli.main(["scan", "--profile", "x", "--format", "json"]) == 4
    captured = capsysbinary.readouterr()
    assert b"SECRET-MARKER" not in captured.out + captured.err


def test_interrupt_is_nonpassing(monkeypatch, capsysbinary):
    from assertguard import cli

    def interrupt(*_):
        raise KeyboardInterrupt
    monkeypatch.setattr(cli, "evaluate", interrupt)
    assert cli.main(["scan", "--profile", "x", "--format", "json", "--summary-only"]) == 130
    out = capsysbinary.readouterr().out
    assert check_summary(out, 130, "scan") == "unverified"
