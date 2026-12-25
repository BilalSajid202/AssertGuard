"""Three-suite replay and its interpretation (AG-07, AG-08)."""

from __future__ import annotations

import io
import tarfile
import time
from dataclasses import dataclass, field

from .model import Finding, Result, Stop
from .runner import Engine, Runner
from .snapshot import SETTINGS, Side, Snapshot, in_scope, is_settings, under

LABELS = {"pass": "pass", "failed": "assertion failure", "mismatch": "fixture or interface mismatch",
          "environment": "environment failure", "timeout": "timeout", "empty": "no tests collected", "not run": "not run"}


@dataclass
class Suite:
    """One interpreted run. Node IDs may contain parameter values and stay internal."""

    state: str
    outcomes: dict[str, str] = field(default_factory=dict)
    modules: dict[str, str] = field(default_factory=dict)
    seconds: float = 0.0

    def named(self, *kinds: str) -> list[str]:
        return [node for node, kind in self.outcomes.items() if kind in kinds]


def interpret(raw: dict) -> Suite:
    status = raw["status"]
    if status == "isolation":
        raise Stop("ISOLATION_UNVERIFIED", "the container does not confirm its boundary")
    if status == "timeout":
        return Suite("timeout")
    if status == "environment":
        return Suite("environment")
    if status != "ran":
        raise Stop("RUNNER_FAILED", "the runner returned no reliable report")
    suite = Suite("pass", raw["outcomes"], raw["modules"])
    if raw["errors"]:
        suite.state = "mismatch"
    elif raw["exit"] == 5 or not raw["collected"] and raw["exit"] == 0:
        suite.state = "empty"
    elif raw["exit"] not in (0, 1) or set(raw["collected"]) != set(raw["outcomes"]):
        suite.state = "environment"
    elif suite.named("mismatch"):
        suite.state = "mismatch"
    elif suite.named("failed"):
        suite.state = "failed"
    elif raw["exit"] != 0:
        suite.state = "environment"
    elif not suite.named("passed", "xfailed"):
        suite.state = "empty"  # every test was skipped, so nothing was observed
    return suite


def _public(node: str) -> str:
    """Drop parameter values, which can contain literals from the test."""
    return node.partition("[")[0]


def _by_test(code: str, nodes: list[str], kind: str) -> list[Finding]:
    return [Finding(code, file=test.partition("::")[0], test=test, kind=kind) for test in sorted({_public(n) for n in nodes})]


_STATE_GAPS = {"timeout": "REPLAY_TIMEOUT", "environment": "REPLAY_ENVIRONMENT", "empty": "REPLAY_COLLECTION_CHANGED"}


def decide(baseline: Suite, protected: Suite, candidate: Suite) -> tuple[list[Finding], str]:
    """Apply the replay decision table."""
    if baseline.state != "pass":
        findings = [Finding("REPLAY_BASELINE_UNHEALTHY", kind=LABELS[baseline.state])]
        if baseline.state in ("timeout", "environment"):
            findings.append(Finding(_STATE_GAPS[baseline.state], kind="protected tests on baseline code"))
        return findings, "Unhealthy baseline. Attribution incomplete."
    findings = []
    for suite, name in ((baseline, "protected tests on baseline code"), (protected, "protected tests on candidate code"),
                        (candidate, "candidate tests on candidate code")):
        if suite.state in ("pass", "failed") and (not suite.modules or any(v != "inside" for v in suite.modules.values())):
            findings.append(Finding("REPLAY_APPLICATION_PATH", kind=name))

    if protected.state in _STATE_GAPS:
        findings.append(Finding(_STATE_GAPS[protected.state], kind="protected tests on candidate code"))
    else:
        mismatched = _by_test("REPLAY_MISMATCH", protected.named("mismatch"), "protected test on candidate code")
        if protected.state == "mismatch" and not mismatched:
            mismatched = [Finding("REPLAY_MISMATCH", kind="collection error in the protected suite on candidate code")]
        findings += mismatched
        if not (protected.state == "mismatch" and not protected.outcomes):
            changed = set(baseline.outcomes) ^ set(protected.outcomes)
            changed |= {n for n in baseline.named("passed") if protected.outcomes.get(n) in ("skipped", "xfailed")}
            findings += _by_test("REPLAY_COLLECTION_CHANGED", sorted(changed), "protected test not run the same way")
    lost = [n for n in protected.named("failed") if baseline.outcomes.get(n) in ("passed", "xfailed")]
    findings += _by_test("REPLAY_REGRESSION", lost, "protected test fails on candidate code")

    if candidate.state in _STATE_GAPS:
        findings.append(Finding(_STATE_GAPS[candidate.state], kind="candidate tests on candidate code"))
    elif candidate.state == "mismatch":
        findings += _by_test("REPLAY_MISMATCH", candidate.named("mismatch"), "candidate test on candidate code") or \
            [Finding("REPLAY_MISMATCH", kind="collection error in the candidate suite")]
    findings += _by_test("REPLAY_CANDIDATE_FAILED", candidate.named("failed"), "candidate test fails")

    if any(f.disposition == "incomplete" for f in findings):
        conclusion = "Fixture, interface or environment mismatch. Attribution incomplete."
    elif lost and candidate.state == "pass":
        conclusion = "Review a possible lost regression check."
    elif candidate.state == "failed":
        conclusion = "Candidate suite fails."
    else:
        conclusion = "Observed cases pass. Static findings still apply."
    return findings, conclusion


def _archive(files: dict[str, tuple[Side, str]]) -> bytes:
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for path in sorted(files):
            side, mode = files[path]
            data = side.read(path)
            if data is None:
                continue
            info = tarfile.TarInfo(path)
            info.size = len(data)
            info.mode = 0o755 if mode == "100755" else 0o644
            archive.addfile(info, io.BytesIO(data))
    return stream.getvalue()


def compose(snap: Snapshot) -> tuple[dict, dict, dict]:
    """Baseline tree, candidate code with protected tests, and the candidate tree with baseline settings."""
    def take(side: Side, keep) -> dict[str, tuple[Side, str]]:
        return {p: (side, f.mode) for p, f in side.files.items() if p not in side.unavailable and keep(p)}

    def setting(path: str) -> bool:
        return is_settings(snap.profile, path) and path.rpartition("/")[2] in SETTINGS

    def protected(path: str) -> bool:
        return in_scope(snap.profile, path)
    baseline = take(snap.base, lambda p: True)
    mixed = {**take(snap.candidate, lambda p: not protected(p)), **take(snap.base, protected)}
    candidate = {**take(snap.candidate, lambda p: not setting(p)), **take(snap.base, setting)}
    return baseline, mixed, candidate


def check_scope(snap_profile, runner: Runner) -> None:
    roots = (*snap_profile.roots, *snap_profile.fixtures)
    if any(under(source, root) for source in runner.source_paths for root in roots):
        raise Stop("REPLAY_SCOPE_INVALID")


def replay(snap: Snapshot, runner: Runner, result: Result) -> None:
    trees = compose(snap)
    suites: list[Suite] = []
    with Engine(runner, snap.git.root) as engine:
        for number, tree in enumerate(trees):
            if suites and suites[0].state != "pass":
                suites.append(Suite("not run"))
                continue
            present = [r for r in snap.profile.roots if any(under(p, r) for p in tree)]
            if not present:
                suites.append(Suite("empty"))
                continue
            started = time.monotonic()
            suite = interpret(engine.execute({"roots": present, "suite": number}, _archive(tree)))
            suite.seconds = round(time.monotonic() - started, 2)
            suites.append(suite)
    findings, conclusion = decide(*suites)
    result.findings += findings
    names = ("protected_tests_on_baseline_code", "protected_tests_on_candidate_code", "candidate_tests_on_candidate_code")
    result.scope["replay"] = {
        "conclusion": conclusion, "runner": runner.name, "image": runner.image,
        **{name: {"outcome": LABELS[s.state], "tests": len(s.outcomes), "failed": len(s.named("failed")),
                  "mismatched": len(s.named("mismatch")), "skipped": len(s.named("skipped")), "seconds": s.seconds}
           for name, s in zip(names, suites)}}
    result.scope["unavailable"] += [{"path": f.file or f.kind, "reason": f.code} for f in findings if f.disposition == "incomplete"]
