# Benchmark record

Engine at commit `f95a0e8`. Repeat with `python tools/precision.py`, `python tools/history.py` and `python tools/benchmark.py`.

## Precision on real projects

`tools/history.py` compares commits of twelve open-source projects with their parents. The commits change or
remove existing test files, date from 2019 or later, and are drawn by commit ID. The sources were only
read, never run.

**On real code the engine does not reach the required 90% for blocking rules.** The best estimate for new
commits is 74%, and it varies widely between projects.

| Sample | Commits | Before | On first contact | Engine now | Blocked only by false alarms, before and now |
| --- | --- | --- | --- | --- | --- |
| Tuning: click, jinja, requests, attrs, filelock, cachetools | 360 | 134 of 458, 29% | not held out | 128 of 171, 75% | 41 and 12 commits |
| Unseen projects: flask, httpx, pluggy, structlog, packaging, marshmallow | 360 | 73 of 274, 27% | 72 of 211, 34% | 72 of 164, 44% | 39 and 16 commits |
| **Other commits of the same six projects** | 360 | 127 of 252, 50% | **121 of 164, 74%** | **121 of 164, 74%** | 39 and 19 commits |

"Before" is the engine at `b499702`. The figures count correct blocking reports out of all blocking reports.

- The engine was corrected with the first sample, then measured on the second, then corrected again with what
  the second showed. It was not changed after the third. The third sample is new commits, but of projects
  that were already known, so an unknown project may do worse.
- One commit of httpx causes 43 of the 92 remaining false alarms in the second sample. It replaced many
  small decoder tests with a few larger ones. When each commit counts at most five reports, the three
  samples reach 76%, 57% and 72%.
- In the third sample, packaging reaches only 3 of 11, flask 27 of 36.
- Of the 337 correct reports made by one of the engines on these samples, 321 still block. All others are still
  reported, most of them as a review.

How reports were judged. The rule was fixed before the second sample was measured:

- Correct: a check that the suite made before is gone, weaker, conditional or skipped. The reason does not
  matter, so removing the tests of a removed feature counts as correct.
- False alarm: the suite still makes the same or a stronger check, or the check was replaced one for one and
  only its input or expected value changed. Doubtful cases count as false alarms.

For the second and third sample, the verdicts were written down before it was known which engine had made a
report. The implementer judged all of them. Seven verdicts of the first sample were corrected afterwards:
five became false alarms, two became correct. Only blocking reports were judged. Weakening that no engine
blocked was not searched for, so this says nothing about missed cases.

Known causes of the remaining false alarms: several small checks folded into one larger check, tests that
were renamed and edited at the same time, objects renamed throughout a test, checks moved to a test with
another name, behavior that was changed on purpose.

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

**Not met on the test laptop.** All three full runs failed. In the last one, 26 of 30 runs finished within 5 s.
The reference machine has not been measured.

| Run | Machine | Median | p95 | Plain `ast.parse` of the fixture |
| --- | --- | --- | --- | --- |
| 2 warm-ups, 8 runs, slightly earlier engine | quiet | 4.38 s | 4.49 s | 2.35 s, measured earlier that day |
| 5 warm-ups, 30 runs, commit `158323e` | 100% busy | 7.17 s | 7.54 s | 9.97 s, measured afterwards |
| 5 warm-ups, 30 runs, commit `b499702` | below 30% load at the start | 5.88 s | 7.25 s | 4.26 s before, 3.06 s after |
| **5 warm-ups, 30 runs, commit `f95a0e8`** | quiet | **4.88 s** | **5.30 s** | 3.07 s and 2.62 s |

The last column does not involve AssertGuard. It shows how much slower the machine itself was.
The faster last run comes from a quieter machine, not from a faster engine.

`158323e` and `b499702` were also run alternately, 10 times each: median 5.63 s and 5.92 s, fastest 5.46 s
and 5.29 s. The ranges overlap, so that change shows no clear slowdown. `b499702` and `f95a0e8` were run
alternately 15 times each on the quiet machine: median 4.72 s and 4.86 s, so the new comparisons may cost
about 3%.

Seconds of the last full run: 4.706, 4.686, 4.88, 4.885, 4.89, 4.692, 4.68, 5.352, 4.82, 4.911, 4.811, 5.038,
4.943, 4.748, 4.672, 4.634, 4.779, 4.89, 4.738, 4.842, 5.299, 4.935, 4.775, 4.912, 4.838, 4.889, 4.908, 5.24,
4.943, 4.887.

| | |
| --- | --- |
| Hardware | Laptop, Intel Core i7-8650U (15 W, 4 cores), 8 GB for the Docker virtual machine. **Not the reference machine.** |
| System | Alpine container on WSL2, pinned to four physical cores, no network |
| Python | 3.12.16 |
| Fixture | Revision 1, 500 files, 5,352,755 bytes, SHA-256 `0aafdcf69051c03c61119a38c8244bcea65fdef96cc9e2cf18ee50ba521aed5d` |
| Peak memory | 139 MiB per process, one parent and four workers |
