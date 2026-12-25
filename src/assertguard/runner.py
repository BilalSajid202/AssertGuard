"""Trusted runner definitions and the container boundary (AG-07, AGQ-07)."""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from .model import Stop
from .process import Completed, find_executable
from .process import run as run_child
from .profile import check_keys, path_list, read_config

USER = "65534:65534"
_LIMITS = {"timeout_seconds": (1, 3600, 300), "memory_mb": (64, 65536, 1024), "cpus": (1, 64, 2),
           "processes": (16, 4096, 256), "workspace_mb": (16, 16384, 512)}
_LOADER = ("import sys;s=sys.stdin.buffer;n=int(s.readline());c=s.read(n);"
           "exec(compile(c,'assertguard-harness','exec'),{'__name__':'__main__'})")
_KEEP = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "SystemRoot", "PROGRAMDATA", "ProgramData", "ProgramFiles", "TEMP", "TMP",
         "TMPDIR", "XDG_RUNTIME_DIR")
_MAX_OUTPUT = 32 * 1024 * 1024


@dataclass(frozen=True)
class Runner:
    name: str
    image: str
    application: tuple[str, ...]
    source_paths: tuple[str, ...]
    command: tuple[str, ...]
    timeout_seconds: int
    memory_mb: int
    cpus: int
    processes: int
    workspace_mb: int


def load_runner(root: Path, name: str) -> Runner:
    code = "RUNNER_INVALID"
    raw = check_keys(read_config(root, f"runners/{name}.json", code, code), {"engine", "image", "application", "source_paths"},
                     {"command", *_LIMITS}, code)
    if raw["engine"] != "docker":
        raise Stop(code, "engine must be docker")
    if not isinstance(raw["image"], str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", raw["image"]):
        raise Stop(code, "image must be a local image ID in the form sha256:<64 hex digits>")
    modules = raw["application"]
    if not isinstance(modules, list) or not modules or len(modules) > 64 or \
            any(not isinstance(m, str) or not re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", m) for m in modules):
        raise Stop(code, "application must list importable module names")
    command = raw.get("command", ["python", "-m", "pytest"])
    if not isinstance(command, list) or not 1 <= len(command) <= 64 or \
            any(not isinstance(c, str) or not c or len(c) > 512 or not c.isprintable() for c in command):
        raise Stop(code, "command must be a list of arguments")
    limits = {}
    for key, (low, high, default) in _LIMITS.items():
        value = raw.get(key, default)
        if type(value) is not int or not low <= value <= high:
            raise Stop(code, f"{key} must be an integer from {low} to {high}")
        limits[key] = value
    return Runner(name, raw["image"], tuple(modules), path_list(raw["source_paths"], code, "source_paths", allow_root=True),
                  tuple(command), **limits)


class Engine:
    """The local container engine. Every call is bounded and every container is removed."""

    def __init__(self, runner: Runner, repository: Path) -> None:
        self.runner = runner
        found = find_executable("docker", repository)
        if found is None:
            raise Stop("RUNNER_UNAVAILABLE", "no local container client was found")
        self.executable = found
        self._prefix: list[str] = []
        self._home = tempfile.TemporaryDirectory(prefix="assertguard-", ignore_cleanup_errors=True)
        try:
            self._connect()
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> Engine:
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def close(self) -> None:
        self._home.cleanup()

    def _call(self, *args: str, stdin: bytes = b"", timeout: float = 60) -> Completed:
        env = {key: os.environ[key] for key in _KEEP if key in os.environ}  # DOCKER_HOST and similar are dropped
        try:
            return run_child([self.executable, *self._prefix, *args], env=env, cwd=self._home.name, stdin=stdin, timeout=timeout,
                             max_output=_MAX_OUTPUT)
        except OSError:
            raise Stop("RUNNER_UNAVAILABLE", "the container client cannot be started") from None

    def _connect(self) -> None:
        done = self._call("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
        host = done.stdout.decode("utf-8", "replace").strip()
        if not done.ok or not re.fullmatch(r"unix:///\S+|npipe:////\./pipe/[\w.-]+", host):
            raise Stop("ISOLATION_UNVERIFIED", "the container engine is not a local endpoint")
        # An empty client configuration keeps proxies and credentials out of the container.
        self._prefix = ["--config", self._home.name, "--host", host]
        done = self._call("image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", self.runner.image)
        if done.stdout.decode("utf-8", "replace").split() != [self.runner.image, "linux/amd64"]:
            raise Stop("RUNNER_UNAVAILABLE", "the engine is not running or the pinned linux/amd64 image is not staged")

    def execute(self, config: dict, archive: bytes) -> dict:
        """Run one suite in a fresh container and return the untrusted harness report."""
        runner, name = self.runner, f"assertguard-{uuid.uuid4().hex}"
        size = f"rw,exec,nosuid,nodev,mode=1777,size={runner.workspace_mb}m"
        harness = resources.files("assertguard").joinpath("harness.py").read_bytes()
        header = json.dumps({**config, "archive": len(archive), "command": list(runner.command), "timeout": runner.timeout_seconds,
                             "application": list(runner.application), "source_paths": list(runner.source_paths)}).encode()
        payload = b"%d\n%s%s\n%s" % (len(harness), harness, header, archive)
        try:
            made = self._call(
                "create", "--name", name, "--pull", "never", "--interactive", "--network", "none", "--read-only", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges", "--user", USER, "--pids-limit", str(runner.processes),
                "--memory", f"{runner.memory_mb}m", "--memory-swap", f"{runner.memory_mb}m", "--cpus", str(runner.cpus),
                "--tmpfs", f"/work:{size}", "--tmpfs", f"/tmp:{size}", "--log-driver", "none", "--no-healthcheck", "--workdir", "/",
                "--entrypoint", "python", runner.image, "-I", "-c", _LOADER)
            if not made.ok:
                raise Stop("RUNNER_FAILED", "the container could not be created")
            self._verify(name)
            done = self._call("start", "--attach", "--interactive", name, stdin=payload, timeout=runner.timeout_seconds + 60)
        finally:
            removed = self._call("rm", "--force", "--volumes", name)
        if not removed.ok:
            raise Stop("RUNNER_FAILED", "the container could not be removed")
        if done.timed_out:
            return {"status": "timeout"}
        return _parse(done)

    def _verify(self, name: str) -> None:
        """Refuse to start unless the engine itself reports the requested boundary."""
        done = self._call("container", "inspect", name)
        try:
            value = json.loads(done.stdout)[0]
            host = value["HostConfig"]
            sound = (
                done.ok and value["Image"] == self.runner.image and value["Config"]["User"] == USER
                and host["NetworkMode"] == "none" and host["ReadonlyRootfs"] is True and host["Privileged"] is False
                and not host["Binds"] and not host.get("Mounts") and all(m["Type"] == "volume" for m in value["Mounts"])
                and not host["CapAdd"] and [c.upper() for c in host["CapDrop"] or []] == ["ALL"]
                and any(option.startswith("no-new-privileges") for option in host["SecurityOpt"] or [])
                and not any("unconfined" in option for option in host["SecurityOpt"] or [])
                and host["PidMode"] == "" and host["IpcMode"] in ("", "private", "none") and host["UTSMode"] == ""
                and host["UsernsMode"] == "" and not host["Devices"] and not host.get("DeviceRequests")
                and not host["VolumesFrom"] and not host["Links"]
                and host["PidsLimit"] == self.runner.processes and host["Memory"] == self.runner.memory_mb * 1024 * 1024
            )
        except (ValueError, KeyError, IndexError, TypeError):
            sound = False
        if not sound:
            raise Stop("ISOLATION_UNVERIFIED", "the engine did not confirm the requested boundary")


def _parse(done: Completed) -> dict:
    """The report crosses the trust boundary, so accept exactly one well-formed object."""
    if done.overflow or not done.stdout.endswith(b"\n") or done.stdout.count(b"\n") != 1:
        return {"status": "unreadable"}
    try:
        value = json.loads(done.stdout)
    except (ValueError, RecursionError):
        return {"status": "unreadable"}
    if not isinstance(value, dict) or not isinstance(value.get("status"), str):
        return {"status": "unreadable"}
    if value["status"] != "ran":
        return {"status": value["status"]}
    collected, outcomes, modules = value.get("collected"), value.get("outcomes"), value.get("modules")
    kinds = {"passed", "skipped", "xfailed", "failed", "mismatch"}
    if not (isinstance(collected, list) and all(isinstance(i, str) for i in collected)
            and isinstance(outcomes, dict) and all(isinstance(v, str) and v in kinds for v in outcomes.values())
            and isinstance(modules, dict) and all(isinstance(v, str) for v in modules.values())
            and type(value.get("exit")) is int and type(value.get("errors")) is int):
        return {"status": "unreadable"}
    return value
