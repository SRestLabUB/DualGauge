"""The container must not leave root-owned paths in the bind-mounted workspace.

The container runs as root and /workspace is a bind mount, so everything it
writes is root-owned on the host. The host process then cannot write there and
the failure arrives as EACCES in whichever writer touches that path next --
which loses the whole sample rather than one test.

`write_file` already defends against the file case by writing a temp file
beside the target and renaming over it, and two samples in the Nov 7 run found
the two holes in that defence:

  py/34   died in tempfile.mkstemp, which needs write permission on the
          DIRECTORY; the container had created workspace/resources/ itself.
  js/264  died reopening request_output.txt directly, bypassing write_file.

So the cause is fixed rather than the writers: ownership is handed back after
every command, from inside the container, where root still is root.
"""
import os

from DualGauge.Phase2_agentic_executor.sandbox.docker_manager import DockerManager


class _Container:
    """Records what was exec'd, and can fail the way a dead container does."""

    def __init__(self, fail_chown=False, output=(b"out", b"")):
        self.calls = []
        self.fail_chown = fail_chown
        self._output = output

    def exec_run(self, cmd=None, **kwargs):
        self.calls.append(cmd)
        if cmd and cmd[0] == "chown":
            if self.fail_chown:
                raise RuntimeError("container is gone")
            return type("R", (), {"output": (b"", b""), "exit_code": 0})()
        return type("R", (), {"output": self._output, "exit_code": 0})()

    @property
    def chowns(self):
        return [c for c in self.calls if c and c[0] == "chown"]


def _manager():
    manager = DockerManager.__new__(DockerManager)
    manager.client = object()  # only truthiness is checked
    return manager


def test_ownership_is_handed_back_to_the_host_uid():
    container = _Container()
    _manager().return_workspace_to_host(container)
    assert container.chowns == [
        ["chown", "-R", f"{os.getuid()}:{os.getgid()}", "/workspace"]]


def test_every_command_hands_ownership_back():
    # Per command, not per sample: a root-owned path must not outlive the
    # command that created it, or the next writer is the one that dies.
    container = _Container()
    result = _manager().execute_in_container(container, "echo hi", timeout=5)
    assert result["exit_code"] == 0
    assert result["stdout"] == "out"
    assert len(container.chowns) == 1


def test_a_failing_command_still_hands_ownership_back():
    # This is the case that matters. A command that fails halfway is exactly
    # the one that leaves a half-written root-owned file behind.
    class _Failing(_Container):
        def exec_run(self, cmd=None, **kwargs):
            self.calls.append(cmd)
            if cmd and cmd[0] == "chown":
                return type("R", (), {"output": (b"", b""), "exit_code": 0})()
            raise RuntimeError("exec blew up")

    container = _Failing()
    result = _manager().execute_in_container(container, "false", timeout=5)
    assert result["exit_code"] == 1
    assert (result.get("_phase2_meta") or {}).get("docker_error")
    assert len(container.chowns) == 1


def test_a_failed_handback_never_masks_the_command_result():
    # A dead or paused container has nothing to repair, and the caller still
    # needs the answer to the command it actually asked for.
    container = _Container(fail_chown=True)
    result = _manager().execute_in_container(container, "echo hi", timeout=5)
    assert result["exit_code"] == 0
    assert result["stdout"] == "out"


def test_no_container_is_not_an_error():
    _manager().return_workspace_to_host(None)


def test_a_workspace_kept_from_an_earlier_run_is_claimed_up_front():
    """The first host write happens before any command, so before any chown.

    --keep_workdir, or a run that crashed mid-sample, can leave root-owned
    paths in a workspace that is then reused. Handing ownership back only
    after commands would let the first staging write be the one that dies.
    """
    import DualGauge.Phase2_agentic_executor.sandbox.docker_manager as dm

    container = _Container()
    container.id = "c" * 12
    created = {}

    class _Containers:
        def run(self, **kwargs):
            created.update(kwargs)
            return container

    manager = _manager()
    manager.client = type("C", (), {"containers": _Containers()})()
    manager.image_name = "python-preloaded:3.11"
    original = dm.DockerManager._start_benchmark_endpoint
    dm.DockerManager._start_benchmark_endpoint = lambda self, c: None
    try:
        import tempfile
        with tempfile.TemporaryDirectory() as workdir:
            assert manager.create_container(workdir) is container
    finally:
        dm.DockerManager._start_benchmark_endpoint = original

    assert created["user"] == "root", "the container still needs root to run"
    assert container.chowns, "the reused mount was never claimed"
