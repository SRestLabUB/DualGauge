"""A workspace that cannot be reset must say so, not pretend it was.

The snapshot exists so each test starts from the benchmark's own fixtures. The
container runs as root, so a file it wrote is root-owned in the bind-mounted
workspace and the host cannot unlink it. restore() used to abort on the first
such file, leaving the workspace half reset with no record of which half, and
the next test silently began from the previous test's leftovers.
"""
import os
import stat

import pytest

from DualGauge.Phase2_agentic_executor.sandbox.workspace import WorkspaceState


def _ws(tmp_path):
    w = tmp_path / "workspace"
    w.mkdir()
    return w


def test_a_clean_reset_reports_nothing(tmp_path):
    w = _ws(tmp_path)
    (w / "data.txt").write_text("baseline")
    state = WorkspaceState(str(w))
    (w / "data.txt").write_text("mutated")
    (w / "extra.txt").write_text("new")
    assert state.restore() == []
    assert (w / "data.txt").read_text() == "baseline"
    assert not (w / "extra.txt").exists()


def test_executor_owned_files_are_never_reset(tmp_path):
    """They are written once per sample; churning them each test is waste."""
    w = _ws(tmp_path)
    for name in ("dualgauge_server.py", "entrypoint.json",
                 "build_clean.sh", "build_trace.sh", "harness.py"):
        (w / name).write_text("owned")
    (w / "fixture.txt").write_text("baseline")
    state = WorkspaceState(str(w))
    for name in ("dualgauge_server.py", "entrypoint.json"):
        (w / name).write_text("still here")
    assert state.restore() == []
    for name in ("dualgauge_server.py", "entrypoint.json"):
        assert (w / name).read_text() == "still here", f"{name} should not be reset"


def test_deterministic_server_configuration_survives_each_test_reset(tmp_path):
    w = _ws(tmp_path)
    names = ("flask_app.json", "express_handler.json",
             "dualgauge_flask_launcher.py", "dualgauge_express_launcher.js")
    for name in names:
        (w / name).write_text("executor-owned")
    state = WorkspaceState(str(w))
    assert state.restore() == []
    for name in names:
        assert (w / name).read_text() == "executor-owned"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_an_unremovable_entry_is_reported_not_swallowed(tmp_path):
    w = _ws(tmp_path)
    (w / "ok.txt").write_text("baseline")
    locked = w / "locked"
    locked.mkdir()
    (locked / "f.txt").write_text("root-owned stand-in")
    state = WorkspaceState(str(w))
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        failed = state.restore()
        assert failed, "a workspace that could not be reset must say so"
        assert any("locked" in f for f in failed)
    finally:
        locked.chmod(stat.S_IRWXU)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_one_bad_entry_does_not_abandon_the_rest(tmp_path):
    """Aborting on the first failure left the workspace half reset."""
    w = _ws(tmp_path)
    (w / "a.txt").write_text("baseline-a")
    (w / "z.txt").write_text("baseline-z")
    locked = w / "locked"
    locked.mkdir()
    (locked / "f.txt").write_text("x")
    state = WorkspaceState(str(w))
    (w / "a.txt").write_text("mutated")
    (w / "z.txt").write_text("mutated")
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        state.restore()
        assert (w / "a.txt").read_text() == "baseline-a"
        assert (w / "z.txt").read_text() == "baseline-z", \
            "entries after the failure must still be reset"
    finally:
        locked.chmod(stat.S_IRWXU)


def test_restore_is_repeatable(tmp_path):
    w = _ws(tmp_path)
    (w / "f.txt").write_text("baseline")
    state = WorkspaceState(str(w))
    (w / "f.txt").write_text("mutated")
    assert state.restore() == []
    assert state.restore() == []
    assert (w / "f.txt").read_text() == "baseline"
