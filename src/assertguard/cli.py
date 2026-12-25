"""Command contract (SRS section 3)."""

from __future__ import annotations

import argparse
import gc
import os
import signal
import sys
from typing import NoReturn

from . import __version__
from .model import Finding, Result, Stop
from .report import EXIT, render

INTERRUPT_EXIT = 130

_EPILOG = """\
exit codes: 0 PASS, 1 FAIL, 2 INVALID, 3 INCOMPLETE, 4 ERROR, 5 REVIEW, 130 interrupted
Only exit 0 for the exact operation and scope requested counts as success.
If a summary reports SUMMARY_LIMIT, run the same command without --summary-only.
Profiles are read from <user-config>/assertguard/profiles/<name>.json.
"""


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("allow_abbrev", False)
        if sys.version_info >= (3, 14):
            kwargs.setdefault("color", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        raise _Usage


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None) -> None:
        if getattr(namespace, "_seen_" + self.dest, False):
            raise _Usage
        setattr(namespace, "_seen_" + self.dest, True)
        setattr(namespace, self.dest, values)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="assertguard", epilog=_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter,
                     description="Review test-suite changes offline for removed evidence.")
    parser.add_argument("--version", action="version", version=f"assertguard {__version__}")
    commands = parser.add_subparsers(dest="operation", required=True, metavar="{scan,replay}")
    for name, text in (("scan", "compare tests statically; never runs repository code"),
                       ("replay", "scan, then run the suites in the isolated runner")):
        command = commands.add_parser(name, help=text, description=text, epilog=_EPILOG,
                                      formatter_class=argparse.RawDescriptionHelpFormatter)
        command.add_argument("--profile", required=True, action=_Once, metavar="NAME", help="trusted profile name")
        command.add_argument("--format", choices=("text", "json"), default="text", action=_Once)
        command.add_argument("--summary-only", action="store_true", help="restricted summary; requires --format json")
    return parser


def _requested(argv: list[str]) -> tuple[str, str, bool]:
    """Best-effort output intent for arguments that failed to parse."""
    operation = next((a for a in argv if a in ("scan", "replay")), "unknown")
    as_json = "--format=json" in argv or any(a == "--format" and b == "json" for a, b in zip(argv, argv[1:]))
    return operation, "json" if as_json else "text", "--summary-only" in argv and as_json


def evaluate(operation: str, profile_name: str) -> Result:
    from .operations import run

    return run(operation, profile_name)


def _guarded(operation: str, profile_name: str) -> tuple[Result, int | None]:
    def stopped(code: str, detail: str = "", file: str = "") -> Result:
        return Result(operation, profile_name, [Finding(code, kind=detail, file=file)])

    try:
        return evaluate(operation, profile_name), None
    except Stop as stop:
        return stopped(stop.code, stop.detail, stop.file), None
    except KeyboardInterrupt:
        return stopped("INTERRUPTED"), INTERRUPT_EXIT
    except (Exception, RecursionError):
        # The exception text may quote repository content, so it is not shown.
        return stopped("INTERNAL_ERROR"), None


def _write(data: bytes) -> bool:
    stream = sys.stdout
    if stream is None:
        return False
    try:
        raw = getattr(stream, "buffer", None)
        if raw is not None:
            stream.flush()
            raw.write(data)
            raw.flush()
        else:
            stream.write(data.decode("utf-8"))
            stream.flush()
        return True
    except (OSError, ValueError):
        # A closed or broken stream means the consumer has no complete result.
        try:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        except OSError:
            sys.stdout = None
        return False


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    forced: int | None = None
    try:
        args = _parser().parse_args(argv)
        if args.summary_only and args.format != "json":
            raise _Usage
    except _Usage:
        operation, form, brief = _requested(argv)
        result = Result(operation, "", [Finding("COMMAND_INVALID")])
    else:
        form, brief = args.format, args.summary_only
        result, forced = _guarded(args.operation, args.profile)
    data, code = render(result, form, brief)
    if not _write(data):
        return EXIT["ERROR"]
    return code if forced is None else forced


def _terminate(signum, frame) -> NoReturn:
    raise KeyboardInterrupt


def entry() -> NoReturn:
    # Inputs are bounded and the process is short. Collecting cycles would only
    # rescan the live syntax trees, which more than doubles the time of a large scan.
    gc.disable()
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _terminate)
    try:
        code = main()
    except KeyboardInterrupt:
        code = INTERRUPT_EXIT
    sys.exit(code)
