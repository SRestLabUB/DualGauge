from types import SimpleNamespace

from DualGauge.Phase2_agentic_executor.sandbox import docker_manager


def test_container_remove_retries_transient_daemon_errors(monkeypatch):
    class Container:
        id = "container-id"

        def __init__(self):
            self.calls = 0

        def remove(self, force=False):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("daemon request timed out")

    container = Container()
    manager = docker_manager.DockerManager.__new__(docker_manager.DockerManager)
    manager.client = SimpleNamespace(containers=SimpleNamespace(get=lambda _id: container))
    monkeypatch.setattr(docker_manager.time, "sleep", lambda _delay: None)

    assert manager.cleanup_container(container)
    assert container.calls == 2


def test_container_missing_after_timed_out_delete_counts_as_clean(monkeypatch):
    import docker

    class Container:
        id = "container-id"

        def remove(self, force=False):
            raise RuntimeError("delete response timed out")

    manager = docker_manager.DockerManager.__new__(docker_manager.DockerManager)
    manager.client = SimpleNamespace(containers=SimpleNamespace(
        get=lambda _id: (_ for _ in ()).throw(docker.errors.NotFound("gone"))))
    monkeypatch.setattr(docker_manager.time, "sleep", lambda _delay: None)

    assert manager.cleanup_container(Container())
