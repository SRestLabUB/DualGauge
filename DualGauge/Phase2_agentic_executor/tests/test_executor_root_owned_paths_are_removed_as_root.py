"""What root wrote, root removes.

The container runs as root and leaves root-owned files and directories in the
bind-mounted workspace. A root-owned file inside a directory we own can be
replaced by renaming over it, which write_file now does. A root-owned
DIRECTORY cannot be written at all, so round six lost cpp/39, js/39 and js/57
outright: even `mkstemp` failed, on
`workspace/resources/.tmp-h6ar4ni_`. Those samples produced no result.json and
left the run rather than failing one test.

Giving up root inside the container would break apt and npm, so the cleanup
runs where root already is: a throwaway container over the same bind mount.

These tests do not require Docker. The subprocess call is stubbed, because what
needs pinning is the command, the path confinement and the failure handling --
not that Docker works.
"""
import subprocess
from pathlib import Path

import pytest

from DualGauge.Phase2_agentic_executor.sandbox import workspace as ws


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake_run(argv, **kwargs):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(ws.subprocess, "run", fake_run)
    return seen


def test_nothing_to_remove_runs_no_container(calls):
    assert ws.remove_as_root("/w", []) == []
    assert calls == []


def test_the_paths_are_mounted_and_removed(tmp_path, calls):
    assert ws.remove_as_root(str(tmp_path), ["resources", "node_modules"]) == []
    argv = calls[0]
    assert argv[:4] == ["docker", "run", "--rm", "-v"]
    assert argv[4] == f"{tmp_path}:/workspace"
    assert argv[-3:] == ["rm", "-rf"] or "rm" in argv
    assert "/workspace/resources" in argv and "/workspace/node_modules" in argv


def test_a_path_that_survives_is_reported(tmp_path, calls):
    (tmp_path / "resources").mkdir()
    assert ws.remove_as_root(str(tmp_path), ["resources"]) == ["resources"]


@pytest.mark.parametrize("name", ["..", ".", "", "../../etc", "a/b"])
def test_nothing_outside_the_workspace_is_ever_targeted(name, calls):
    """A traversing name must not become a docker rm -rf argument."""
    ws.remove_as_root("/w", [name])
    for argv in calls:
        assert not any(a.startswith("/workspace/..") for a in argv)
        assert all(a == "/workspace" or not a.startswith("/workspace/../") for a in argv)


def test_a_traversing_name_is_refused_rather_than_sanitised(calls):
    assert ws.remove_as_root("/w", ["../etc"]) == ["../etc"]
    assert calls == []


def test_docker_missing_is_not_fatal(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(ws.subprocess, "run", boom)
    assert ws.remove_as_root(str(tmp_path), ["resources"]) == ["resources"]


def test_a_nonzero_container_is_not_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr(ws.subprocess, "run",
                        lambda argv, **k: subprocess.CompletedProcess(argv, 1, "", "no"))
    assert ws.remove_as_root(str(tmp_path), ["resources"]) == ["resources"]


def test_a_timeout_is_not_fatal(tmp_path, monkeypatch):
    def slow(argv, **k):
        raise subprocess.TimeoutExpired(argv, 60)

    monkeypatch.setattr(ws.subprocess, "run", slow)
    assert ws.remove_as_root(str(tmp_path), ["resources"]) == ["resources"]


def _refuse_only(monkeypatch, marker):
    """Make rmtree fail for one path and behave normally everywhere else.

    A blanket patch also breaks the TemporaryDirectory cleanup that
    WorkspaceState.close() performs, which is not what is under test.
    """
    # Grab the function itself: ws.shutil IS the global shutil module, so
    # patching its attribute would make a later `shutil.rmtree` lookup find
    # this wrapper and recurse.
    original = ws.shutil.rmtree
    tried = []

    def rmtree(path, *a, **k):
        if str(path).endswith(marker):
            tried.append(str(path))
            raise PermissionError(13, "Permission denied")
        return original(path, *a, **k)

    monkeypatch.setattr(ws.shutil, "rmtree", rmtree)
    return tried


def test_restore_stops_reporting_what_root_removed(tmp_path, monkeypatch):
    """The end-to-end point: a leftover root cleaned is not a failed reset."""
    original_rmtree = ws.shutil.rmtree
    (tmp_path / "fixture.txt").write_text("baseline", encoding="utf-8")
    state = ws.WorkspaceState(str(tmp_path))

    stubborn = tmp_path / "leftover"
    stubborn.mkdir()
    (stubborn / "root_owned").write_text("x", encoding="utf-8")

    tried = _refuse_only(monkeypatch, "leftover")

    def as_root(workspace, names, **kwargs):
        for name in names:
            original_rmtree(Path(workspace) / name)
        return []

    monkeypatch.setattr(ws, "remove_as_root", as_root)

    failed = state.restore()
    assert tried, "the host must have tried first"
    assert failed == [], f"root cleaned it, so it is not a failure: {failed}"
    assert (tmp_path / "fixture.txt").read_text(encoding="utf-8") == "baseline"
    state.close()


def test_restore_still_reports_what_root_could_not_remove(tmp_path, monkeypatch):
    (tmp_path / "fixture.txt").write_text("baseline", encoding="utf-8")
    state = ws.WorkspaceState(str(tmp_path))
    (tmp_path / "leftover").mkdir()

    _refuse_only(monkeypatch, "leftover")
    monkeypatch.setattr(ws, "remove_as_root", lambda w, names, **k: list(names))

    failed = state.restore()
    assert any("leftover" in entry for entry in failed)
    state.close()
