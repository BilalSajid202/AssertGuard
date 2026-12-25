"""Runs inside the container. Standard library only; it never runs on the host.

The host streams this source first and then a tar archive. The order matters:
the boundary is checked before any project file is even unpacked.
"""

import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import tarfile

WORK = "/work"
PRIVATE = "/tmp/assertguard"

PLUGIN = r'''
import json
import os
import sys

import pytest

_WORK = os.path.realpath("/work") + os.sep
_state = {"collected": [], "outcomes": {}, "errors": 0}
_RANK = {"passed": 0, "skipped": 1, "xfailed": 1, "failed": 2, "mismatch": 3}


def _kind(when, info):
    if when != "call" or info is None:
        return "mismatch" if info is not None else "failed"
    if isinstance(info.value, (AssertionError, pytest.fail.Exception)):
        return "failed"
    if isinstance(info.value, (ImportError, pytest.FixtureLookupError)):
        return "mismatch"
    if isinstance(info.value, (AttributeError, TypeError, NameError)):
        # Raised by the test itself: the interface it uses is gone. Raised deeper: the application failed.
        trace = info.value.__traceback__
        while trace is not None and trace.tb_next is not None:
            trace = trace.tb_next
        name = trace.tb_frame.f_code.co_name if trace is not None else ""
        path = os.path.realpath(trace.tb_frame.f_code.co_filename) if trace is not None else ""
        roots = tuple(_WORK + r + os.sep for r in json.loads(os.environ["ASSERTGUARD_ROOTS"]))
        return "mismatch" if path.startswith(roots) or name.startswith("test") else "failed"
    return "failed"


@pytest.hookimpl(hookwrapper=True, trylast=True)
def pytest_runtest_makereport(item, call):
    report = (yield).get_result()
    if report.passed:
        kind = "passed"
    elif report.skipped:
        kind = "xfailed" if hasattr(report, "wasxfail") else "skipped"
    else:
        kind = _kind(report.when, call.excinfo)
    before = _state["outcomes"].get(item.nodeid, "passed")
    _state["outcomes"][item.nodeid] = max(before, kind, key=_RANK.__getitem__)


def pytest_collectreport(report):
    if report.failed:
        _state["errors"] += 1


def pytest_collection_finish(session):
    _state["collected"] = [item.nodeid for item in session.items]


def _place(name):
    module = sys.modules.get(name)
    if module is None:
        return "absent"
    paths = [module.__file__] if getattr(module, "__file__", None) else list(getattr(module, "__path__", []))
    return "inside" if paths and all(os.path.realpath(p).startswith(_WORK) for p in paths) else "outside"


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    _state["modules"] = {n: _place(n) for n in json.loads(os.environ["ASSERTGUARD_APPLICATION"])}
    _state["exit"] = int(exitstatus)
    _state["pytest"] = pytest.__version__
    with open(os.environ["ASSERTGUARD_RESULT"], "w", encoding="utf-8") as stream:
        json.dump(_state, stream)
'''


def boundary_problem():
    """Return a reason when the network or file system boundary is not in place."""
    if not sys.platform.startswith("linux"):
        return "not a Linux container"
    if os.getuid() == 0:
        return "running as root"
    try:
        for name in os.listdir("/sys/class/net"):
            if name != "lo":
                with open("/sys/class/net/" + name + "/flags", encoding="ascii") as stream:
                    if int(stream.read(), 16) & 1:
                        return "a network interface is up"
        with open("/proc/net/route", encoding="ascii") as stream:
            if len(stream.read().splitlines()) > 1:
                return "a network route exists"
        with open("/proc/self/status", encoding="ascii") as stream:
            fields = dict(line.split(":", 1) for line in stream.read().splitlines() if ":" in line)
        if int(fields["CapEff"], 16) or int(fields["CapBnd"], 16) or fields["NoNewPrivs"].strip() != "1":
            return "privileges are not dropped"
    except (OSError, ValueError, KeyError):
        return "the boundary cannot be inspected"
    if not os.statvfs("/").f_flag & os.ST_RDONLY:
        return "the root file system is writable"
    return None


def unpack(data):
    root = os.path.realpath(WORK)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for member in archive:
            path = os.path.normpath(os.path.join(root, member.name))
            if not member.isreg() or not path.startswith(root + os.sep):
                raise ValueError("unexpected archive member")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as stream:
                stream.write(archive.extractfile(member).read())
            os.chmod(path, 0o755 if member.mode & 0o100 else 0o644)


def run(config):
    os.makedirs(PRIVATE)
    with open(PRIVATE + "/_assertguard_replay.py", "w", encoding="utf-8") as stream:
        stream.write(PLUGIN)
    result = PRIVATE + "/result.json"
    paths = [PRIVATE] + [os.path.normpath(os.path.join(WORK, p)) for p in config["source_paths"]]
    environment = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp", "TMPDIR": "/tmp", "LANG": "C.UTF-8",
        "PYTHONPATH": os.pathsep.join(paths), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0",
        "ASSERTGUARD_RESULT": result, "ASSERTGUARD_APPLICATION": json.dumps(config["application"]),
        "ASSERTGUARD_ROOTS": json.dumps(config["roots"]),
    }
    extra = ["-p", "_assertguard_replay", "-p", "no:cacheprovider", "--rootdir=" + WORK]
    if importlib.util.find_spec("xdist"):
        extra.append("-n0")  # one process keeps outcomes and import paths observable
    if importlib.util.find_spec("pytest_cov"):
        extra.append("--no-cov")  # a coverage threshold is not a test outcome
    argv = [*config["command"], *extra, *config["roots"]]
    try:
        child = subprocess.Popen(argv, cwd=WORK, env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return {"status": "environment"}
    try:
        code = child.wait(timeout=config["timeout"])
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()
        return {"status": "timeout"}
    if code == -signal.SIGKILL:
        return {"status": "timeout"}
    try:
        with open(result, encoding="utf-8") as stream:
            return {"status": "ran", **json.load(stream), "exit": code, "python": sys.version.split()[0]}
    except (OSError, ValueError):
        # The session ended before pytest finished, for example through os._exit.
        return {"status": "environment"}


def main(stream):
    problem = boundary_problem()
    if problem:
        value = {"status": "isolation"}
    else:
        config = json.loads(stream.readline())
        data = stream.read()
        if len(data) != config["archive"]:
            value = {"status": "truncated"}
        else:
            unpack(data)
            value = run(config)
    sys.stdout.write(json.dumps(value) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main(sys.stdin.buffer)
