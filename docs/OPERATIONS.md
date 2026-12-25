# Operations

## Prerequisites

Stage these on the machine beforehand. AssertGuard never downloads anything.

| Need | For |
| --- | --- |
| CPython 3.11 to 3.14 | everything |
| Local Git with the full history of the base and the head | `scan`, `replay` |
| Local Docker engine and a linux/amd64 image with Python, pytest and the project's dependencies | `replay` only |

## Install from PyPI

```text
python -m venv assertguard-0.9.0
assertguard-0.9.0/bin/python -m pip install assertguard==0.9.0
```

This is the only step that uses the internet. AssertGuard itself never does.

## Install from the offline bundle

Compare `release/SHA256SUMS` with a copy obtained through a trusted channel first.

```text
python -m venv assertguard-0.9.0
assertguard-0.9.0/bin/python -m pip --isolated install --no-index --find-links ./wheelhouse --require-hashes -r ./release/requirements.lock
assertguard --version
assertguard --help
```

Upgrade by creating a new environment. Keep the old one for rollback. AssertGuard keeps no state, so
there is nothing to migrate, lock or repair.

Run the installed `assertguard` command. `python -m assertguard` puts the current directory, which is
the repository under review, on Python's import path before the product starts. If you must use it, use
`python -P -m assertguard`.

### Administrator directory

Profiles normally come from the user's configuration directory. To fix another location for an
installation, write `etc/assertguard/site.json` inside the virtual environment:

```json
{"config_root": "/srv/assertguard"}
```

The path must be absolute, local and outside the repository. There is no command option or
environment variable for it, because a caller could then replace the policy.

## Configuration

```text
assertguard/
  profiles/review.json     policy
  waivers/review.json      optional, one file per profile
  runners/payments.json    needed only for replay
```

Files are UTF-8 JSON up to 64 KiB. Unknown keys, duplicate keys, links and remote paths are rejected.

### Profile

| Key | Required | Meaning |
| --- | --- | --- |
| `base` | yes | Local branch, tag or commit. The comparison starts at its merge base with the head. |
| `head` | yes | Local commit, or `WORKTREE` for the current files including unstaged and untracked ones |
| `roots` | yes | Repository-relative test directories |
| `block` | no | Rule IDs that block. Defaults to AG001, AG003 and AG004. |
| `runner` | for replay | Name of a file in `runners/` |
| `fixtures` | no | Repository-relative files or directories outside the roots that hold shared fixtures |

pytest and coverage settings and `conftest.py` files in the roots and all their parents are always in scope.

### Waiver

Copy `code`, `test` and `fingerprint` from the full result of a finding. Add a reason and the last
valid day (UTC). Wildcards are invalid. The fingerprint covers the baseline check and the whole
candidate test, so any later edit to that test needs a new review. Waived findings stay in the counts.

### Runner

| Key | Required | Meaning |
| --- | --- | --- |
| `engine` | yes | `docker` |
| `image` | yes | Local image ID, `sha256:` and 64 digits. Read it with `docker image inspect --format {{.Id}} NAME`. |
| `application` | yes | Modules that the suite must import from the snapshot, not from the image |
| `source_paths` | yes | Directories placed on the import path, for example `src` or `.` |
| `command` | no | Defaults to `["python", "-m", "pytest"]` |
| `timeout_seconds` | no | Per suite, 300 by default |
| `memory_mb`, `cpus`, `processes`, `workspace_mb` | no | 1024, 2, 256 and 512 by default |

Do not install the application itself in the image. If the suite imports an installed copy, replay
reports `REPLAY_APPLICATION_PATH` instead of a misleading pass. Compile the image's packages
(`python -m compileall`) because the container cannot store bytecode. That makes each suite start faster.

## Replay

| Run | Code | Tests, fixtures | pytest settings |
| --- | --- | --- | --- |
| Protected tests on baseline code | baseline | baseline | baseline |
| Protected tests on candidate code | candidate | baseline | baseline |
| Candidate tests on candidate code | candidate | candidate | baseline |

The baseline runs first. If it does not pass, the other runs are skipped because nothing could be attributed.

Each run uses a new container with no network, no mounts, no capabilities, no root user, a read-only
root file system and bounded memory, processes and time. Files enter through standard input. The
engine must confirm this boundary before the container starts, and the container checks it again before
it unpacks the project. If either check fails, replay reports `ISOLATION_UNVERIFIED` and runs nothing.

## Use in local automation

Request the summary and accept only exit 0 together with a well-formed matching object.
`assertguard.contract.check_summary(stdout, exit_code, "scan")` returns the verdict, or `unverified`
when the output is partial, unknown or inconsistent with the exit code. Record `scope.merge_base` from
the full result as the reviewed base. A passing replay never overrides a blocking rule.

## Skills

Copy one directory into a trusted repository. Do not overwrite an existing skill.

| Host | Copy | Invoke |
| --- | --- | --- |
| Claude Code | `skills/claude-code/.claude/skills/audit-tests` to `.claude/skills/` | `/audit-tests` |
| Codex | `skills/codex/.agents/skills/audit-tests` to `.agents/skills/` | `$audit-tests` |

Both run the same summary command. They are advisory. The command line works without them, and
AssertGuard cannot make a host's own inference offline.

## Recovery

| Result | Action |
| --- | --- |
| `STAGED_DIVERGENCE` | A file is staged with different content than the work tree. Stage or discard the rest. |
| `SNAPSHOT_CHANGED` | Something edited files during the scan. Stop it and run again. |
| `SHALLOW_HISTORY`, `OBJECT_MISSING` | Bring the full history to the machine. AssertGuard never fetches. |
| `REFERENCE_UNAVAILABLE` | The name is missing, or a tag and a branch share it and point to different commits. |
| `REPOSITORY_UNAVAILABLE` | Run inside a work tree that Git accepts. Git refuses directories owned by another user. |
| `RUNNER_UNAVAILABLE` | Start the engine and load the pinned image with `docker load`. |
| `INTERNAL_ERROR` | The result is not usable. The exception text is withheld because it may quote sources. |
| Interrupted | Run again. Every run starts from new inputs. Containers of the interrupted run are removed. |

If the machine lost power during a replay, list leftovers with `docker ps -a --filter name=assertguard-`.

## Known limitations

- Static analysis sees structure, not meaning. Common ways to stop exercising the application are reported,
  but not every one can be. Replay helps here.
- Ordinary refactoring can still be reported. In the history of eight open-source projects, 43% of the blocking
  reports were false alarms, and 15 of 480 commits were blocked only by false alarms. A single large rewrite
  can cause hundreds. Test files merged through a parametrized fixture are not recognized.
  See the [benchmark record](BENCHMARK.md) before you make the scan a required check, and use reviewed
  waivers for confirmed false alarms.
- More statements inside a `pytest.raises` block, and fewer Hypothesis examples, are not reported.
- Thresholds or selections set outside pytest and coverage files (CI scripts, `tox` commands, Makefiles,
  `PYTEST_ADDOPTS`) are not read.
- Changed non-Python files in the roots are reported as `FIXTURE_CHANGED`. Their content is not interpreted.
  Markdown and reStructuredText files are listed as skipped.
- A plugin or an unresolved base class can add or drop tests in ways that are not visible in the source.
- Replay shares a process between tests and code, as pytest does. Hostile code can falsify its own
  outcomes. The container protects the host, not the honesty of the suite.
- Replay supports linux/amd64 images through a local Docker engine.
