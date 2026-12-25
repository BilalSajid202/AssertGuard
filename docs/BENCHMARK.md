# Benchmark record

Engine at commit `b499702`. Repeat with `python tools/precision.py` and `python tools/benchmark.py`.

## Precision

Each label is a set of rule codes for one comparison. A held-out set was labeled before the engine first
ran on it, measured once, and only then used for corrections. Labels were never adjusted. The
implementer wrote all labels, so an independent review is still needed.

**The first run on unseen sets is the honest estimate for new code: 74% for blocking rules, below the
required 90%.** The sets lean towards refactoring, where false alarms come from.

| Set | Cases | Blocking reports correct on the first run | Blocking reports correct now |
| --- | --- | --- | --- |
| Development | 109 | not held out | 46 of 46 |
| Held out 1 | 71 | 29 of 40, 72% | 29 of 29 |
| Held out 2 | 45 | 9 of 12, 75% | 9 of 9 |
| Held out 3 | 40 | 17 of 22, 77% | 17 of 18 |
| Held out 4 | 34 | 13 of 18, 72% | 13 of 13 |
| **Held out, together** | 190 | **68 of 92, 74%** | 68 of 69 |

### By rule, all 299 cases, current engine

| Rule | True positive | False positive | False negative | Precision |
| --- | --- | --- | --- | --- |
| AG001 | 61 | 1 | 1 | 98% |
| AG002 | 26 | 0 | 0 | 100% |
| AG003 | 26 | 0 | 1 | 100% |
| AG004 | 27 | 0 | 0 | 100% |
| AG005 | 10 | 1 | 0 | 91% |
| AG006 | 8 | 0 | 0 | 100% |
| AG007 | 11 | 0 | 0 | 100% |
| AG008 | 17 | 4 | 0 | 81% |
| AG009 | 5 | 0 | 0 | 100% |
| AG010 | 10 | 0 | 0 | 100% |

### Published false negatives

No weakened case passes. In two cases the labeled rule is missing, but the change is still reported:

- An expected value taken from the result through a name: labeled AG001, reported as AG008.
- A class skipped through `pytestmark`: labeled once for each test, reported once for the class.

Weakening that is known to be missed is listed under limitations in [OPERATIONS.md](OPERATIONS.md).

### Remaining false positives

- A list unpacked into one name replaces a length check and an index: AG001.
- Tests moved into a package with the same name as the application: AG005. Python would import the test package.
- `out, err = f()` rewritten as attributes of one result: AG008, twice.
- Deleting a check together with its input also reports the changed input: AG008.

On this repository's own history the scan reports 3 blocking findings over 4 milestones. All come from
one rewrite that moved checks into a shared helper.

## Speed

Target: 500 changed files, 5 MiB, p95 of at most 5 s over 30 runs after 5 warm-ups, on a four-core Linux
machine with 16 GiB.

**Not met on the test laptop.** Both full runs failed. In the last one, no run finished within 5 s.
The reference machine has not been measured.

| Run | Machine | Median | p95 | Plain `ast.parse` of the fixture |
| --- | --- | --- | --- | --- |
| 2 warm-ups, 8 runs, slightly earlier engine | quiet | 4.38 s | 4.49 s | 2.35 s, measured earlier that day |
| 5 warm-ups, 30 runs, commit `158323e` | 100% busy | 7.17 s | 7.54 s | 9.97 s, measured afterwards |
| **5 warm-ups, 30 runs, commit `b499702`** | below 30% load at the start | **5.88 s** | **7.25 s** | 4.26 s before, 3.06 s after |

The last column does not involve AssertGuard. It shows how much slower the machine itself was.
That may explain the difference to the short run, but it does not prove that the target would be met on a
quiet machine.

`158323e` and `b499702` were also run alternately, 10 times each: median 5.63 s and 5.92 s, fastest 5.46 s
and 5.29 s. The ranges overlap, so the last change shows no clear slowdown. A small one cannot be excluded.

Seconds of the last full run: 6.14, 5.879, 6.346, 6.343, 5.477, 7.252, 6.001, 5.777, 5.624, 5.881, 5.558,
5.894, 5.809, 5.657, 5.378, 5.808, 6.66, 6.099, 5.461, 5.894, 5.794, 6.179, 7.716, 5.611, 6.042, 5.531,
5.194, 6.956, 6.228, 5.587.

| | |
| --- | --- |
| Hardware | Laptop, Intel Core i7-8650U (15 W, 4 cores), 8 GB for the Docker virtual machine. **Not the reference machine.** |
| System | Alpine container on WSL2, pinned to four physical cores, no network |
| Python | 3.12.16 |
| Fixture | Revision 1, 500 files, 5,352,755 bytes, SHA-256 `0aafdcf69051c03c61119a38c8244bcea65fdef96cc9e2cf18ee50ba521aed5d` |
| Peak memory | 138 MiB per process, one parent and four workers |
