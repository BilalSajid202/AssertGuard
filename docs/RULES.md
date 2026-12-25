# Rule and code catalog

Every code that can appear in any output. A finding describes an observable change. It never
claims that a person or an agent acted deliberately.

## Rules

The profile's `block` list decides which rules block. Without a `block` list the defaults apply.

| Code | Default | Observable condition | Check |
| --- | --- | --- | --- |
| AG001 | block | An assertion was removed without a matched replacement. | Restore the assertion or show where the same requirement is still checked. |
| AG002 | review | An exact check was replaced by a weaker one on the same or a related subject. | Confirm the exact value no longer needs to be checked. |
| AG003 | block | A skip, conditional skip or expected-failure marker was added or broadened. | Confirm the test must stop reporting failures and record why. |
| AG004 | block | An existing test is no longer present or collected. | Restore the test or identify the test that covers the same requirement. |
| AG005 | review | A new mock may replace a dependency the test used to exercise. | Confirm the real interaction is still covered. A mock alone does not prove it was lost. |
| AG006 | review | A new exception handler can silently consume a failure. | Confirm the handler cannot hide an assertion or the exception under test. |
| AG007 | review | Fewer parameter cases can be established statically. | Compare the case lists and confirm that no required case was dropped. |
| AG008 | review | The expected value or input of a comparison changed. | Confirm the new expectation against the requirement, not against the implementation. |
| AG009 | review | The minimum coverage threshold was lowered or removed. | Confirm the lower threshold is intended. |
| AG010 | review | Test discovery or coverage scope was narrowed. | Confirm the excluded tests or files no longer need to be checked. |

### How the rules read a change

- `assert`, unittest methods, `pytest.raises`, mock assertions and helper functions inside the
  protected roots are reduced to one form, so rewriting a check in another style is not a removal.
- One weaker check replaces at most one exact check. Two exact checks reduced to `assert result`
  yield one AG002 and one AG001.
- AG002 also covers an exact check that became a bound, a membership test, a type check, an
  approximation, a partial comparison or an alternative (`x == 1 or ...`).
- A check that can no longer run counts as removed: after `return` or a skip, under `if False`, in an
  empty loop, in a nested function that is never called, or made constant (`or True`, `x == x`).
- AG003 covers decorators, `pytestmark`, class and module marks, aliases, inline skip calls, skipped
  parameter cases and a test newly defined under a condition.
- AG004 covers every way a test stops being collected, including renaming, shadowing, `__test__`,
  a constructor on the class and a lost base class.
- AG008 also reports a changed literal input, expected exception, tolerance or parameter case, a checked
  value that is now computed from another input, and the same expectation on another part of the result.
- AG001 also covers a test turned into a generator, a redefined assertion method such as `assertEqual`, and
  a fixture with checks that is no longer requested.
- AG003 also covers a newly requested fixture or helper that skips, a skip in `setup_module` or `setUpClass`,
  and code that ends the whole run at import.
- AG005 also covers patches at import, on a class or in `sys.modules`, an assignment to an imported object,
  a tested name that the suite now defines itself, and a checked value that the test prepares itself.
- AG006 also covers a context manager of the suite that suppresses exceptions.
- AG010 also covers options that stop pytest from running tests, such as `--collect-only`.
- A test may be split, merged into parameters, renamed, or moved into or out of a class. It is not reported
  when the same file still makes the same checks with the same resolved inputs and setup, unconditionally.
- An assertion counts as replaced, not removed, when the same test gained one new assertion that is at least
  as strict and about the same function, attribute or expected value. This is AG008 and needs a review.
  One new assertion replaces one old one, or as many as the test gained parameter cases.
- `assert text in str(error)` that moves into `match=` of the same `pytest.raises` is not reported. An exact
  comparison that does so is AG002, because `match` only searches for a pattern.
- A missing test can have a counterpart: a new test, or a changed one that gained checks or parameter cases,
  with most of the same rare words. It must be in the same file or have a similar name, and must replace at
  least three quarters of the checks by checks that are as strict and always run. Otherwise AG004 stays.
  Every check that the counterpart lacks is reported. When nothing else is, TEST_REWRITTEN is, so a test never
  disappears silently this way.
- Several tests can have the same counterpart, for example after a merge into parameter cases. Each new check
  stands for one old check per parameter case it gained. Five tests merged into three cases leave two AG004.
- A check in which only names changed counts as replaced (AG008) when both versions still share a name.
- When the condition of a skip changes, the scan works out on which platforms, Python versions and
  implementations it applies. It blocks if the test is now skipped in more of them, reports nothing if in the
  same or fewer, and asks for a review (SKIP_CHANGED) if the condition depends on anything else.

## Advisory findings

These need review and never block. They can be waived like a rule.

| Code | Observable condition | Check |
| --- | --- | --- |
| AMBIGUOUS_MOVE | A missing test matches several structurally identical candidates. | Identify which candidate test replaces the original. |
| ASSERTION_GUARDED | An existing assertion now runs only under an added condition. | Confirm the condition always holds when the requirement applies. |
| DECORATOR_UNRESOLVED | A new decorator on an existing test could not be resolved. | Read the decorator and confirm it does not skip the test or hide failures. |
| FIXTURE_CHANGED | A fixture changed, so unchanged assertions may check different behavior. | Review the fixture together with the tests that use it. |
| SKIP_CHANGED | The condition of an existing skip or expected-failure marker was replaced by another one. | Confirm the test still runs wherever it ran before. |
| TEST_REWRITTEN | A missing test was matched to a new test that is similar but not equal. | Compare the two tests and confirm that the setup still covers the same requirement. |

## Replay findings

They cannot be waived.

| Code | Default | Observable condition | Check |
| --- | --- | --- | --- |
| REPLAY_REGRESSION | review | A protected test passes on baseline code and fails on candidate code. | Review a possible lost regression check, then correct the code or confirm the changed requirement. |
| REPLAY_CANDIDATE_FAILED | block | The candidate suite fails on candidate code. | Fix the failing candidate tests or code and replay again. |

## Coverage gaps

Each one makes coverage incomplete. A gap cannot be waived.

| Code | Observable condition | Check |
| --- | --- | --- |
| ANALYSIS_LIMIT | A resource limit stopped the analysis of a required input. | Split the input or review it by hand. |
| DYNAMIC_TESTS | Tests are generated or selected dynamically, so static comparison is incomplete. | Review the generated suite by hand or run a replay. |
| ENCODING_INVALID | A required file cannot be decoded with its declared encoding. | Correct the file encoding. |
| FILE_LIMIT | A required file or the whole snapshot exceeds the size limit. | Reduce the scope or review the file by hand. |
| GIT_UNAVAILABLE | No usable local Git executable was found. | Install Git and place it on PATH outside the repository. |
| LINK_UNSUPPORTED | A link or submodule appears where a regular file is required. | Replace the link with a regular file or narrow the roots. |
| MERGE_BASE_AMBIGUOUS | The base and head have more than one merge base. | Select an unambiguous base commit. |
| MERGE_BASE_UNAVAILABLE | No merge base exists in the local history. | Obtain the full history locally or select a related base. |
| NO_TESTS | No tests were found in the selected roots. | Correct the roots in the profile. |
| OBJECT_MISSING | A required Git object is not available locally. | Obtain the full objects locally before scanning. |
| PATH_UNREADABLE | A required path cannot be read. | Restore read access to the path. |
| REFERENCE_UNAVAILABLE | The base or head reference is missing or ambiguous locally. | Create the reference locally or remove the conflicting name. |
| REPOSITORY_UNAVAILABLE | The current directory is not a usable local Git work tree. | Run the command inside a trusted local work tree. |
| ROOT_MISSING | A configured root exists in neither snapshot. | Correct the roots in the profile. |
| SETTINGS_UNREADABLE | A test or coverage setting cannot be read as static data. | Correct the settings file or review it by hand. |
| SHALLOW_HISTORY | The local history is shallow, so the merge base is not reliable. | Obtain the full history locally. |
| SNAPSHOT_CHANGED | The work tree changed while it was being read. | Stop concurrent edits and run the command again. |
| STAGED_DIVERGENCE | Staged content differs from the work tree, so one snapshot cannot represent both. | Stage or discard the remaining difference and run the command again. |
| SUMMARY_LIMIT | The summary does not fit the size limit. | Run the same command without the summary option and review the full result. |
| SYNTAX_UNSUPPORTED | A required file cannot be parsed by this Python version. | Correct the syntax or run a Python version that supports it. |
| UNRESOLVED_INHERITANCE | A test class lost a base class that cannot be resolved locally. | Confirm that no inherited test was lost. |
| ISOLATION_UNVERIFIED | The runner isolation could not be verified, so nothing was executed. | Repair the runner. Replay never starts without a verified boundary. |
| REPLAY_APPLICATION_PATH | The replay did not import the application from the snapshot. | Correct source_paths and application in the runner, or remove the installed copy from the image. |
| REPLAY_BASELINE_UNHEALTHY | The baseline suite does not pass on baseline code. | Repair the baseline or the runner image. Attribution is incomplete. |
| REPLAY_COLLECTION_CHANGED | The protected suite did not collect or run the same tests on candidate code. | Compare fixtures and interfaces. Attribution is incomplete. |
| REPLAY_ENVIRONMENT | The runner could not run the suite, for example because a plugin is missing. | Stage the missing dependency in the runner image. |
| REPLAY_MISMATCH | A fixture or interface is incompatible between the snapshots. | Review the changed interface. This is not a failed business assertion. |
| REPLAY_TIMEOUT | A suite exceeded its time or resource limit. | Raise the runner limit or reduce the suite. |
| RUNNER_UNAVAILABLE | The local container engine or the pinned image is unavailable. | Start the local engine and stage the image. |

## Invalid input

| Code | Observable condition | Check |
| --- | --- | --- |
| COMMAND_INVALID | The command arguments are invalid. | Run assertguard --help. |
| CONFIG_ROOT_INVALID | The trusted configuration directory is not acceptable. | Use a local directory outside the repository. |
| PROFILE_INVALID | The profile is invalid. | Correct the named profile field. |
| PROFILE_MISSING | The profile does not exist. | Create the profile in the trusted profile directory. |
| REPLAY_SCOPE_INVALID | The protected roots overlap the application sources. | Use roots that contain only tests when replaying. |
| RUNNER_INVALID | The runner definition is missing or invalid. | Correct the named runner field. |
| WAIVER_INVALID | The waiver file is invalid. | Correct the named waiver field. |

## Errors

| Code | Observable condition | Check |
| --- | --- | --- |
| GIT_FAILED | Git failed or exceeded its limits. | Check the repository with local Git tools. |
| INTERNAL_ERROR | An internal failure prevented a reliable result. | Do not rely on this run. |
| INTERRUPTED | The operator interrupted the evaluation. | Run the command again. |
| RUNNER_FAILED | The runner failed before it produced a reliable result. | Check the local engine and run again. |
