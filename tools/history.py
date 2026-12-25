"""Measure the scan on real test changes from the history of local Git repositories.

    python tools/history.py --set tuning --clones DIRECTORY --output reports.json

Every sampled commit is compared with its parent. Sources are read from bare clones
as data. Nothing is checked out or run. The sample depends only on commit IDs.

How a blocking report is judged. Fixed before the unseen and second sets were measured:
- Correct: a check that the suite made before is gone, weaker, conditional or skipped
  afterwards. The maintainers' reason does not matter, for example a removed feature.
- False alarm: the candidate suite still makes the same or a stronger check, or the check
  was replaced one for one and only its input or expected value changed (AG008, a review).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent / "src"))  # last, so that PYTHONPATH can select another engine

SETS = {
    "tuning": ("click", "jinja", "requests", "attrs", "filelock", "cachetools"),
    "unseen": ("flask", "httpx", "pluggy", "structlog", "packaging", "marshmallow"),
    "second": ("starlette", "urllib3", "arrow", "poetry-core", "anyio", "tox", "tomlkit", "typer"),
}
HEADS = {
    "click": "433aba86a63681012bf7173a8881d3aca0ecc9e8", "jinja": "b09c8735acaa4c2672efd24a254c417c161c0ded",
    "requests": "76dfda3dbbe33933fa68700320ad889a3b97aa6a", "attrs": "bc28ba9b990378ae74de9243aba5adcad562f9f7",
    "filelock": "0abb92cf9e7529e9fce6d876fbe94ee08f680cac", "cachetools": "e1d6511a04d61a819c61691965b5bbdc7511418c",
    "flask": "49943b5a94413a530761350f04e896f76e8d620e", "httpx": "e347fb5e93b91f7cf63a575f595f33db8d90fe20",
    "pluggy": "0484f3b0ac17c056a1ddcb0edf1cde924146b63f", "structlog": "3403c4e52671e1945ba2cd354f5b69589c17ef38",
    "packaging": "51b50e70b51e377dd3f3de6eb32abffb73918c67", "marshmallow": "91094c2c2ce05ac4a1a3f8d4748843e6c928d3a4",
    "starlette": "a82d6354056b4a4e6454d95868677077b7fbb60d", "urllib3": "31cfc875c52eafbbebc467673c4945fc5381d1db",
    "arrow": "2224255c4acc594d734cef0bbc83360452a67983", "poetry-core": "06a4ed55ad790c0aa8ce269c7d53e689c8b542a4",
    "anyio": "ba743cfc2eba8b5597bf58f6e7bc1fede69e19f4", "tox": "9b921f9cf49d0760f2b0281d2c639dd11ae9b79d",
    "tomlkit": "3cbff92ce475dbf130bfd15ca4bb5609fac9d70d", "typer": "317e29c5faaa9e6d0607706f5a5c663f9262e473",
}
ROOTS = {"pluggy": "testing", "urllib3": "test"}
SINCE = "2019-01-01"


def git(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "--no-replace-objects", "-C", str(repo), *args], capture_output=True, check=True).stdout


def commits(repo: Path, name: str, limit: int, skip: int = 0) -> list[str]:
    """Commits that change or remove an existing Python file below the test root, in a reproducible order."""
    root = ROOTS.get(name, "tests")
    out = git(repo, "log", "--no-merges", f"--since={SINCE}", "--diff-filter=MDR", "--format=%H", HEADS[name], "--", f":(glob){root}/**/*.py")
    return sorted(out.decode().split(), key=lambda c: hashlib.sha256(c.encode()).digest())[skip:skip + limit]


def measure(job: tuple[str, str, str]) -> dict:
    from assertguard.gitio import Git
    from assertguard.model import Result
    from assertguard.process import find_executable
    from assertguard.profile import Profile
    from assertguard.scan import scan
    from assertguard.snapshot import capture

    clone, name, commit = job
    repo = Git.__new__(Git)  # the constructor insists on a work tree, which a bare clone does not have
    repo.root = Path(clone)
    repo.executable = find_executable("git", repo.root)
    profile = Profile("review", commit + "^", commit, (ROOTS.get(name, "tests"),), frozenset({"AG001", "AG003", "AG004"}), (), None)
    result = Result("scan", "review")
    scan(capture(repo, profile), result, [])
    return {"project": name, "commit": commit, "findings": [
        {"code": f.code, "kind": f.kind, "blocks": f.disposition == "block", "file": f.file, "test": f.test, "candidate_file": f.candidate_file,
         "baseline": f.baseline, "candidate": f.candidate} for f in result.findings]}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", choices=SETS, required=True)
    parser.add_argument("--clones", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=100, help="commits per project")
    parser.add_argument("--skip", type=int, default=0, help="leave out the first commits of the sample, for example those already read")
    parser.add_argument("--only", type=Path, help="an earlier output: repeat only its commits with a blocking report")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    jobs = []
    for name in SETS[args.set]:
        clone = args.clones / f"{name}.git"
        jobs += [(str(clone), name, commit) for commit in commits(clone, name, args.limit, args.skip)]
    if args.only:
        blocked = {r["commit"] for r in json.loads(args.only.read_text(encoding="utf-8")) if any(f["blocks"] for f in r["findings"])}
        jobs = [job for job in jobs if job[2] in blocked]
    random.Random(1).shuffle(jobs)
    started = time.time()
    with ProcessPoolExecutor(4) as pool:
        rows = sorted(pool.map(measure, jobs), key=lambda r: (r["project"], r["commit"]))
    args.output.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    for name in SETS[args.set]:
        mine = [r for r in rows if r["project"] == name]
        blocking = [[f for f in r["findings"] if f["blocks"]] for r in mine]
        print(f"{name}: {len(mine)} commits, {sum(map(bool, blocking))} with a blocking report, {sum(map(len, blocking))} blocking reports")
    print(f"{time.time() - started:.0f} s")


if __name__ == "__main__":
    main()
