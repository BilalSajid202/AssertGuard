import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


class Repo:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "core.autocrlf", "false")

    def git(self, *args: str) -> str:
        done = subprocess.run(["git", *args], cwd=self.path, env={**os.environ, **GIT_ENV},
                              capture_output=True, text=True, encoding="utf-8")
        assert done.returncode == 0, done.stderr
        return done.stdout

    def write(self, name: str, text: str | bytes) -> Path:
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return path

    def commit(self, message: str = "c") -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD").strip()


class Tool:
    """Runs the real command line in a child process against a trusted config directory."""

    def __init__(self, repo: Repo, home: Path) -> None:
        self.repo = repo
        self.home = home
        self.config = home / ("Library/Application Support" if sys.platform == "darwin" else "") / "assertguard"
        self.profile()

    def put(self, name: str, value) -> Path:
        path = self.config / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
        return path

    def profile(self, name: str = "review", **changes) -> Path:
        value = {"base": "main", "head": "WORKTREE", "roots": ["tests"],
                 "block": ["AG001", "AG003", "AG004"], "runner": "payments"}
        value.update(changes)
        return self.put(f"profiles/{name}.json", {k: v for k, v in value.items() if v is not None})

    def env(self) -> dict:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        return {**env, "APPDATA": str(self.home), "XDG_CONFIG_HOME": str(self.home), "HOME": str(self.home),
                "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}

    def run(self, *args: str, cwd: Path | None = None, **env) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-P", "-m", "assertguard", *args], cwd=cwd or self.repo.path,
                              env={**self.env(), **env}, capture_output=True, timeout=600)

    def scan(self, *extra: str, code: int | None = None, operation: str = "scan", **env) -> dict:
        done = self.run(operation, "--profile", "review", "--format", "json", *extra, **env)
        assert done.stderr == b"", done.stderr
        value = json.loads(done.stdout)
        if code is not None:
            assert done.returncode == code, json.dumps(value, indent=1)
        return value


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "repo")


@pytest.fixture
def tool(repo, tmp_path):
    return Tool(repo, tmp_path / "home")
