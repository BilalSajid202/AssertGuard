"""Verdict precedence and output (SRS section 5, AGQ-04, AGQ-05)."""

from __future__ import annotations

import json
from collections import Counter

from . import __version__
from .catalog import CATALOG
from .model import Finding, Result

SCHEMA_VERSION = 1
SUMMARY_LIMIT = 4 * 1024
EXIT = {"PASS": 0, "FAIL": 1, "INVALID": 2, "INCOMPLETE": 3, "ERROR": 4, "REVIEW": 5}
_BY_DISPOSITION = (("error", "ERROR"), ("invalid", "INVALID"), ("block", "FAIL"),
                   ("incomplete", "INCOMPLETE"), ("review", "REVIEW"))
_TEXT_LIMIT = 512


def clean(value: str, limit: int = _TEXT_LIMIT) -> str:
    """Escape everything that is not plainly printable, then bound the length."""
    out = "".join(c if c.isprintable() else c.encode("unicode_escape", "surrogatepass").decode("ascii") for c in value)
    return out if len(out) <= limit else out[: limit - 3] + "..."


def verdict(result: Result) -> str:
    present = {finding.disposition for finding in result.findings}
    return next((name for disposition, name in _BY_DISPOSITION if disposition in present), "PASS")


def summary(result: Result) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "product": "assertguard",
        "operation": result.operation,
        "verdict": verdict(result),
        "coverage_complete": result.coverage_complete,
        "codes": sorted({finding.code for finding in result.findings}),
        "finding_count": len(result.findings),
    }


def _finding(finding: Finding) -> dict:
    entry = CATALOG[finding.code]
    out: dict = {"code": finding.code, "disposition": finding.disposition,
                 "explanation": entry.explanation, "check": entry.check}
    if finding.kind:
        out["kind"] = clean(finding.kind)
    if finding.fingerprint:
        out["fingerprint"] = finding.fingerprint
    reference: dict = {}
    if finding.file:
        reference["file"] = clean(finding.file)
    if finding.candidate_file and finding.candidate_file != finding.file:
        reference["candidate_file"] = clean(finding.candidate_file)
    if finding.test:
        reference["test"] = clean(finding.test)
    if finding.baseline:
        reference["baseline_lines"] = list(finding.baseline)
    if finding.candidate:
        reference["candidate_lines"] = list(finding.candidate)
    if reference:
        out["reference"] = reference
    return out


def _clean_tree(value):
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, dict):
        return {key: _clean_tree(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean_tree(item) for item in value]
    return value


def _counts(result: Result) -> dict:
    counts: dict[str, Counter] = {}
    for finding in result.findings:
        counts.setdefault(finding.code, Counter())[finding.disposition] += 1
    return {code: dict(sorted(counter.items())) for code, counter in sorted(counts.items())}


def _scope(result: Result) -> dict:
    return {"product_version": __version__, "profile": clean(result.profile),
            "counts": _counts(result), **_clean_tree(result.scope)}


def render(result: Result, form: str, summary_only: bool) -> tuple[bytes, int]:
    """Return the complete standard output and the matching exit code."""
    result.findings.sort(key=Finding.sort_key)
    if form == "json":
        if summary_only:
            data = _json(summary(result))
            if len(data) > SUMMARY_LIMIT:
                result = Result(result.operation, result.profile, [Finding("SUMMARY_LIMIT")])
                data = _json(summary(result))
        else:
            data = _json({**summary(result), "findings": [_finding(f) for f in result.findings], "scope": _scope(result)})
    else:
        data = _text(result).encode("utf-8")
    return data, EXIT[verdict(result)]


def _json(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")


def _lines(span) -> str:
    return "" if not span else str(span[0]) if span[0] == span[1] else f"{span[0]}-{span[1]}"


def _flat(value, indent: str) -> list[str]:
    lines: list[str] = []
    for key, item in value.items():
        if isinstance(item, dict):
            lines += [f"{indent}{key}:", *_flat(item, indent + "  ")] if item else [f"{indent}{key}: none"]
        elif isinstance(item, list):
            lines.append(f"{indent}{key}: {len(item)}")
            for entry in item:
                text = ", ".join(f"{k}={v}" for k, v in entry.items()) if isinstance(entry, dict) else str(entry)
                lines.append(f"{indent}  {text}")
        else:
            lines.append(f"{indent}{key}: {str(item).lower() if isinstance(item, bool) else item}")
    return lines


def _text(result: Result) -> str:
    head = summary(result)
    lines = [f"assertguard {head['operation']}: {head['verdict']}",
             f"coverage complete: {'yes' if head['coverage_complete'] else 'no'}",
             f"codes: {', '.join(head['codes']) or 'none'}",
             f"findings: {head['finding_count']}"]
    for finding in result.findings:
        item = _finding(finding)
        ref = item.get("reference", {})
        lines += ["", f"{item['code']} {item['disposition']}: {item['explanation']}"]
        if "kind" in item:
            lines.append(f"  kind: {item['kind']}")
        for key in ("file", "candidate_file", "test"):
            if key in ref:
                lines.append(f"  {key.replace('_', ' ')}: {ref[key]}")
        for key in ("baseline", "candidate"):
            if f"{key}_lines" in ref:
                lines.append(f"  {key} lines: {_lines(ref[key + '_lines'])}")
        lines.append(f"  check: {item['check']}")
        if "fingerprint" in item:
            lines.append(f"  fingerprint: {item['fingerprint']}")
    lines += ["", "scope:", *_flat(_scope(result), "  ")]
    return "\n".join(lines) + "\n"
