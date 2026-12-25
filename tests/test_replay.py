"""AG-07, AG-08, AGQ-07: the decision table without a container."""

import json

import pytest

from assertguard.model import Stop
from assertguard.process import Completed
from assertguard.replay import Suite, check_scope, compose, decide, interpret
from assertguard.runner import _parse

INSIDE = {"app": "inside"}


def suite(state="pass", modules=INSIDE, **outcomes):
    return Suite(state, {f"t.py::{k}": v for k, v in (outcomes or {"a": "passed"}).items()}, modules)


def found(*suites):
    findings, conclusion = decide(*suites)
    return sorted({f.code for f in findings}), sorted({f.disposition for f in findings}), conclusion


@pytest.mark.parametrize("suites, codes, dispositions, text", [
    ((suite(), suite(), suite()), [], [], "Observed cases pass"),
    ((suite(), suite("failed", a="failed"), suite()), ["REPLAY_REGRESSION"], ["review"], "lost regression"),
    ((suite(), suite(), suite("failed", a="failed")), ["REPLAY_CANDIDATE_FAILED"], ["block"], "Candidate suite fails"),
    ((suite(), suite("failed", a="failed"), suite("failed", a="failed")), ["REPLAY_CANDIDATE_FAILED", "REPLAY_REGRESSION"],
     ["block", "review"], "Candidate suite fails"),
    ((suite("failed", a="failed"), suite("not run"), suite("not run")), ["REPLAY_BASELINE_UNHEALTHY"], ["incomplete"], "Unhealthy"),
    ((suite(), Suite("mismatch"), suite()), ["REPLAY_MISMATCH"], ["incomplete"], "Attribution incomplete"),
    ((suite(), suite("mismatch", a="mismatch"), suite()), ["REPLAY_MISMATCH"], ["incomplete"], "Attribution incomplete"),
    ((suite(), suite(b="passed"), suite()), ["REPLAY_COLLECTION_CHANGED"], ["incomplete"], "Attribution incomplete"),
    ((suite(a="passed", b="passed"), suite(a="passed", b="skipped"), suite()), ["REPLAY_COLLECTION_CHANGED"], ["incomplete"], "Attribution"),
    ((suite(), Suite("timeout"), suite()), ["REPLAY_TIMEOUT"], ["incomplete"], "Attribution"),
    ((suite(), suite(), Suite("environment")), ["REPLAY_ENVIRONMENT"], ["incomplete"], "Attribution"),
    ((Suite("timeout"), Suite("not run"), Suite("not run")), ["REPLAY_BASELINE_UNHEALTHY", "REPLAY_TIMEOUT"], ["incomplete"], "Unhealthy"),
    ((suite(), suite(modules={"app": "outside"}), suite()), ["REPLAY_APPLICATION_PATH"], ["incomplete"], "Attribution"),
    ((suite(), suite(), suite(modules={"app": "absent"})), ["REPLAY_APPLICATION_PATH"], ["incomplete"], "Attribution"),
])
def test_decision_table(suites, codes, dispositions, text):
    actual = found(*suites)
    assert actual[:2] == (codes, dispositions) and text in actual[2]


def raw(**changes):
    return {"status": "ran", "exit": 0, "errors": 0, "collected": ["a", "b"], "outcomes": {"a": "passed", "b": "passed"},
            "modules": INSIDE, **changes}


@pytest.mark.parametrize("changes, state", [
    ({}, "pass"), ({"exit": 5, "collected": [], "outcomes": {}}, "empty"), ({"collected": [], "outcomes": {}}, "empty"),
    ({"exit": 4}, "environment"), ({"exit": 3}, "environment"), ({"errors": 1, "exit": 2}, "mismatch"),
    ({"outcomes": {"a": "passed"}}, "environment"), ({"exit": 1, "outcomes": {"a": "passed", "b": "failed"}}, "failed"),
    ({"exit": 1, "outcomes": {"a": "mismatch", "b": "failed"}}, "mismatch"), ({"exit": 1}, "environment"),
    ({"outcomes": {"a": "skipped", "b": "skipped"}}, "empty"),
])
def test_interpretation(changes, state):
    assert interpret(raw(**changes)).state == state


def test_unreliable_reports_never_pass():
    good = json.dumps(raw()).encode() + b"\n"
    assert _parse(Completed(0, good))["status"] == "ran"
    for output in (b"", good[:-1], good + good, b"noise\n" + good, b"[]\n", b'{"status": 1}\n',
                   json.dumps(raw(outcomes={"a": "great"})).encode() + b"\n",
                   json.dumps(raw(modules=[])).encode() + b"\n", json.dumps(raw(exit=True)).encode() + b"\n"):
        value = _parse(Completed(0, output))
        assert value["status"] == "unreadable"
        with pytest.raises(Stop) as caught:
            interpret(value)
        assert caught.value.code == "RUNNER_FAILED"
    with pytest.raises(Stop) as caught:
        interpret({"status": "isolation"})
    assert caught.value.code == "ISOLATION_UNVERIFIED"


RUNNER = {"engine": "docker", "image": "sha256:" + "0" * 64, "application": ["payments"], "source_paths": ["src"]}


@pytest.mark.parametrize("change", [
    {"engine": "host"}, {"engine": "podman"}, {"image": "python:3.12"}, {"image": "sha256:0"}, {"application": []},
    {"application": ["../x"]}, {"source_paths": ["/src"]}, {"source_paths": []}, {"command": "pytest"}, {"command": []},
    {"command": ["a\nb"]}, {"timeout_seconds": 0}, {"timeout_seconds": True}, {"timeout_seconds": 1e9}, {"network": "host"},
])
def test_invalid_runners(tool, repo, change):
    repo.commit()
    tool.put("runners/payments.json", {**RUNNER, **change})
    assert tool.scan(operation="replay", code=2)["codes"] == ["RUNNER_INVALID"]


def test_missing_runner_is_invalid(tool, repo):
    repo.commit()
    assert tool.scan(operation="replay", code=2)["codes"] == ["RUNNER_INVALID"]


def test_roots_must_not_cover_the_application(tool, repo):
    repo.commit()
    tool.put("runners/payments.json", RUNNER)
    tool.profile(roots=["."])
    assert tool.scan(operation="replay", code=2)["codes"] == ["REPLAY_SCOPE_INVALID"]


def test_tree_composition():
    from support import (
        _side,
        compare,  # noqa: F401
    )

    from assertguard.profile import Profile
    from assertguard.snapshot import Snapshot
    base = _side({"src/app.py": "1", "tests/test_a.py": "1", "tests/conftest.py": "1", "pytest.ini": "1", "gone.py": "1"})
    new = _side({"src/app.py": "2", "tests/test_b.py": "2", "tests/conftest.py": "2", "pytest.ini": "2", "conftest.py": "2", "tox.ini": "2"})
    profile = Profile("r", "main", "WORKTREE", ("tests",), frozenset(), (), "p")
    snap = Snapshot(None, profile, "", "", "", base, new, [], [])
    trees = [{p: side.files[p].data.decode() for p, (side, _) in tree.items()} for tree in compose(snap)]
    assert trees[0] == {"src/app.py": "1", "tests/test_a.py": "1", "tests/conftest.py": "1", "pytest.ini": "1", "gone.py": "1"}
    assert trees[1] == {"src/app.py": "2", "tests/test_a.py": "1", "tests/conftest.py": "1", "pytest.ini": "1"}
    assert trees[2] == {"src/app.py": "2", "tests/test_b.py": "2", "tests/conftest.py": "2", "pytest.ini": "1", "conftest.py": "2"}
    check_scope(profile, load_runner_stub())


def load_runner_stub():
    from assertguard.runner import Runner
    return Runner("p", RUNNER["image"], ("app",), (".",), ("python",), 1, 64, 1, 16, 16)


