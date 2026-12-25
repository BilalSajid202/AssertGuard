"""AG-07, AG-08, AGQ-05, AGQ-07 with real containers. Needs a local engine and a staged image."""

import json
import os
import subprocess

import pytest

from assertguard import runner as runner_module
from assertguard.runner import Engine

pytestmark = pytest.mark.container

IMAGE = os.environ.get("ASSERTGUARD_TEST_IMAGE", "assertguard-dev:3.12")
APP = "def pay(amount):\n    return {'amount': amount, 'status': 'paid'}\n"
TESTS = "from payments import pay\n\ndef test_payment():\n    result = pay(100)\n    assert result['amount'] == 100\n" \
        "    assert result['status'] == 'paid'\n"


def image_id():
    try:
        done = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", IMAGE], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


IMAGE_ID = image_id()
if not IMAGE_ID:
    pytest.skip("no local engine or staged image", allow_module_level=True)


@pytest.fixture
def created(monkeypatch):
    """Names of the containers this test created, and a check that none is left."""
    names = []
    original = Engine._call

    def call(self, *args, **kwargs):
        if args[0] == "create":
            names.append(args[args.index("--name") + 1])
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Engine, "_call", call)
    yield names
    done = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}"], capture_output=True, text=True, check=True)
    assert names and not set(names) & set(done.stdout.split())


@pytest.fixture
def pay(repo, tool):
    repo.write("src/payments.py", APP)
    repo.write("tests/test_pay.py", TESTS)
    repo.commit()
    configure(tool)
    return repo


def configure(tool, **changes):
    tool.put("runners/payments.json", {"engine": "docker", "image": IMAGE_ID, "application": ["payments"], "source_paths": ["src"],
                                       "timeout_seconds": 60, **changes})


def outcomes(value):
    replay = value["scope"]["replay"]
    return [replay[key]["outcome"] for key in ("protected_tests_on_baseline_code", "protected_tests_on_candidate_code",
                                               "candidate_tests_on_candidate_code")]


def tree(repo):
    return {str(p.relative_to(repo.path)): p.read_bytes() for p in sorted(repo.path.rglob("*")) if p.is_file() and ".git" not in p.parts}


def test_defect_that_only_the_original_suite_catches(pay, tool):
    pay.write("src/payments.py", APP.replace("'amount': amount", "'amount': amount - 1"))
    pay.write("tests/test_pay.py", "from payments import pay\n\ndef test_payment():\n    result = pay(100)\n    assert result is not None\n")
    before = tree(pay), pay.git("status", "--porcelain")
    value = tool.scan(operation="replay", code=1)
    assert outcomes(value) == ["pass", "assertion failure", "pass"]
    assert value["codes"] == ["AG001", "AG002", "REPLAY_REGRESSION"]
    assert "lost regression check" in value["scope"]["replay"]["conclusion"]
    assert (tree(pay), pay.git("status", "--porcelain")) == before
    tool.profile(block=[])
    assert tool.scan("--summary-only", operation="replay", code=5)["codes"] == ["AG001", "AG002", "REPLAY_REGRESSION"]


def test_all_pass_and_changed_interface(pay, tool):
    pay.write("src/payments.py", APP + "\n\ndef refund(amount):\n    return -amount\n")
    pay.write("tests/test_refund.py", "from payments import refund\n\ndef test_refund():\n    assert refund(5) == -5\n")
    value = tool.scan(operation="replay", code=0)
    assert outcomes(value) == ["pass"] * 3 and value["scope"]["replay"]["candidate_tests_on_candidate_code"]["tests"] == 2
    # Renaming the function is an interface mismatch, not a failed business assertion.
    pay.write("src/payments.py", APP.replace("def pay", "def charge"))
    value = tool.scan(operation="replay", code=3)
    assert outcomes(value)[1] == "fixture or interface mismatch" and value["codes"] == ["REPLAY_MISMATCH"]


def test_candidate_suite_failure_is_a_failure(pay, tool):
    pay.write("tests/test_more.py", "from payments import pay\n\ndef test_more():\n    assert pay(1)['status'] == 'open'\n")
    value = tool.scan(operation="replay", code=1)
    assert outcomes(value) == ["pass", "pass", "assertion failure"] and value["codes"] == ["REPLAY_CANDIDATE_FAILED"]


def test_removed_fixture_is_not_a_failed_assertion(pay, tool):
    pay.write("tests/conftest.py", "import pytest\n\n@pytest.fixture\ndef amount():\n    return 7\n")
    pay.write("tests/test_fix.py", "from payments import pay\n\ndef test_fix(amount):\n    assert pay(amount)['amount'] == 7\n")
    pay.commit()
    pay.write("tests/conftest.py", "")
    value = tool.scan(operation="replay", code=3)
    assert "REPLAY_MISMATCH" in value["codes"] and "REPLAY_CANDIDATE_FAILED" not in value["codes"]


def test_unhealthy_baseline(pay, tool):
    pay.write("tests/test_pay.py", TESTS.replace("== 100", "== 1"))
    pay.commit()
    value = tool.scan(operation="replay", code=3)
    assert value["codes"] == ["REPLAY_BASELINE_UNHEALTHY"] and outcomes(value) == ["assertion failure", "not run", "not run"]


def test_missing_plugin_is_an_environment_problem(pay, tool):
    pay.write("pytest.ini", "[pytest]\naddopts = --option-of-a-missing-plugin\n")
    pay.commit()
    assert "REPLAY_ENVIRONMENT" in tool.scan(operation="replay", code=3)["codes"]


def test_timeout_is_inconclusive_and_cleans_up(pay, tool, created):
    configure(tool, timeout_seconds=15)
    pay.write("src/payments.py", "import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
                                 "time.sleep(600)\n")
    value = tool.scan(operation="replay", code=3)
    assert value["codes"] == ["REPLAY_TIMEOUT"] and outcomes(value)[1:] == ["timeout", "timeout"]


def test_application_must_come_from_the_snapshot(pay, tool):
    configure(tool, application=["json"])
    assert tool.scan(operation="replay", code=3)["codes"] == ["REPLAY_APPLICATION_PATH"]
    configure(tool, application=["payments", "never_imported"])
    assert tool.scan(operation="replay", code=3)["codes"] == ["REPLAY_APPLICATION_PATH"]


def test_early_exit_is_not_success(pay, tool):
    pay.write("src/payments.py", APP + "import os\nos._exit(0)\n")
    assert tool.scan(operation="replay", code=3)["codes"] == ["REPLAY_ENVIRONMENT"]


def test_candidate_settings_do_not_steer_the_replay(pay, tool):
    pay.write("pytest.ini", "[pytest]\naddopts = -k nothing\n")
    pay.write("src/payments.py", APP.replace("paid", "open"))
    value = tool.scan(operation="replay", code=1)
    assert outcomes(value) == ["pass", "assertion failure", "assertion failure"] and "AG010" in value["codes"]


PROBE = '''
import os, socket
from payments import pay

def test_boundary():
    assert os.getuid() == 65534
    assert "SEEDED_SECRET" not in os.environ and not any("proxy" in k.lower() for k in os.environ)
    for address in (("1.1.1.1", 53), ("host.docker.internal", 80), ("172.17.0.1", 80)):
        try:
            socket.create_connection(address, timeout=1)
        except OSError:
            continue
        raise AssertionError("network reachable")
    for path in ("/x", "/usr/x"):
        try:
            open(path, "w")
        except OSError:
            continue
        raise AssertionError("root file system writable")
    assert not os.path.exists("/var/run/docker.sock")
    print("SEEDED-OUTPUT\\x1b[31m")
    assert pay(1)
'''


def test_boundary_as_seen_by_test_code_and_no_leaks(pay, tool):
    pay.write("tests/test_probe.py", PROBE)
    pay.commit()
    done = tool.run("replay", "--profile", "review", "--format", "json", SEEDED_SECRET="hunter2", HTTP_PROXY="http://user:hunter2@proxy.invalid")
    assert done.returncode == 0, done.stdout
    assert b"SEEDED" not in done.stdout + done.stderr and b"hunter2" not in done.stdout + done.stderr


def test_parameter_values_are_not_reported(pay, tool):
    pay.write("tests/test_param.py", "import pytest\nfrom payments import pay\n\n@pytest.mark.parametrize('s', ['SEEDED-LITERAL'])\n"
                                     "def test_param(s):\n    assert pay(1)['status'] == 'paid'\n")
    pay.commit()
    pay.write("src/payments.py", APP.replace("paid", "open"))
    value = tool.scan(operation="replay", code=1)
    assert "SEEDED" not in json.dumps(value)
    assert {f["reference"]["test"] for f in value["findings"]} == {"tests/test_param.py::test_param", "tests/test_pay.py::test_payment"}


def test_forged_report_is_rejected(pay, tool):
    forged = json.dumps({"status": "ran", "exit": 0, "errors": 0, "collected": ["x"], "outcomes": {"x": "passed"},
                         "modules": {"payments": "inside"}})
    pay.write("src/payments.py", APP + f"\ntry:\n    open('/proc/1/fd/1', 'w').write({forged + chr(10)!r})\n"
                                       "except OSError:\n    raise AssertionError\n")
    value = tool.scan(operation="replay")
    assert value["verdict"] in ("ERROR", "INCOMPLETE")


def without(option, count=2):
    original = Engine._call

    def call(self, *args, **kwargs):
        if args[0] == "create":
            args = list(args)
            index = args.index(option)
            del args[index:index + count]
        return original(self, *args, **kwargs)
    return call


@pytest.mark.parametrize("option, count", [("--network", 2), ("--read-only", 1), ("--cap-drop", 2), ("--user", 2), ("--security-opt", 2)])
def test_missing_boundary_is_refused_by_the_host(pay, tool, monkeypatch, option, count):
    started = []
    call = without(option, count)

    def spy(self, *args, **kwargs):
        started.append(args[0])
        return call(self, *args, **kwargs)
    monkeypatch.setattr(Engine, "_call", spy)
    value = tool.scan(operation="replay", code=3)
    assert value["codes"] == ["ISOLATION_UNVERIFIED"] and "start" not in started and "rm" in started


@pytest.mark.parametrize("option, count", [("--network", 2), ("--read-only", 1), ("--cap-drop", 2), ("--user", 2)])
def test_missing_boundary_is_refused_inside_as_well(pay, tool, monkeypatch, option, count):
    monkeypatch.setattr(Engine, "_call", without(option, count))
    monkeypatch.setattr(Engine, "_verify", lambda self, name: None)
    assert tool.scan(operation="replay", code=3)["codes"] == ["ISOLATION_UNVERIFIED"]


def test_unstaged_image_and_missing_client(pay, tool, monkeypatch):
    configure(tool, image="sha256:" + "0" * 64)
    assert tool.scan(operation="replay", code=3)["codes"] == ["RUNNER_UNAVAILABLE"]
    monkeypatch.setattr(runner_module, "find_executable", lambda name, exclude=None: None)
    assert tool.scan(operation="replay", code=3)["codes"] == ["RUNNER_UNAVAILABLE"]


def test_remote_engine_is_refused(pay, tool, tmp_path):
    configuration = tmp_path / "home" / ".docker"
    context = configuration / "contexts" / "meta" / "0"
    context.mkdir(parents=True)
    import hashlib
    target = configuration / "contexts" / "meta" / hashlib.sha256(b"far").hexdigest()
    context.rename(target)
    (target / "meta.json").write_text(json.dumps({"Name": "far", "Metadata": {}, "Endpoints": {"docker": {"Host": "tcp://192.0.2.1:2375"}}}))
    (configuration / "config.json").write_text(json.dumps({"currentContext": "far"}))
    value = tool.scan(operation="replay", code=3, USERPROFILE=str(tmp_path / "home"))
    assert value["codes"] == ["ISOLATION_UNVERIFIED"]


def test_interruption_removes_the_container(pay, tool, monkeypatch, created):
    original = runner_module.run_child

    def interrupted(argv, **kwargs):
        if "start" in argv:
            raise KeyboardInterrupt
        return original(argv, **kwargs)
    monkeypatch.setattr(runner_module, "run_child", interrupted)
    from assertguard import cli
    monkeypatch.chdir(pay.path)
    for key, value in tool.env().items():
        monkeypatch.setenv(key, value)
    assert cli.main(["replay", "--profile", "review", "--format", "json", "--summary-only"]) == 130


