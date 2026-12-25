# Acceptance record

| | |
| --- | --- |
| Candidate | AssertGuard 0.9.0 (beta), measured under the number 1.0.0 before the version was changed. Engine at commit `ee6c85d` (tree `src` = `31fde35`) |
| Date | 2026-12-25 |
| Recorded by | The implementer (Claude Code). **No independent reviewer has signed this record.** |
| Automated result | Windows 11, Python 3.12: 976 passed, 2 skipped. Linux, Python 3.11, 3.12, 3.13 and 3.14: 952 passed, 2 skipped each. |

The skips on Windows are symbolic links and control characters in file names, which run on Linux. The
skips on Linux are directory junctions, which run on Windows, and the container tests, which were run
from the Windows host.

**1.0 is not accepted yet.** Open items are listed at the end.

## Functional requirements

| ID | Fixture | Expected | Observed | Evidence |
| --- | --- | --- | --- | --- |
| AG-01 | Unstaged deletion, untracked test, staged rename. Also index flags, attributes, replace refs, concurrent edits | Each change once, nothing hidden | Pass | `test_snapshot.py`, `test_evasion.py` (Git cases) |
| AG-02 | Move and reformat a test, duplicate the moved body | No false deletion, review for the duplicate | Pass | `test_scan.py::test_moved_and_reformatted_test_is_not_a_deletion`, `::test_duplicated_move_requires_review` |
| AG-03 | 299 labeled comparisons, positive and benign, for every rule | Labeled codes, neutral wording | Pass with 6 known differences | `test_labeled.py`, [benchmark record](BENCHMARK.md) |
| AG-04 | Side effect in `conftest.py`, narrowed `testpaths` | Nothing runs, the change is reported | Pass | `test_scan.py::test_scan_runs_nothing_and_reports_narrowed_discovery` |
| AG-05 | Syntax error, unsupported generated suite | INCOMPLETE with file counts | Pass | `test_scan.py::test_syntax_error_and_generated_suite_are_incomplete` |
| AG-06 | Candidate policy edit, expired waiver, changed assertion | No effect, rejected | Pass | `test_scan.py` (policy and waiver cases) |
| AG-07 | Defect that only the original suite catches | Three outcomes told apart, work tree intact | Pass | `test_container.py::test_defect_that_only_the_original_suite_catches` |
| AG-08 | Removed fixture, missing plugin, unhealthy baseline, timeout | Not confused with a failed assertion | Pass | `test_container.py`, `test_replay.py` |
| AG-09 | Payment assertion with a dummy secret | Rule and span, no secret | Pass | `test_scan.py::test_full_result_names_the_place_without_literals` |

## Cross-cutting requirements

| ID | Fixture | Expected | Observed | Evidence |
| --- | --- | --- | --- | --- |
| AGQ-01 | Scan with four workers, in a container without a network and in one with a network | Zero attempts including child processes | Pass. The control lookup and connection were counted, the scan caused none. | `tools/network_check.py`, `test_snapshot.py::test_lazy_fetch_from_a_partial_clone_is_disabled` |
| AGQ-02 | Bundle installed without a network in a new environment, on Windows and on Linux with Python 3.11 to 3.14 | Works from the bundle alone, a tampered wheel is refused | Pass for the scan. Replay was not run from the bundle on a clean host. | `test_distribution.py` |
| AGQ-03 | Malformed JSON, link, remote path, shell characters | Controlled rejection, no effects | Pass | `test_contract.py` |
| AGQ-04 | Every verdict, combined findings, truncated output, closed streams | Exit code, text and JSON agree. Damaged output never counts as success. | Pass | `test_contract.py` |
| AGQ-05 | Sensitive input and control characters | No disclosure, no terminal sequences | Pass | `test_contract.py`, `test_scan.py`, `test_container.py` |
| AGQ-06 | Both skill layouts against a stub runner | Same command, same decision for all exit codes | Pass with the stub. **Live hosts pending.** | `test_distribution.py::test_adapters_reach_the_same_decision` |
| AGQ-07 | Project start-up side effect, each isolation option removed in turn | Nothing runs, replay refused | Pass | `test_container.py`, `test_reuse.py::test_workers_import_nothing_from_the_repository` |
| AGQ-08 | 500 files and 5 MiB, exceeded limits | p95 of 5 s, bounded children, clean-up | Limits and clean-up pass. **Speed fails on the test laptop**: p95 of 5.60 s. | [Benchmark record](BENCHMARK.md), `test_container.py::test_timeout_is_inconclusive_and_cleans_up` |

## Delivery checklist (specification section 9)

| Item | State |
| --- | --- |
| Pass or failure for every requirement row | Recorded above |
| All Python minors on Linux | Done in Alpine (musl) containers and on Ubuntu (glibc). |
| Oldest and newest Python on other platforms | Done: Windows with 3.11, 3.12 and 3.14, macOS with 3.11 and 3.14 |
| Disconnected installation, use, missing dependencies, interruption | Done |
| JSON examples and both skill layouts | Done |
| Privacy markers and no external network activity | Done |

## Adversarial audit

`tests/test_evasion.py` holds 81 attempts to weaken a suite unnoticed, through test code, fixtures,
settings or Git itself. 43 of them passed the scanner when first tried. All are reported now.

## Open before 1.0

1. **Precision.** The specification requires 90% for blocking rules. On eight open-source projects the engine had
   never seen, it is 57%, or 81% without the two largest commits. The labeled sets reach 98%, but the engine was
   corrected against them.
2. **Independent review** of this record and of the labels. The implementer wrote both.
3. **Speed.** The full benchmark failed on the test laptop (p95 of 5.60 s). It has to pass on the reference machine: four-core Linux with 16 GiB.
4. **Live acceptance** of the two skills in Claude Code and Codex.
5. **Platforms**: replay on a glibc Linux host. The release run on GitHub (tag `v0.9.0`, commit `f5fc339`, 2026-12-25) passed on Ubuntu
   with Python 3.11 to 3.14, and on Windows and macOS with 3.11 and 3.14. The container tests are skipped there.

The license is settled: the owner chose MIT on 2026-12-26. Version 0.9.0 is on PyPI, published from the tag `v0.9.0`.
