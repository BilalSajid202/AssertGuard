"""Hardened access to the local Git object store.

Only plumbing that reads objects and lists paths is used. Commands that apply
filters, text conversion or external diff drivers (``status``, ``diff``,
``checkout``) are never called, because repository configuration could make
them run project code.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from .model import Stop
from .process import Completed, find_executable, run
from .profile import is_remote_path

_KEEP = ("PATH", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "SYSTEMROOT", "SystemRoot", "PROGRAMDATA",
         "TEMP", "TMP", "TMPDIR", "XDG_CONFIG_HOME")
_FIXED = {
    "LC_ALL": "C",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_ALLOW_PROTOCOL": "none",  # overrides every protocol.*.allow setting
    "GIT_GRAFT_FILE": os.devnull,
}
_OPTIONS = ["--no-pager", "--literal-pathspecs", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
            "-c", f"core.hooksPath={os.devnull}", "-c", "core.sshCommand=", "-c", "credential.helper="]
_OID = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})")
MAX_BATCH = 512 * 1024 * 1024


def _environment() -> dict[str, str]:
    return {**{key: os.environ[key] for key in _KEEP if key in os.environ}, **_FIXED}


class Git:
    def __init__(self, directory: Path) -> None:
        if is_remote_path(str(directory)):
            raise Stop("REPOSITORY_UNAVAILABLE", "the work tree is on a remote path")
        enclosing = next((p for p in (directory, *directory.parents) if os.path.lexists(p / ".git")), None)
        if enclosing is None:
            raise Stop("REPOSITORY_UNAVAILABLE", "the current directory is not inside a work tree")
        found = find_executable("git", enclosing)
        if found is None:
            raise Stop("GIT_UNAVAILABLE")
        self.executable = found
        self.root = directory
        listed = self.call("rev-parse", "--show-toplevel")
        if not listed.ok or not listed.stdout.strip():
            raise Stop("REPOSITORY_UNAVAILABLE", "Git does not accept the work tree")
        top = Path(os.fsdecode(listed.stdout.rstrip(b"\r\n")))
        # core.worktree in the repository configuration could point elsewhere.
        if os.path.realpath(top) != os.path.realpath(enclosing):
            raise Stop("REPOSITORY_UNAVAILABLE", "the repository redirects its work tree")
        self.root = top

    def call(self, *args: str, stdin: bytes = b"", max_output: int = 256 * 1024 * 1024) -> Completed:
        try:
            return run([self.executable, *_OPTIONS, *args], env=_environment(), cwd=str(self.root),
                       stdin=stdin, timeout=60, max_output=max_output)
        except OSError:
            raise Stop("GIT_UNAVAILABLE") from None

    def output(self, *args: str, stdin: bytes = b"", max_output: int = 256 * 1024 * 1024) -> bytes:
        done = self.call(*args, stdin=stdin, max_output=max_output)
        if not done.ok:
            raise Stop("GIT_FAILED")
        return done.stdout

    def _commit(self, expression: str) -> str | None:
        done = self.call("rev-parse", "--verify", "--quiet", "--end-of-options", expression + "^{commit}")
        value = done.stdout.strip()
        return value.decode("ascii") if done.ok and _OID.fullmatch(value) else None

    def resolve(self, reference: str) -> str:
        """Resolve a commit, refusing names that mean different commits as tag and branch."""
        name = re.split(r"[~^]", reference, maxsplit=1)[0]
        suffix = reference[len(name):]
        if name == "HEAD" or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", name):
            names = [name]
        elif name.startswith("refs/"):
            names = [name]
        else:
            wanted = [f"refs/{kind}/{name}" for kind in ("heads", "tags", "remotes")]
            listed = self.output("for-each-ref", "--format=%(refname)", *wanted).decode("utf-8", "surrogateescape")
            names = [line for line in listed.splitlines() if line in wanted]
            if not names and re.fullmatch(r"[0-9a-f]{7,64}", name):
                names = [name]
        commits = {self._commit(item + suffix) for item in names}
        if len(commits) != 1 or None in commits:
            raise Stop("REFERENCE_UNAVAILABLE", "the reference does not name exactly one local commit")
        return commits.pop()

    def is_shallow(self) -> bool:
        return self.output("rev-parse", "--is-shallow-repository").strip() != b"false"

    def merge_bases(self, base: str, head: str) -> list[str]:
        done = self.call("merge-base", "--all", base, head)
        if done.timed_out or done.overflow or done.code not in (0, 1):
            raise Stop("OBJECT_MISSING")
        return sorted(done.stdout.decode("ascii").split())

    def tree(self, commit: str) -> dict[str, tuple[str, str]]:
        """Map path to (mode, object ID)."""
        done = self.call("ls-tree", "-r", "-z", "--full-tree", commit)
        if not done.ok:
            raise Stop("OBJECT_MISSING")
        entries = {}
        for record in done.stdout.split(b"\0"):
            if record:
                meta, _, path = record.partition(b"\t")
                mode, _, oid = meta.split(b" ")
                entries[decode(path)] = (mode.decode(), oid.decode())
        return entries

    def index(self) -> bytes:
        return self.output("ls-files", "-t", "--stage", "-z", "--full-name")

    def untracked(self) -> bytes:
        return self.output("ls-files", "--others", "--exclude-standard", "-z", "--full-name")

    def sizes(self, oids: list[str]) -> dict[str, int | None]:
        if not oids:
            return {}
        data = self.output("cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)",
                           stdin="".join(f"{oid}\n" for oid in oids).encode())
        result: dict[str, int | None] = {}
        for oid, line in zip(oids, data.decode("ascii", "replace").splitlines()):
            parts = line.split(" ")
            result[oid] = int(parts[2]) if len(parts) == 3 and parts[1] == "blob" else None
        return result

    def blobs(self, oids: list[str]) -> dict[str, bytes]:
        """Read blobs whose presence and size were checked with ``sizes``."""
        if not oids:
            return {}
        data = self.output("cat-file", "--batch", stdin="".join(f"{oid}\n" for oid in oids).encode(),
                           max_output=MAX_BATCH)
        result, position = {}, 0
        for oid in oids:
            end = data.index(b"\n", position)
            header = data[position:end].split(b" ")
            if len(header) != 3 or header[1] != b"blob":
                raise Stop("OBJECT_MISSING")
            size = int(header[2])
            result[oid] = data[end + 1:end + 1 + size]
            if len(result[oid]) != size:
                raise Stop("GIT_FAILED")
            position = end + size + 2
        return result


def decode(path: bytes) -> str:
    return path.decode("utf-8", "surrogateescape")


def encode_native(path: str) -> str:
    """Convert a decoded Git path to what the platform file functions expect."""
    if sys.platform == "win32":
        return path.replace("/", "\\")
    return os.fsdecode(path.encode("utf-8", "surrogateescape"))
