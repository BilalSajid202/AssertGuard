# Benchmark record

Engine at commit `ee6c85d`. Repeat with `python tools/precision.py`, `python tools/history.py` and `python tools/benchmark.py`.

## Precision on real projects

`tools/history.py` compares commits of twenty open-source projects with their parents. The commits change or
remove existing test files, date from 2019 or later, and are drawn by commit ID. The sources were only
read, never run.

**On real code the engine does not reach the required 90% for blocking rules.** On eight projects it had never
seen, 57% of the blocking reports are correct. Without the two largest commits it is 81%.

### New projects

starlette, urllib3, arrow, poetry-core, anyio, tox, tomlkit and typer, 60 commits each. Measured once, on the
engine named above, which was not changed afterwards.

| 480 commits | Engine at `f95a0e8` | Engine now |
| --- | --- | --- |
| **Correct blocking reports** | 429 of 763, 56% | **426 of 750, 57%** |
| At most five reports counted per commit | 65% | 68% |
| Without the two largest commits | 198 of 254, 78% | 195 of 241, 81% |
| Commits blocked | 62 | 56 |
| Of these, blocked only by false alarms | 21 | 15 |

- **Recognizing renamed and merged tests helped little here.** 13 false alarms are gone and 3 are
  new. 3 correct reports no longer block by themselves: two are now a review, for one the same test is still
  blocked by another rule.
- One commit of typer causes 278 of the 324 false alarms. It merged 67 test files into nearly equal
  ones, with a fixture that has one parameter for each variant. The engine does not count the
  parameters of a fixture as test cases.
- One commit of urllib3 causes 231 of the 426 correct reports. It dropped support for a platform together with
  its tests. The figure of 81% leaves out both commits.
- The projects differ widely: arrow 5 of 5, tox 29 of 31, starlette 22 of 24, poetry-core 38 of 45, anyio 9 of
  15, tomlkit 0 of 2, urllib3 without its largest commit 17 of 37, typer without its largest commit 75 of 82.

### Earlier samples

The engine was corrected with these samples, so the last column is not evidence for new code.

| Sample | Commits | First engine, `b499702` | On first contact | `f95a0e8` | Engine now | Blocked only by false alarms now |
| --- | --- | --- | --- | --- | --- | --- |
| click, jinja, requests, attrs, filelock, cachetools | 360 | 134 of 458, 29% | not held out | 128 of 171, 75% | 125 of 158, 79% | 12 commits |
| flask, httpx, pluggy, structlog, packaging, marshmallow | 360 | 73 of 274, 27% | 72 of 211, 34% | 72 of 164, 44% | 72 of 158, 46% | 14 commits |
| Other commits of the same six projects | 360 | 127 of 252, 50% | 121 of 164, 74% | 121 of 164, 74% | 116 of 141, 82% | 12 commits |

One commit of httpx causes 43 of the false alarms in the second sample. It replaced many small decoder tests
with a few larger ones. When each commit counts at most five reports, the samples reach 77%, 60% and 80%.

### How reports were judged

The rule was fixed before the second of the earlier samples was measured:

- Correct: a check that the suite made before is gone, weaker, conditional or skipped. The reason does not
  matter, so removing the tests of a removed feature counts as correct.
- False alarm: the suite still makes the same or a stronger check, or the check was replaced one for one and
  only its input or expected value changed. Doubtful cases count as false alarms.

Except for the first of the earlier samples, the verdicts were written down before it was known which engine
had made a report. The implementer judged all of them. Seven verdicts of that first sample were corrected
afterwards: five became false alarms, two became correct. Only blocking reports were judged. Weakening that no
engine blocked was not searched for, so this says nothing about missed cases.

Known causes of the remaining false alarms: test files merged through a parametrized fixture, several small
checks folded into one larger check or a table of cases, checks rewritten to use another interface of the
application, objects renamed throughout a test, checks moved to a test with another name, behavior that was
changed on purpose.

## Precision on labeled comparisons

Each label is a set of rule codes for one comparison. A held-out set was labeled before the engine first
ran on it, measured once, and only then used for corrections. Labels were never adjusted. The
implementer wrote all labels, so an independent review is still needed.

On the first run on unseen sets, 74% of the blocking reports were correct. The sets lean towards refactoring,
where false alarms come from.

| Set | Cases | Blocking reports correct on the first run | Blocking reports correct now |
| --- | --- | --- | --- |
| Development | 109 | not held out | 46 of 46 |
| Held out 1 | 71 | 29 of 40, 72% | 29 of 29 |
| Held out 2 | 45 | 9 of 12, 75% | 9 of 9 |
| Held out 3 | 40 | 17 of 22, 77% | 17 of 19 |
| Held out 4 | 34 | 13 of 18, 72% | 13 of 13 |
| **Held out, together** | 190 | **68 of 92, 74%** | 68 of 70 |

### By rule, all 299 cases, current engine

| Rule | True positive | False positive | False negative | Precision |
| --- | --- | --- | --- | --- |
| AG001 | 61 | 2 | 1 | 97% |
| AG002 | 26 | 0 | 0 | 100% |
| AG003 | 26 | 0 | 1 | 100% |
| AG004 | 27 | 0 | 0 | 100% |
| AG005 | 10 | 1 | 0 | 91% |
| AG006 | 8 | 0 | 0 | 100% |
| AG007 | 11 | 0 | 0 | 100% |
| AG008 | 17 | 3 | 0 | 85% |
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
- One weakened check is reported twice: AG001.

On this repository's own history the scan reports 2 blocking findings over 4 milestones. Both come from
one rewrite that moved checks into a shared helper.

## Speed

Target: 500 changed files, 5 MiB, p95 of at most 5 s over 30 runs after 5 warm-ups, on a four-core Linux
machine with 16 GiB.

**Not met on the test laptop.** All four full runs failed. In the last one, 19 of 30 runs finished within 5 s.
The reference machine has not been measured.

| Run | Machine | Median | p95 | Plain `ast.parse` of the fixture |
| --- | --- | --- | --- | --- |
| 2 warm-ups, 8 runs, slightly earlier engine | quiet | 4.38 s | 4.49 s | 2.35 s, measured earlier that day |
| 5 warm-ups, 30 runs, commit `158323e` | 100% busy | 7.17 s | 7.54 s | 9.97 s, measured afterwards |
| 5 warm-ups, 30 runs, commit `b499702` | below 30% load at the start | 5.88 s | 7.25 s | 4.26 s before, 3.06 s after |
| 5 warm-ups, 30 runs, commit `f95a0e8` | quiet | 4.88 s | 5.30 s | 3.07 s and 2.62 s |
| **5 warm-ups, 30 runs, commit `ee6c85d`** | 17% load at the start | **4.90 s** | **5.60 s** | 2.64 s and 2.38 s |

The last column does not involve AssertGuard. It shows how much slower the machine itself was.
The faster last two runs come from a quieter machine, not from a faster engine.

`158323e` and `b499702` were also run alternately, 10 times each: median 5.63 s and 5.92 s, fastest 5.46 s
and 5.29 s. The ranges overlap, so that change shows no clear slowdown. `b499702` and `f95a0e8` were run
alternately 15 times each on the quiet machine: median 4.72 s and 4.86 s, so the new comparisons may cost
about 3%. `f95a0e8` and `ee6c85d` were run alternately in two rounds of 5 runs each: medians 4.97 s and 4.72 s
against 4.98 s and 4.88 s, which is no clear difference.

Seconds of the last full run: 4.789, 5.024, 4.788, 4.94, 5.144, 5.049, 4.955, 5.087, 4.902, 5.606, 4.884, 4.9,
5.15, 5.549, 5.004, 4.841, 4.863, 4.887, 4.807, 4.898, 4.792, 5.597, 4.896, 5.193, 4.886, 4.897, 4.953, 5.026,
4.791, 4.809.

| | |
| --- | --- |
| Hardware | Laptop, Intel Core i7-8650U (15 W, 4 cores), 8 GB for the Docker virtual machine. **Not the reference machine.** |
| System | Alpine container on WSL2, pinned to four physical cores, no network |
| Python | 3.12.16 |
| Fixture | Revision 1, 500 files, 5,352,755 bytes, SHA-256 `0aafdcf69051c03c61119a38c8244bcea65fdef96cc9e2cf18ee50ba521aed5d` |
| Peak memory | 139 MiB per process, one parent and four workers |
