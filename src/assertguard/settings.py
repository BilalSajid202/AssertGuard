"""Read discovery and coverage settings as data from both snapshots (AG-04, AG009, AG010)."""

from __future__ import annotations

import configparser
import re
import shlex
import tomllib
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from .assertions import elements
from .model import Finding
from .pyindex import Index, Patterns, digest, dump, span
from .snapshot import Side, Snapshot, ancestors, under

_DISCOVERY = ("testpaths", "python_files", "python_classes", "python_functions", "norecursedirs", "addopts")
_NORECURSE = ("*.egg", ".*", "_darcs", "build", "CVS", "dist", "node_modules", "venv", "{arch}")
_VALUED = ("--ignore", "--ignore-glob", "--deselect", "-k", "-m", "-p", "-c", "--config-file", "--rootdir", "--confcutdir",
           "-o", "--override-ini", "--cov", "--cov-fail-under", "--cov-config", "--maxfail", "-n", "-W", "--tb", "-r",
           "--import-mode", "--junitxml", "--cov-report", "--durations", "--color", "--basetemp", "--log-level", "--timeout")
_NARROWING = {"--ignore": "ignored path added", "--ignore-glob": "ignored path added", "--deselect": "deselection added",
              "-k": "name selection changed", "-m": "marker selection changed", "-p": "plugin disabled",
              "-c": "configuration redirected", "--config-file": "configuration redirected",
              "--rootdir": "configuration redirected", "--confcutdir": "configuration redirected",
              "--noconftest": "configuration redirected", "-o": "setting overridden", "--override-ini": "setting overridden",
              **dict.fromkeys(("--collect-only", "--co", "--collectonly", "--setup-only", "--setuponly", "--setup-plan", "--setupplan", "--fixtures",
                               "--funcargs", "--fixtures-per-test", "--markers", "--help", "-h", "--version", "-V", "-VV", "--cache-show"),
                              "execution disabled"),
              "--no-cov": "coverage disabled",
              "--lf": "selection limited to earlier failures", "--last-failed": "selection limited to earlier failures",
              "--sw": "selection limited to earlier failures", "--stepwise": "selection limited to earlier failures"}


class _Unreadable(Exception):
    pass


@dataclass
class Pytest:
    """Effective pytest settings for one starting directory."""

    source: str = ""
    values: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def patterns(self) -> Patterns:
        plain = Patterns()
        return Patterns(self.values.get("python_files") or plain.files, self.values.get("python_classes") or plain.classes,
                        self.values.get("python_functions") or plain.functions)

    @property
    def options(self) -> list[tuple[str, str]]:
        return parse_options(self.values.get("addopts", ()))


@dataclass
class Coverage:
    source: str = ""
    threshold: float | None = None
    omit: frozenset[str] = frozenset()
    exclude: frozenset[str] = frozenset()
    include: frozenset[str] | None = None
    measured: frozenset[str] | None = None


def parse_options(words: tuple[str, ...]) -> list[tuple[str, str]]:
    result, items = [], list(words)
    while items:
        word = items.pop(0)
        name, equals, value = word.partition("=")
        if word.startswith("--"):
            if not equals and name in _VALUED and items and (name != "--cov" or not items[0].startswith("-")):
                value = items.pop(0)
            result.append((name, value))
        elif word.startswith("-") and len(word) > 1:
            name = word[:2]
            if name in _VALUED:
                result.append((name, word[2:].removeprefix("=") if len(word) > 2 else items.pop(0) if items else ""))
            else:
                result.append((word, ""))
        else:
            result.append(("", word))
    return result


def _words(value, *, shell: bool) -> tuple[str, ...]:
    if isinstance(value, list):
        if not all(isinstance(item, str) for item in value):
            raise _Unreadable
        return tuple(value)
    if not isinstance(value, str):
        raise _Unreadable
    if not shell:
        return tuple(value.split())
    try:
        return tuple(shlex.split(value, comments=False))
    except ValueError:
        raise _Unreadable from None


def _ini(data: bytes) -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser(strict=False, inline_comment_prefixes=None)
    parser.optionxform = str.lower
    try:
        parser.read_string(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, configparser.Error):
        raise _Unreadable from None
    return parser


def _toml(data: bytes) -> dict:
    try:
        return tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
        raise _Unreadable from None


def _table(value, *path: str) -> dict | None:
    for part in path:
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    if not isinstance(value, dict):
        raise _Unreadable
    return value


def _pytest_table(name: str, data: bytes) -> dict | None:
    """Return the pytest settings of one file, or None when pytest would pass over it."""
    if name in ("pytest.toml", ".pytest.toml"):
        return _table(_toml(data), "pytest") or {}
    if name == "pyproject.toml":
        table = _toml(data)
        old = _table(table, "tool", "pytest", "ini_options")
        if old is not None:
            return old
        native = _table(table, "tool", "pytest")
        return native
    parser = _ini(data)
    section = "tool:pytest" if name == "setup.cfg" else "pytest"
    if parser.has_section(section):
        return dict(parser.items(section))
    return {} if name in ("pytest.ini", ".pytest.ini") else None


def pytest_settings(side: Side, directory: str, unreadable: set[str]) -> Pytest:
    """Follow pytest's search: this directory first, then each parent."""
    while True:
        for name in ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg"):
            path = f"{directory}/{name}" if directory else name
            data = side.read(path)
            if data is None:
                continue
            try:
                table = _pytest_table(name, data)
                if table is not None:
                    return Pytest(path, {key: _words(table[key], shell=True) for key in _DISCOVERY if key in table})
            except _Unreadable:
                unreadable.add(path)
        if not directory:
            return Pytest()
        directory = directory.rpartition("/")[0]


def _lines(value) -> frozenset[str]:
    if value is None:
        return frozenset()
    items = value if isinstance(value, list) else re.split(r"[\n,]", value) if isinstance(value, str) else None
    if items is None or not all(isinstance(i, str) for i in items):
        raise _Unreadable
    return frozenset(i.strip() for i in items if i.strip())


def coverage_settings(side: Side, unreadable: set[str]) -> Coverage:
    for name in (".coveragerc", ".coveragerc.toml", "setup.cfg", "tox.ini", "pyproject.toml"):
        data = side.read(name)
        if data is None:
            continue
        try:
            if name.endswith(".toml"):
                sections = _table(_toml(data), "tool", "coverage") or {}
                run, report = _table(sections, "run") or {}, _table(sections, "report") or {}
            else:
                parser = _ini(data)
                prefix = "" if name == ".coveragerc" else "coverage:"
                run, report = ({k: v for k, v in parser.items(prefix + s)} if parser.has_section(prefix + s) else {}
                               for s in ("run", "report"))
                sections = {**run, **report}
            if not sections and name != ".coveragerc":
                continue
            threshold = report.get("fail_under")
            if threshold is not None and (isinstance(threshold, bool) or not isinstance(threshold, (int, float, str))):
                raise _Unreadable
            try:
                number = float(threshold) if threshold is not None else None
            except ValueError:
                raise _Unreadable from None
            included = _lines(run.get("include")) | _lines(report.get("include"))
            measured = _lines(run.get("source")) | _lines(run.get("source_pkgs"))
            return Coverage(name, number, _lines(run.get("omit")) | _lines(report.get("omit")),
                            _lines(report.get("exclude_lines")) | _lines(report.get("exclude_also")),
                            included or None, measured or None)
        except _Unreadable:
            unreadable.add(name)
            return Coverage(name)
    return Coverage()


def patterns_for(snap: Snapshot, side: Side) -> Patterns:
    """Union over every applicable directory, so a nested setting cannot hide a test."""
    ignored: set[str] = set()
    found = [pytest_settings(side, directory, ignored).patterns for directory in ancestors(snap.profile)]
    result = found[0]
    for item in found[1:]:
        result = result.union(item)
    return result


def _covered(path: str, places: tuple[str, ...]) -> bool:
    return any(under(path, p.rstrip("/").removeprefix("./") or ".") or any(c in p for c in "*?[") and
               any(fnmatchcase("/".join(path.split("/")[:n]), p.rstrip("/")) for n in range(1, path.count("/") + 2)) for p in places)


def _pattern_removed(old: tuple[str, ...], new: tuple[str, ...]) -> bool:
    def kept(pattern: str) -> bool:
        return any(pattern == other or pattern.startswith(other) or "*" in other and fnmatchcase(pattern, other) for other in new)
    return not all(kept(pattern) for pattern in old)


def compare_settings(snap: Snapshot) -> tuple[list[Finding], frozenset[str]]:
    """Return findings and the marker names used by the selection expression."""
    findings: dict[tuple, Finding] = {}
    broken_old: set[str] = set()
    broken_new: set[str] = set()
    names: set[str] = set()

    def report(code: str, kind: str, file: str, before, after) -> None:
        material = f"{before}|{after}"
        findings.setdefault((code, kind, material), Finding(code, file=file, test="settings", kind=kind, candidate_file=file, material=material))

    old_coverage, new_coverage = coverage_settings(snap.base, broken_old), coverage_settings(snap.candidate, broken_new)
    for directory in ancestors(snap.profile):
        old, new = pytest_settings(snap.base, directory, broken_old), pytest_settings(snap.candidate, directory, broken_new)
        file = new.source or old.source
        for name, value in (*old.options, *new.options):
            if name == "-m":
                names |= set(re.findall(r"\w+", value)) - {"not", "and", "or"}
        if old.values == new.values:
            continue
        old_paths, new_paths = old.values.get("testpaths", ()), new.values.get("testpaths", ())
        if new_paths and new_paths != old_paths:
            lost = [p for p in snap.base.files if old.patterns.file(p) and (not old_paths or _covered(p, old_paths))
                    and not _covered(p, new_paths)]
            protected = [r for r in (old_paths or snap.profile.roots) if not _covered(r, new_paths)]
            if lost or protected:
                report("AG010", "test paths narrowed", file, old_paths, new_paths)
        plain = Patterns()
        for key, before, after in (("file", old.patterns.files, new.patterns.files),
                                   ("class", old.patterns.classes, new.patterns.classes),
                                   ("function", old.patterns.functions, new.patterns.functions)):
            if before != after and _pattern_removed(before or getattr(plain, key + "s", ()), after):
                report("AG010", f"{key} name pattern removed", file, before, after)
        before, after = (set(s.values.get("norecursedirs", _NORECURSE)) for s in (old, new))
        if after - before:
            report("AG010", "excluded directory added", file, sorted(before), sorted(after))
        known = set(old.options)
        for option in new.options:
            name, value = option
            if option in known or name not in _NARROWING or name == "-p" and not value.startswith("no:"):
                continue
            report("AG009" if name == "--no-cov" else "AG010", _NARROWING[name], file, sorted(known), option)
        _compare_coverage_options(old, new, old_coverage, new_coverage, file, report)
    _compare_coverage(old_coverage, new_coverage, report)
    for path in sorted(broken_new - broken_old) + sorted(broken_new & broken_old):
        before, after = snap.base.files.get(path), snap.candidate.files.get(path)
        if before is None or after is None or before.oid != after.oid:
            findings[("SETTINGS_UNREADABLE", path)] = Finding("SETTINGS_UNREADABLE", file=path)
    for path in sorted(broken_old - broken_new):
        findings[("SETTINGS_UNREADABLE", path)] = Finding("SETTINGS_UNREADABLE", file=path)
    return list(findings.values()), frozenset(names)


def _option_threshold(settings: Pytest) -> float | None:
    values = [value for name, value in settings.options if name == "--cov-fail-under"]
    try:
        return float(values[-1]) if values else None
    except ValueError:
        return None


def _compare_coverage_options(old: Pytest, new: Pytest, old_file: Coverage, new_file: Coverage, file: str, report) -> None:
    before, after = _option_threshold(old), _option_threshold(new)
    effective = after if after is not None else new_file.threshold
    if before is not None and (effective is None or effective < before):
        report("AG009", "coverage threshold lowered" if effective is not None else "coverage threshold removed", file, before, effective)
    elif before is None and after is not None and old_file.threshold is not None and after < old_file.threshold:
        report("AG009", "coverage threshold lowered", file, old_file.threshold, after)
    measured_old = {v for n, v in old.options if n == "--cov"}
    measured_new = {v for n, v in new.options if n == "--cov"}
    if measured_old and not measured_new and (before is not None or old_file.threshold is not None):
        report("AG009", "coverage measurement removed", file, sorted(measured_old), "")
    elif "" not in measured_new and measured_new and measured_old - measured_new:
        report("AG010", "coverage scope narrowed", file, sorted(measured_old), sorted(measured_new))
    old_config = [v for n, v in old.options if n == "--cov-config"]
    new_config = [v for n, v in new.options if n == "--cov-config"]
    if new_config and new_config != old_config:
        report("AG010", "coverage configuration redirected", file, old_config, new_config)


def _compare_coverage(old: Coverage, new: Coverage, report) -> None:
    file = new.source or old.source
    if old.threshold is not None and (new.threshold is None or new.threshold < old.threshold):
        report("AG009", "coverage threshold lowered" if new.threshold is not None else "coverage threshold removed", file,
               old.threshold, new.threshold)
    if new.omit - old.omit:
        report("AG010", "coverage omission added", file, sorted(old.omit), sorted(new.omit))
    if new.exclude - old.exclude:
        report("AG010", "coverage line exclusion added", file, sorted(old.exclude), sorted(new.exclude))
    for before, after in ((old.include, new.include), (old.measured, new.measured)):
        if after is not None and (before is None and old.source or before is not None and before - after):
            report("AG010", "coverage scope narrowed", file, sorted(before or ()), sorted(after))


def compare_ignores(old_index: Index, new_index: Index, base, candidate) -> list[Finding]:
    """``collect_ignore`` lists in conftest files."""
    findings = []
    for name in ("collect_ignore", "collect_ignore_glob"):
        after = candidate.assigned.get(name)
        if after is None:
            continue
        before = base.assigned.get(name) if base is not None else None
        new = elements(after, candidate.scope)
        old = elements(before, base.scope) if before is not None else []
        if new is not None and old is not None:
            added = {dump(n, s) for n, s in new} - {dump(n, s) for n, s in old}
            if not added:
                continue
        elif before is not None and dump(before, base.scope) == dump(after, candidate.scope):
            continue
        findings.append(Finding("AG010", file=candidate.path, test=candidate.path, kind="ignored path added", candidate_file=candidate.path,
                                baseline=span(before) if before is not None else None, candidate=span(after),
                                material=digest(dump(after, candidate.scope))))
    return findings
