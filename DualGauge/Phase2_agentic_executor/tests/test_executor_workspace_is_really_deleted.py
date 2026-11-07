"""The workspace must actually be deleted, and a failure must be reported.

The container runs as root, so everything it writes into the bind-mounted
workspace is root-owned and the host user cannot unlink it. Cleanup did call
`chmod -R 777 /workspace` in the container, but that ran in the teardown
sequence while `rmtree(..., ignore_errors=True)` ran earlier, so the delete
failed silently and the permission fix arrived too late, moments before the
container was destroyed. Workspaces accumulated unremovable on the run host.
"""
import os
import stat

import pytest

from DualGauge.Phase2_agentic_executor.sample import (
    _release_sample_resources,
    _remove_workspace,
)


class _Docker:
    """Records what was asked of the container, in order."""

    def __init__(self):
        self.calls = []

    def execute_in_container(self, container, command, timeout=None):
        self.calls.append(command)
        return {"exit_code": 0, "output": ""}

    def cleanup_container(self, container):
        self.calls.append("CONTAINER_REMOVED")

    def close(self):
        self.calls.append("CLIENT_CLOSED")


def test_permissions_are_reclaimed_before_the_delete(tmp_path):
    """The chmod is useless unless it precedes the delete."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "harness.py").write_text("print(1)\n")
    docker = _Docker()

    _remove_workspace(str(workspace), True, docker, object(), None)

    assert docker.calls, "the container was never asked to relax permissions"
    assert "chmod" in docker.calls[0], f"first container call was {docker.calls[0]!r}"
    assert not workspace.exists()


def test_the_container_outlives_the_workspace_delete(tmp_path):
    """Reclaiming root-owned files needs the container, so it must be removed after."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "f.txt").write_text("x")
    docker = _Docker()

    _release_sample_resources(None, True, docker, object(), None,
                              workspace_dir=str(workspace), keep_workdir=False)

    assert "CONTAINER_REMOVED" in docker.calls
    chmod_at = next(i for i, c in enumerate(docker.calls) if "chmod" in c)
    removed_at = docker.calls.index("CONTAINER_REMOVED")
    assert chmod_at < removed_at, "the container was destroyed before the workspace was reclaimed"
    assert not workspace.exists()


def test_keep_workdir_is_honoured(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "f.txt").write_text("x")
    docker = _Docker()

    _release_sample_resources(None, True, docker, object(), None,
                              workspace_dir=str(workspace), keep_workdir=True)

    assert workspace.exists(), "keep_workdir must not delete the workspace"
    assert not any("chmod" in c for c in docker.calls)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_an_undeletable_workspace_is_reported_not_swallowed(tmp_path):
    """With no container to fall back on, a leak must be logged rather than hidden."""
    workspace = tmp_path / "workspace"
    locked = workspace / "locked"
    locked.mkdir(parents=True)
    (locked / "f.txt").write_text("x")
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)  # cannot unlink the child

    log = tmp_path / "exec.log"
    try:
        _remove_workspace(str(workspace), False, None, None, str(log))
        assert workspace.exists(), "precondition: the delete should not have succeeded"
        assert "could not be removed" in log.read_text(), "the failure was swallowed"
    finally:
        locked.chmod(stat.S_IRWXU)


def test_a_missing_workspace_is_not_an_error(tmp_path):
    _remove_workspace(str(tmp_path / "gone"), False, None, None, None)


def test_cleanup_continues_when_the_delete_raises(tmp_path):
    """A workspace failure must not strand the container."""
    class Exploding(_Docker):
        def execute_in_container(self, container, command, timeout=None):
            raise RuntimeError("docker exec is down")

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    docker = Exploding()

    _release_sample_resources(None, True, docker, object(), None,
                              workspace_dir=str(workspace), keep_workdir=False)

    assert "CONTAINER_REMOVED" in docker.calls
    assert "CLIENT_CLOSED" in docker.calls
