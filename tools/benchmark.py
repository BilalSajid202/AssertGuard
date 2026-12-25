"""Reference benchmark (AGQ-08, SRS section 8): 500 changed test files, 5 MiB.

    python tools/benchmark.py [--warmups 5] [--runs 30] [--output FILE]

It measures the installed ``assertguard`` package, because a source tree without
compiled bytecode adds start-up time that operators do not see.

Every file changes. One test in five gets an edit: an added assertion, a
changed literal, a weakened check or a renamed variable.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

FILES, TOTAL, REVISION = 500, 5 * 1024 * 1024, "1"


def one_test(name: str, seed: int, edit: int) -> str:
    amount = 100 + seed % 900
    local = "outcome" if edit == 4 else "result"
    cases = seed % 4 == 0
    lines = [
        f"@pytest.mark.parametrize('quantity', [1, 2, {3 + seed % 5}])" if cases else "",
        f"def {name}({'quantity' if cases else ''}):",
        f'    """Order {seed} keeps its amount and state."""',
        f"    gateway = Gateway(region='r{seed % 7}', retries={seed % 3})",
        f"    {local} = gateway.pay({amount}, currency='EUR', reference='order-{seed}')",
        f"    assert {local}.amount == {amount + (edit == 2)}",
        f"    assert {local} is not None" if edit == 3 else f"    assert {local}.status == 'paid'",
        f"    assert {local}.lines[0].reference == 'order-{seed}'",
        f"    with pytest.raises(ValueError, match='limit'):\n        gateway.pay(-{amount})",
    ]
    if edit == 1:
        lines.append(f"    assert {local}.currency == 'EUR'")
    return "\n".join(line for line in lines if line) + "\n\n\n"


def source(number: int, changed: bool) -> str:
    text = "import pytest\n\nfrom payments import Gateway\n\n\n"
    index = 0
    while len(text) < TOTAL / FILES:
        seed = number * 1000 + index
        text += one_test(f"test_order_{number}_{index}", seed, index % 15 if changed and index % 3 == 0 or changed and index < 5 else 0)
        index += 1
    return text


def build(directory: Path) -> tuple[dict, str]:
    repo, home = directory / "repo", directory / "home"
    digest, total = hashlib.sha256(), 0
    identity = {f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER") for key, value in (("NAME", "b"), ("EMAIL", "b@example.invalid"))}
    env = {**os.environ, **identity}

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=repo, env=env, check=True, capture_output=True)
    for changed in (False, True):
        for number in range(FILES):
            path = repo / "tests" / f"part_{number % 20}" / f"test_orders_{number}.py"
            path.parent.mkdir(parents=True, exist_ok=True)
            data = source(number, changed).encode()
            path.write_bytes(data)
            digest.update(data)
            total += len(data) if changed else 0
        if not changed:
            git("init", "-q", "-b", "main")
            git("add", "-A")
            git("commit", "-q", "-m", "baseline")
    config = home / ("Library/Application Support" if sys.platform == "darwin" else "") / "assertguard" / "profiles"
    config.mkdir(parents=True)
    (config / "review.json").write_text(json.dumps({"base": "main", "head": "WORKTREE", "roots": ["tests"]}))
    return {"revision": REVISION, "files": FILES, "bytes": total, "sha256": digest.hexdigest()}, str(home)


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[math.ceil(share * len(values)) - 1]


def reference(directory: Path) -> float:
    """Seconds to parse the fixture once without AssertGuard. It shows how fast the machine was at that moment."""
    sources = [path.read_bytes() for path in sorted((directory / "repo/tests").rglob("*.py"))]
    started = time.perf_counter()
    for source in sources:
        ast.parse(source)
    return round(time.perf_counter() - started, 2)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--warmups", type=int, default=5)
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--output")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        directory = Path(temporary)
        fixture, home = build(directory)
        env = {**os.environ, "APPDATA": home, "XDG_CONFIG_HOME": home, "HOME": home}
        command = [sys.executable, "-P", "-m", "assertguard", "scan", "--profile", "review", "--format", "json", "--summary-only"]
        parse_before = reference(directory)
        times, summaries = [], set()
        for number in range(args.warmups + args.runs):
            started = time.perf_counter()
            done = subprocess.run(command, cwd=directory / "repo", env=env, capture_output=True)
            if number >= args.warmups:
                times.append(time.perf_counter() - started)
            summaries.add(done.stdout)
        parse_after = reference(directory)
    if len(summaries) != 1:
        raise SystemExit("results differ between runs")
    record = {
        "fixture": fixture, "warmups": args.warmups, "runs": args.runs, "python": platform.python_version(), "platform": platform.platform(),
        "cpus": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count(), "seconds": [round(t, 3) for t in times],
        "median": round(statistics.median(times), 3), "p95": round(percentile(times, 0.95), 3), "limit": 5.0,
        "within_limit": percentile(times, 0.95) <= 5.0, "reference_parse_seconds": [parse_before, parse_after],
        "result": json.loads(summaries.pop()),
    }
    try:
        import resource

        unit = 1024 ** 2 if sys.platform == "darwin" else 1024
        record["peak_memory_mib_per_process"] = round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / unit)
    except ImportError:
        pass
    text = json.dumps(record, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
