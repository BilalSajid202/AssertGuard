"""AG-01, AGQ-01, AGQ-07: frozen inputs from hardened Git."""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from assertguard import snapshot
from assertguard.gitio import Git
from assertguard.model import Stop
from assertguard.profile import Profile

BODY = "def test_{0}():\n    value = {0!r}\n    assert value == {0!r}\n    assert len(value) == {1}\n"


def body(name):
    return BODY.format(name, len(name))


def profile(**changes):
    values = dict(name="review", base="main", head="WORKTREE", roots=("tests",), block=frozenset(), fixtures=(), runner=None)
    return Profile(**{**values, **changes})


def take(repo, **changes):
    return snapshot.capture(Git(repo.path), profile(**changes))


def seen(snap):
    return sorted((c.path, c.status, c.state, c.previous) for c in snap.changes)


def test_every_change_kind_appears_once(repo):
    for name in ("a", "b", "c", "d", "e"):
        repo.write(f"tests/test_{name}.py", body(name))
    repo.write("src/app.py", "x = 1\n")
    repo.commit()
    repo.git("checkout", "-q", "-b", "work")
    repo.write("tests/test_e.py", body("e") + "# committed\n")
    repo.commit()
    (repo.path / "tests/test_a.py").unlink()
    repo.git("mv", "tests/test_b.py", "tests/test_moved.py")
    repo.write("tests/test_c.py", body("c") + "# staged\n")
    repo.git("add", "tests/test_c.py")
    repo.write("tests/test_d.py", body("d") + "# unstaged\n")
    repo.write("tests/test_new.py", body("brandnew") + "\n\n" + body("other"))
    repo.write("src/app.py", "x = 2\n")
    snap = take(repo)
    assert seen(snap) == [
        ("tests/test_a.py", "deleted", "unstaged", None),
        ("tests/test_c.py", "modified", "staged", None),
        ("tests/test_d.py", "modified", "unstaged", None),
        ("tests/test_e.py", "modified", "committed", None),
        ("tests/test_moved.py", "renamed", "staged", "tests/test_b.py"),
        ("tests/test_new.py", "added", "untracked", None),
    ]
    assert not snap.gaps


def test_merge_base_not_tip_is_compared(repo):
    repo.write("tests/test_a.py", body("a"))
    fork = repo.commit()
    repo.git("checkout", "-q", "-b", "work")
    repo.git("checkout", "-q", "main")
    repo.write("tests/test_late.py", body("late"))
    repo.commit()
    repo.git("checkout", "-q", "work")
    snap = take(repo)
    assert snap.merge_base == fork and snap.changes == []


def test_crlf_checkout_is_not_a_change(repo):
    repo.write("tests/test_a.py", body("a"))
    repo.commit()
    repo.write("tests/test_a.py", body("a").replace("\n", "\r\n"))
    assert take(repo).changes == []


def test_settings_and_configured_fixtures_are_in_scope(repo):
    repo.write("tests/unit/test_a.py", body("a"))
    repo.commit()
    for name in ("pytest.ini", "conftest.py", "tests/conftest.py", "tests/unit/pytest.ini", "support/data.py", "other/x.py",
                 "other/conftest.py"):
        repo.write(name, "")
    paths = {c.path for c in take(repo, roots=("tests/unit",), fixtures=("support",)).changes}
    assert paths == {"pytest.ini", "conftest.py", "tests/conftest.py", "tests/unit/pytest.ini", "support/data.py"}


def test_staged_content_hidden_by_work_tree_is_a_gap(repo):
    path = repo.write("tests/test_a.py", body("a"))
    repo.commit()
    repo.write("tests/test_a.py", "def test_a():\n    pass\n")
    repo.git("add", "-A")
    path.write_bytes(body("a").encode())
    assert [g.code for g in take(repo).gaps] == ["STAGED_DIVERGENCE"]


def test_staged_deletion_hidden_by_work_tree_is_a_gap(repo):
    repo.write("tests/test_a.py", body("a"))
    repo.commit()
    repo.git("rm", "-q", "--cached", "tests/test_a.py")
    assert [g.code for g in take(repo).gaps] == ["STAGED_DIVERGENCE"]


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_index_flags_do_not_hide_edits(repo, flag):
    repo.write("tests/test_a.py", body("a"))
    repo.commit()
    repo.git("update-index", flag, "tests/test_a.py")
    repo.write("tests/test_a.py", "def test_a():\n    pass\n")
    assert [c.status for c in take(repo).changes] == ["modified"]
    (repo.path / "tests/test_a.py").unlink()
    snap = take(repo)
    assert snap.gaps or [c.status for c in snap.changes] == ["deleted"]


def test_link_in_scope_is_a_gap(repo):
    repo.write("tests/test_a.py", body("a"))
    repo.commit()
    oid = repo.git("rev-parse", "HEAD:tests/test_a.py").strip()
    repo.git("update-index", "--add", "--cacheinfo", f"120000,{oid},tests/test_link.py")
    repo.git("commit", "-q", "-m", "link")
    repo.git("branch", "-q", "work")
    repo.git("update-ref", "refs/heads/main", "HEAD~1")
    snap = take(repo, base="main", head="work")
    assert [g.code for g in snap.gaps] == ["LINK_UNSUPPORTED"]


def test_ambiguous_reference_is_refused(repo):
    repo.write("tests/test_a.py", body("a"))
    repo.commit()
    repo.write("tests/test_a.py", body("b"))
    repo.commit()
    repo.git("tag", "main", "HEAD~1")
    with pytest.raises(Stop) as caught:
        take(repo)
    assert caught.value.code == "REFERENCE_UNAVAILABLE"
    repo.git("tag", "-d", "main")
    # A pseudo reference in the Git directory must not win over the branch.
    (repo.path / ".git" / "main").write_text(repo.git("rev-parse", "HEAD~1"))
    assert take(repo).base_commit == repo.git("rev-parse", "HEAD").strip()


@pytest.mark.parametrize("reference", ["absent", "0" * 40, "HEAD~50"])
def test_missing_reference(repo, reference):
    repo.commit()
    with pytest.raises(Stop) as caught:
        take(repo, base=reference)
    assert caught.value.code == "REFERENCE_UNAVAILABLE"


def test_replace_objects_are_ignored(repo):
    repo.write("tests/test_a.py", body("a"))
    first = repo.commit()
    repo.write("tests/test_a.py", body("b"))
    second = repo.commit()
    repo.git("replace", first, second)
    assert [c.status for c in take(repo, base=first, head=second).changes] == ["modified"]


def test_shallow_history_is_refused(repo, tmp_path):
    repo.commit()
    repo.commit()
    clone = tmp_path / "shallow"
    repo.git("clone", "-q", "--depth", "1", repo.path.as_uri(), str(clone))
    with pytest.raises(Stop) as caught:
        snapshot.capture(Git(clone), profile())
    assert caught.value.code == "SHALLOW_HISTORY"


def test_concurrent_edit_is_refused(repo, monkeypatch):
    repo.write("tests/test_a.py", body("a"))
    repo.commit()
    original = snapshot._Worktree.stable
    counter = iter(range(100))

    def racing(self):
        repo.write("tests/test_a.py", body("a") + "#" * next(counter))
        return original(self)
    monkeypatch.setattr(snapshot._Worktree, "stable", racing)
    with pytest.raises(Stop) as caught:
        take(repo)
    assert caught.value.code == "SNAPSHOT_CHANGED"


def test_missing_object_is_reported_locally(repo):
    repo.write("tests/test_a.py", body("a"))
    repo.commit()
    oid = repo.git("rev-parse", "HEAD:tests/test_a.py").strip()
    path = repo.path / ".git" / "objects" / oid[:2] / oid[2:]
    os.chmod(path, 0o600)
    path.unlink()
    repo.write("tests/test_a.py", body("b"))
    with pytest.raises(Stop) as caught:
        take(repo)
    assert caught.value.code == "OBJECT_MISSING"


def test_repository_configuration_cannot_run_code(repo, tmp_path):
    marker = tmp_path / "ran"
    program = f"'{Path(sys.executable).as_posix()}' -c \"open('{marker.as_posix()}','w')\""
    repo.write("tests/test_a.py", body("a"))
    repo.write(".gitattributes", "*.py filter=evil diff=evil\n")
    repo.commit()
    for key in ("core.fsmonitor", "filter.evil.clean", "filter.evil.smudge", "filter.evil.process", "diff.evil.command",
                "diff.evil.textconv", "diff.external", "core.sshCommand", "credential.helper", "core.pager"):
        repo.git("config", key, program)
    hook = repo.write(".git/hooks/post-index-change", f"#!/bin/sh\n{program}\n")
    os.chmod(hook, 0o755)
    repo.write("tests/test_a.py", body("b"))
    assert [c.status for c in take(repo).changes] == ["modified"]
    assert not marker.exists()


def test_lazy_fetch_from_a_partial_clone_is_disabled(repo, tmp_path):
    marker = tmp_path / "ran"
    repo.write("tests/test_a.py", body("a"))
    repo.commit()
    oid = repo.git("rev-parse", "HEAD:tests/test_a.py").strip()
    path = repo.path / ".git" / "objects" / oid[:2] / oid[2:]
    os.chmod(path, 0o600)
    path.unlink()
    repo.git("config", "core.repositoryformatversion", "1")
    repo.git("config", "extensions.partialClone", "origin")
    repo.git("config", "remote.origin.url", f"ext::sh -c \"touch {marker.as_posix()}\"")
    repo.git("config", "remote.origin.promisor", "true")
    repo.git("config", "protocol.ext.allow", "always")
    repo.write("tests/test_a.py", body("b"))
    with pytest.raises(Stop) as caught:
        take(repo)
    assert caught.value.code in ("OBJECT_MISSING", "GIT_FAILED")
    assert not marker.exists()


def test_planted_git_executable_is_not_used(repo, monkeypatch):
    repo.write("tests/test_a.py", body("a"))
    name = "git.exe" if sys.platform == "win32" else "git"
    shutil.copy(sys.executable if sys.platform != "win32" else os.path.join(os.environ["SystemRoot"], "System32", "whoami.exe"),
                repo.path / name)
    repo.commit()
    monkeypatch.chdir(repo.path)
    monkeypatch.setenv("PATH", os.pathsep.join([".", str(repo.path), os.environ["PATH"]]))
    assert not Path(Git(repo.path).executable).is_relative_to(repo.path)


def test_redirected_git_environment_is_ignored(repo, tool, tmp_path):
    repo.write("tests/test_a.py", body("a"))
    repo.commit()
    repo.write("tests/test_b.py", body("b"))
    value = tool.scan(GIT_DIR=str(tmp_path / "nowhere"), GIT_INDEX_FILE=str(tmp_path / "none"))
    assert [c["path"] for c in value["scope"]["changes"]] == ["tests/test_b.py"]


def test_outside_a_repository(tool, tmp_path):
    done = tool.run("scan", "--profile", "review", "--format", "json", cwd=tmp_path)
    assert done.returncode == 3 and json.loads(done.stdout)["codes"] == ["REPOSITORY_UNAVAILABLE"]
