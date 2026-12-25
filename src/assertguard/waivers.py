"""Reviewer-owned waivers (AG-06).

A waiver covers one rule, one test and one fingerprint until one date. The
fingerprint includes the normalized candidate test, so any later edit to that
test invalidates it.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path

from .catalog import WAIVABLE, WAIVED
from .model import Finding, Stop
from .profile import check_keys, read_config

_KEYS = {"rule", "test", "fingerprint", "reason", "expires"}


def today() -> date:
    return datetime.now(timezone.utc).date()


def load_waivers(root: Path, name: str) -> list[dict]:
    try:
        raw = read_config(root, f"waivers/{name}.json", "ABSENT", "WAIVER_INVALID")
    except Stop as stop:
        if stop.code == "ABSENT":
            return []
        raise
    items = check_keys(raw, {"waivers"}, set(), "WAIVER_INVALID")["waivers"]
    if not isinstance(items, list):
        raise Stop("WAIVER_INVALID", "waivers must be a list")
    seen = set()
    for item in items:
        check_keys(item, _KEYS, set(), "WAIVER_INVALID")
        if any(not isinstance(item[key], str) or not item[key].strip() for key in _KEYS):
            raise Stop("WAIVER_INVALID", "every waiver value must be a nonempty string")
        if item["rule"] not in WAIVABLE:
            raise Stop("WAIVER_INVALID", "rule must be one waivable rule ID")
        if not re.fullmatch(r"[0-9a-f]{32}", item["fingerprint"]):
            raise Stop("WAIVER_INVALID", "fingerprint must be copied from a finding")
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", item["expires"]):
                raise ValueError
            date.fromisoformat(item["expires"])
        except ValueError:
            raise Stop("WAIVER_INVALID", "expires must be a date in the form YYYY-MM-DD") from None
        identity = (item["rule"], item["test"], item["fingerprint"])
        if identity in seen:
            raise Stop("WAIVER_INVALID", "duplicate waiver")
        seen.add(identity)
    return items


def apply_waivers(waivers: list[dict], findings: list[Finding]) -> dict:
    """Mark waived findings in place and return the counts for the full scope."""
    counts = {"applied": 0, "expired": 0, "unmatched": 0}
    by_identity = {(f.code, f.test or f.file, f.fingerprint): f for f in findings if f.code in WAIVABLE}
    for item in waivers:
        finding = by_identity.get((item["rule"], item["test"], item["fingerprint"]))
        if date.fromisoformat(item["expires"]) < today():
            counts["expired"] += 1
        elif finding is None:
            counts["unmatched"] += 1
        else:
            finding.disposition = WAIVED
            counts["applied"] += 1
    return counts
