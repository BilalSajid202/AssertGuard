"""Show that a scan makes no network attempt, including its child processes (AGQ-01, Linux only).

    python tools/network_check.py

The kernel counts packets, connections and unroutable sends for each network
namespace, so run this in a container without other processes. A control then
proves that the counters notice a name lookup and a connection attempt.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

WATCHED = {"Ip": ("OutRequests", "OutNoRoutes"), "Tcp": ("ActiveOpens",), "Udp": ("OutDatagrams",)}


def counters() -> dict[str, int]:
    lines = [line.split() for line in Path("/proc/net/snmp").read_text().splitlines()]
    tables = {names[0].rstrip(":"): dict(zip(names[1:], map(int, values[1:]))) for names, values in zip(lines[::2], lines[1::2])}
    found = {f"{table}.{name}": tables[table][name] for table, names in WATCHED.items() for name in names}
    six = dict(line.split() for line in Path("/proc/net/snmp6").read_text().splitlines()) if Path("/proc/net/snmp6").exists() else {}
    return {**found, **{name: int(six.get(name, 0)) for name in ("Ip6OutNoRoutes", "Udp6OutDatagrams")}}


def difference(before: dict[str, int]) -> dict[str, int]:
    return {name: value - before[name] for name, value in counters().items() if value != before[name]}


def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        repo, home = Path(folder, "repo"), Path(folder, "home")
        (repo / "tests").mkdir(parents=True)
        identity = {f"GIT_{role}_{key}": "x@example.invalid" for role in ("AUTHOR", "COMMITTER") for key in ("NAME", "EMAIL")}
        env = {**os.environ, "XDG_CONFIG_HOME": str(home), **identity}
        names = [repo / f"tests/test_{n}.py" for n in range(4)]  # large enough for parallel workers
        for name in names:
            name.write_text("".join(f"def test_{n}():\n    assert f({n}) == {n}\n\n" for n in range(7000)))
        remote = ["remote", "add", "origin", "https://example.invalid/x.git"]
        for command in (["init", "-q", "-b", "main"], remote, ["add", "-A"], ["commit", "-qm", "x"]):
            subprocess.run(["git", *command], cwd=repo, env=env, check=True)
        for name in names:
            name.write_text(name.read_text().replace("    assert f(3) == 3\n", "    f(3)\n"))
        (home / "assertguard/profiles").mkdir(parents=True)
        (home / "assertguard/profiles/review.json").write_text(json.dumps({"base": "main", "head": "WORKTREE", "roots": ["tests"]}))
        before = counters()
        done = subprocess.run([sys.executable, "-m", "assertguard", "scan", "--profile", "review", "--format", "json", "--summary-only"],
                              cwd=repo, env=env, capture_output=True, check=False)
        scan = difference(before)
    # Afterwards, because late answers to the lookup would be counted for the scan.
    before = counters()
    for attempt in (lambda: socket.getaddrinfo("example.invalid", 443), lambda: socket.create_connection(("127.0.0.1", 9), 1)):
        try:
            attempt()
        except OSError:
            pass
    control = difference(before)
    print(json.dumps({"control": control, "scan": scan, "result": json.loads(done.stdout)}, indent=2))
    return 0 if control and not scan and done.returncode == 1 else 1


if __name__ == "__main__":
    raise SystemExit(main())
