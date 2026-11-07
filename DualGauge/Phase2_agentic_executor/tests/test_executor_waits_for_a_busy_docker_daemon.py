"""A queueing Docker daemon must not be mistaken for a broken one.

Round 7 ran a worker per sample, 300 of them, and lost 180 samples to

    UnixHTTPConnectionPool(host='localhost', port=None): Read timed out.
    (read timeout=60)

That is the docker SDK's own default read timeout, not the daemon failing.
Container creation serialises, a worker waits behind the other 299, and at 60s
the SDK gives up. Each sample then died before writing result.json, so the loss
is silent rather than a recorded failure: python logged 54 status=error against
45 status=success, and the 115 surviving samples are a biased subset that made
the owned-failure rate look worse than it was.
"""
import inspect
import os
import re

from DualGauge.Phase2_agentic_executor.sandbox import docker_manager


def test_the_client_is_given_an_explicit_timeout():
    src = inspect.getsource(docker_manager.DockerManager.__init__)
    assert "from_env(timeout=timeout)" in src
    assert "DockerClient(base_url=docker_host, timeout=timeout)" in src


def test_the_default_is_well_above_the_sdks_sixty_seconds():
    src = inspect.getsource(docker_manager.DockerManager.__init__)
    match = re.search(r'DUALGAUGE_DOCKER_TIMEOUT", "(\d+)"', src)
    assert match, "the default must be stated in one place"
    assert int(match.group(1)) >= 300, "60s is what lost the samples"


def test_the_timeout_is_overridable_by_environment(monkeypatch):
    monkeypatch.setenv("DUALGAUGE_DOCKER_TIMEOUT", "900")
    captured = {}

    class _FakeClient:
        def __init__(self):
            self.images = self.networks = None

    def fake_from_env(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop here: the client call is what we are checking")

    monkeypatch.setattr(docker_manager.docker, "from_env", fake_from_env)
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    try:
        docker_manager.DockerManager()
    except Exception:
        pass
    assert captured.get("timeout") == 900


def test_no_timeout_at_all_would_be_the_bug(monkeypatch):
    """Guard against the argument being dropped again in a refactor."""
    src = inspect.getsource(docker_manager.DockerManager.__init__)
    assert "from_env()" not in src.replace("from_env(timeout=timeout)", "")
