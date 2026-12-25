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


def run(argv: list[str], *, env: dict[str, str], cwd: str | None = None, stdin: bytes = b"",
        timeout: float = 60.0, max_output: int = 64 * 1024 * 1024) -> Completed:
    """Run one child without a shell. Its stderr is discarded because it may quote inputs."""
    options: dict = {}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        options["start_new_session"] = True
    child = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, **options)
    chunks: list[bytes] = []
    overflow = threading.Event()

    def feed() -> None:
        try:
            if stdin:
                child.stdin.write(stdin)
            child.stdin.close()
        except (OSError, ValueError):
            pass

    def drain() -> None:
        size = 0
        try:
            while chunk := child.stdout.read1(1 << 20):
                size += len(chunk)
                if size > max_output:
                    overflow.set()
                    return
                chunks.append(chunk)
        except (OSError, ValueError):
            pass

    writer = threading.Thread(target=feed, daemon=True)
    reader = threading.Thread(target=drain, daemon=True)
    timed_out = False
    try:
        writer.start()
        reader.start()
        deadline = time.monotonic() + timeout
        while reader.is_alive():
            reader.join(0.1)  # short waits keep operator interruption responsive
            if time.monotonic() > deadline:
                timed_out = True
                break
        if not timed_out and not overflow.is_set():
            try:
                child.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
    finally:
        kill_tree(child)
        reader.join(5)
        writer.join(5)
        if not reader.is_alive():
            child.stdout.close()
    code = child.returncode if child.returncode is not None else -1
    return Completed(code, b"".join(chunks), timed_out, overflow.is_set())
