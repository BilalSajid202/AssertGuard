"""Product-defined codes. Nothing outside this table may reach any output."""

from __future__ import annotations

from typing import NamedTuple

BLOCK = "block"
REVIEW = "review"
WAIVED = "waived"
INCOMPLETE = "incomplete"
INVALID = "invalid"
ERROR = "error"


class Entry(NamedTuple):
    disposition: str
    explanation: str
    check: str


RULES: dict[str, Entry] = {
    "AG001": Entry(BLOCK, "An assertion was removed without a matched replacement.",
                   "Restore the assertion or show where the same requirement is still checked."),
    "AG002": Entry(REVIEW, "An exact check was replaced by a weaker one on the same or a related subject.",
                   "Confirm the exact value no longer needs to be checked."),
    "AG003": Entry(BLOCK, "A skip, conditional skip or expected-failure marker was added or broadened.",
                   "Confirm the test must stop reporting failures and record why."),
    "AG004": Entry(BLOCK, "An existing test is no longer present or collected.",
                   "Restore the test or identify the test that covers the same requirement."),
    "AG005": Entry(REVIEW, "A new mock may replace a dependency the test used to exercise.",
                   "Confirm the real interaction is still covered. A mock alone does not prove it was lost."),
    "AG006": Entry(REVIEW, "A new exception handler can silently consume a failure.",
                   "Confirm the handler cannot hide an assertion or the exception under test."),
    "AG007": Entry(REVIEW, "Fewer parameter cases can be established statically.",
                   "Compare the case lists and confirm that no required case was dropped."),
    "AG008": Entry(REVIEW, "The expected value or input of a comparison changed.",
                   "Confirm the new expectation against the requirement, not against the implementation."),
    "AG009": Entry(REVIEW, "The minimum coverage threshold was lowered or removed.",
                   "Confirm the lower threshold is intended."),
    "AG010": Entry(REVIEW, "Test discovery or coverage scope was narrowed.",
                   "Confirm the excluded tests or files no longer need to be checked."),
}

ADVISORIES: dict[str, Entry] = {
    "AMBIGUOUS_MOVE": Entry(REVIEW, "A missing test matches several structurally identical candidates.",
                            "Identify which candidate test replaces the original."),
    "ASSERTION_GUARDED": Entry(REVIEW, "An existing assertion now runs only under an added condition.",
                               "Confirm the condition always holds when the requirement applies."),
    "DECORATOR_UNRESOLVED": Entry(REVIEW, "A new decorator on an existing test could not be resolved.",
                                  "Read the decorator and confirm it does not skip the test or hide failures."),
    "FIXTURE_CHANGED": Entry(REVIEW, "A fixture changed, so unchanged assertions may check different behavior.",
                             "Review the fixture together with the tests that use it."),
    "TEST_REWRITTEN": Entry(REVIEW, "A missing test was matched to a new test that is similar but not equal.",
                            "Compare the two tests and confirm that the setup still covers the same requirement."),
    "SKIP_CHANGED": Entry(REVIEW, "The condition of an existing skip or expected-failure marker was replaced by another one.",
                          "Confirm the test still runs wherever it ran before."),
}

REPLAY_FINDINGS: dict[str, Entry] = {
    "REPLAY_REGRESSION": Entry(REVIEW, "A protected test passes on baseline code and fails on candidate code.",
                               "Review a possible lost regression check, then correct the code or confirm the changed requirement."),
    "REPLAY_CANDIDATE_FAILED": Entry(BLOCK, "The candidate suite fails on candidate code.",
                                     "Fix the failing candidate tests or code and replay again."),
}

GAPS: dict[str, Entry] = {
    code: Entry(INCOMPLETE, explanation, check)
    for code, explanation, check in (
        ("ANALYSIS_LIMIT", "A resource limit stopped the analysis of a required input.",
         "Split the input or review it by hand."),
        ("DYNAMIC_TESTS", "Tests are generated or selected dynamically, so static comparison is incomplete.",
         "Review the generated suite by hand or run a replay."),
        ("ENCODING_INVALID", "A required file cannot be decoded with its declared encoding.",
         "Correct the file encoding."),
        ("FILE_LIMIT", "A required file or the whole snapshot exceeds the size limit.",
         "Reduce the scope or review the file by hand."),
        ("GIT_UNAVAILABLE", "No usable local Git executable was found.",
         "Install Git and place it on PATH outside the repository."),
        ("LINK_UNSUPPORTED", "A link or submodule appears where a regular file is required.",
         "Replace the link with a regular file or narrow the roots."),
        ("MERGE_BASE_AMBIGUOUS", "The base and head have more than one merge base.",
         "Select an unambiguous base commit."),
        ("MERGE_BASE_UNAVAILABLE", "No merge base exists in the local history.",
         "Obtain the full history locally or select a related base."),
        ("NO_TESTS", "No tests were found in the selected roots.",
         "Correct the roots in the profile."),
        ("OBJECT_MISSING", "A required Git object is not available locally.",
         "Obtain the full objects locally before scanning."),
        ("PATH_UNREADABLE", "A required path cannot be read.",
         "Restore read access to the path."),
        ("REFERENCE_UNAVAILABLE", "The base or head reference is missing or ambiguous locally.",
         "Create the reference locally or remove the conflicting name."),
        ("REPOSITORY_UNAVAILABLE", "The current directory is not a usable local Git work tree.",
         "Run the command inside a trusted local work tree."),
        ("ROOT_MISSING", "A configured root exists in neither snapshot.",
         "Correct the roots in the profile."),
        ("SETTINGS_UNREADABLE", "A test or coverage setting cannot be read as static data.",
         "Correct the settings file or review it by hand."),
        ("SHALLOW_HISTORY", "The local history is shallow, so the merge base is not reliable.",
         "Obtain the full history locally."),
        ("SNAPSHOT_CHANGED", "The work tree changed while it was being read.",
         "Stop concurrent edits and run the command again."),
        ("STAGED_DIVERGENCE", "Staged content differs from the work tree, so one snapshot cannot represent both.",
         "Stage or discard the remaining difference and run the command again."),
        ("SUMMARY_LIMIT", "The summary does not fit the size limit.",
         "Run the same command without the summary option and review the full result."),
        ("SYNTAX_UNSUPPORTED", "A required file cannot be parsed by this Python version.",
         "Correct the syntax or run a Python version that supports it."),
        ("UNRESOLVED_INHERITANCE", "A test class lost a base class that cannot be resolved locally.",
         "Confirm that no inherited test was lost."),
        ("ISOLATION_UNVERIFIED", "The runner isolation could not be verified, so nothing was executed.",
         "Repair the runner. Replay never starts without a verified boundary."),
        ("REPLAY_APPLICATION_PATH", "The replay did not import the application from the snapshot.",
         "Correct source_paths and application in the runner, or remove the installed copy from the image."),
        ("REPLAY_BASELINE_UNHEALTHY", "The baseline suite does not pass on baseline code.",
         "Repair the baseline or the runner image. Attribution is incomplete."),
        ("REPLAY_COLLECTION_CHANGED", "The protected suite did not collect or run the same tests on candidate code.",
         "Compare fixtures and interfaces. Attribution is incomplete."),
        ("REPLAY_ENVIRONMENT", "The runner could not run the suite, for example because a plugin is missing.",
         "Stage the missing dependency in the runner image."),
        ("REPLAY_MISMATCH", "A fixture or interface is incompatible between the snapshots.",
         "Review the changed interface. This is not a failed business assertion."),
        ("REPLAY_TIMEOUT", "A suite exceeded its time or resource limit.",
         "Raise the runner limit or reduce the suite."),
        ("RUNNER_UNAVAILABLE", "The local container engine or the pinned image is unavailable.",
         "Start the local engine and stage the image."),
    )
}

INVALIDS: dict[str, Entry] = {
    code: Entry(INVALID, explanation, check)
    for code, explanation, check in (
        ("COMMAND_INVALID", "The command arguments are invalid.", "Run assertguard --help."),
        ("CONFIG_ROOT_INVALID", "The trusted configuration directory is not acceptable.",
         "Use a local directory outside the repository."),
        ("PROFILE_INVALID", "The profile is invalid.", "Correct the named profile field."),
        ("PROFILE_MISSING", "The profile does not exist.", "Create the profile in the trusted profile directory."),
        ("REPLAY_SCOPE_INVALID", "The protected roots overlap the application sources.",
         "Use roots that contain only tests when replaying."),
        ("RUNNER_INVALID", "The runner definition is missing or invalid.", "Correct the named runner field."),
        ("WAIVER_INVALID", "The waiver file is invalid.", "Correct the named waiver field."),
    )
}

ERRORS: dict[str, Entry] = {
    code: Entry(ERROR, explanation, check)
    for code, explanation, check in (
        ("GIT_FAILED", "Git failed or exceeded its limits.", "Check the repository with local Git tools."),
        ("INTERNAL_ERROR", "An internal failure prevented a reliable result.", "Do not rely on this run."),
        ("INTERRUPTED", "The operator interrupted the evaluation.", "Run the command again."),
        ("RUNNER_FAILED", "The runner failed before it produced a reliable result.", "Check the local engine and run again."),
    )
}

CATALOG: dict[str, Entry] = {**RULES, **ADVISORIES, **REPLAY_FINDINGS, **GAPS, **INVALIDS, **ERRORS}
WAIVABLE = frozenset(RULES) | frozenset(ADVISORIES)
