"""Shared result types."""

from __future__ import annotations

from dataclasses import dataclass, field

from .catalog import CATALOG

Span = tuple[int, int]


class Stop(Exception):
    """Ends an operation early with one catalogued code.

    ``detail`` is a fixed product-written phrase. It never carries input values.
    """

    def __init__(self, code: str, detail: str = "", file: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.file = file


@dataclass
class Finding:
    code: str
    file: str = ""
    test: str = ""
    kind: str = ""
    baseline: Span | None = None
    candidate: Span | None = None
    candidate_file: str = ""
    material: str = ""  # normalized source; hashed into the fingerprint, never printed
    disposition: str = ""
    fingerprint: str = ""
    # Identity of the baseline check and the setup it needs, to recognize a move. Internal.
    lost: tuple[str, frozenset[str] | None] | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if not self.disposition:
            self.disposition = CATALOG[self.code].disposition

    def sort_key(self) -> tuple:
        return (self.code, self.file, self.baseline or (0, 0), self.candidate or (0, 0),
                self.test, self.kind, self.fingerprint)


@dataclass
class Result:
    operation: str
    profile: str = ""
    findings: list[Finding] = field(default_factory=list)
    scope: dict = field(default_factory=dict)

    @property
    def coverage_complete(self) -> bool:
        return not any(f.disposition in ("incomplete", "invalid", "error") for f in self.findings)
