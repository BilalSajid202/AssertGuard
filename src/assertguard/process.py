"""Bounded child processes. Every child has a deadline, an output cap and an owner."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Completed:
    code: int
    stdout: bytes
    timed_out: bool = False
    overflow: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out and not self.overflow


def find_executable(name: str, exclude: Path | None = None) -> str | None:
    """Search absolute PATH entries only, never the working directory or ``exclude``.

    The usual lookup on Windows starts in the working directory, which would let
    a repository supply its own executable.
    """
    suffixes = (".exe",) if sys.platform == "win32" else ("",)
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        entry = entry.strip('"')
        if not entry or not os.path.isabs(entry):
            continue
        for suffix in suffixes:
            path = os.path.join(entry, name + suffix)
            if not os.path.isfile(path) or not os.access(path, os.X_OK):
                continue
            real = Path(os.path.realpath(path))
            if exclude is not None and (real.is_relative_to(exclude) or Path(path).is_relative_to(exclude)):
                continue
            return path
    return None


def kill_tree(child: subprocess.Popen) -> None:
    if child.poll() is None:
        if sys.platform == "win32":
            tool = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
            try:
                subprocess.run([tool, "/T", "/F", "/PID", str(child.pid)], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
        else:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    if child.poll() is None:
        try:
            child.kill()
        except OSError:
            pass
    try:
        child.wait(timeout=15)
    except subprocess.TimeoutExpired:
        pass


class Child:
    """One running child without a shell. Its stderr is discarded because it may quote inputs."""

    def __init__(self, argv: list[str], *, env: dict[str, str], cwd: str | None = None, stdin: bytes = b"",
                 timeout: float = 60.0, max_output: int = 64 * 1024 * 1024) -> None:
        options: dict = {}
        if sys.platform == "win32":
            options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            options["start_new_session"] = True
        self._chunks: list[bytes] = []
        self._overflow = False
        self._input = stdin
        self._limit = max_output
        self._deadline = time.monotonic() + timeout
        self._process = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, **options)
        self._writer = threading.Thread(target=self._feed, daemon=True)
        self._reader = threading.Thread(target=self._drain, daemon=True)
        try:
            self._writer.start()
            self._reader.start()
        except BaseException:
            kill_tree(self._process)
            raise

    def _feed(self) -> None:
        try:
            if self._input:
                self._process.stdin.write(self._input)
            self._process.stdin.close()
        except (OSError, ValueError):
            pass

    def _drain(self) -> None:
        size = 0
        try:
            while chunk := self._process.stdout.read1(1 << 20):
                size += len(chunk)
                if size > self._limit:
                    self._overflow = True
                    return
                self._chunks.append(chunk)
        except (OSError, ValueError):
            pass

    def finish(self) -> Completed:
        """Wait for the end or the deadline, then make sure the whole process tree is gone."""
        timed_out = False
        try:
            while self._reader.is_alive():
                self._reader.join(0.1)  # short waits keep operator interruption responsive
                if time.monotonic() > self._deadline:
                    timed_out = True
                    break
            if not timed_out and not self._overflow:
                try:
                    self._process.wait(timeout=max(0.1, self._deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    timed_out = True
        finally:
            self.close()
        code = self._process.returncode if self._process.returncode is not None else -1
        return Completed(code, b"".join(self._chunks), timed_out, self._overflow)

    def close(self) -> None:
        kill_tree(self._process)
        self._reader.join(5)
        self._writer.join(5)
        if not self._reader.is_alive():
            self._process.stdout.close()


def run(argv: list[str], **options) -> Completed:
    return Child(argv, **options).finish()


def run_all(jobs: list[tuple[list[str], dict]]) -> list[Completed]:
    """Run several children at once. None survives an error or an interruption."""
    children: list[Child] = []
    try:
        for argv, options in jobs:
            children.append(Child(argv, **options))
        return [child.finish() for child in children]
    finally:
        for child in children:
            child.close()
