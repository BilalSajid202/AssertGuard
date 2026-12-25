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

@@TABLE@@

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

@@SPEEDTEXT@@

| | |
| --- | --- |
| Hardware | Laptop, Intel Core i7-8650U (15 W, 4 cores), 8 GB for the Docker virtual machine. **Not the reference machine.** |
| System | Alpine container on WSL2, pinned to four physical cores, no network |
| Python | 3.12.16 |
| Fixture | Revision 1, 500 files, 5,352,755 bytes, SHA-256 `0aafdcf6...21aed5d` |
| Peak memory | 138 MiB per process, one parent and four workers |
