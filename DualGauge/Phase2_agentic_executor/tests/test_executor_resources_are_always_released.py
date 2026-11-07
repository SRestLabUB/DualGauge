"""Regression coverage retained from the pipeline reliability suite."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from DualGauge.Phase2_agentic_executor import sample as execution_sample


class TestResourcesAreAlwaysReleased:
    class _Mgr:
        def __init__(self): self.torn = False
        def teardown(self): self.torn = True

    class _Docker:
        def __init__(self, fail=False): self.cleaned = self.closed = False; self.fail = fail
        def create_container(self, **kw): return "c1"
        def execute_in_container(self, *a, **k):
            if self.fail: raise RuntimeError("chmod blew up")
            return {"exit_code": 0, "stdout": "", "stderr": ""}
        def cleanup_container(self, c): self.cleaned = True
        def close(self): self.closed = True

    def test_everything_is_released(self, tmp_path):
        svc, dkr = self._Mgr(), self._Docker()
        execution_sample._release_sample_resources(svc, True, dkr, "c1", str(tmp_path / "log"))
        assert svc.torn and dkr.cleaned and dkr.closed

    def test_one_failing_step_does_not_block_the_others(self, tmp_path):
        svc, dkr = self._Mgr(), self._Docker(fail=True)
        execution_sample._release_sample_resources(svc, True, dkr, "c1", str(tmp_path / "log"))
        assert svc.torn and dkr.cleaned and dkr.closed

    def test_it_never_raises(self, tmp_path):
        execution_sample._release_sample_resources(None, True, None, None, str(tmp_path / "log"))

    def test_the_test_loop_releases_on_an_unexpected_failure(self, tmp_path):
        """A fault inside the test loop must still release every resource.

        This used to assert that the source contained `except BaseException:`.
        The lifetime is now a single try/finally spanning acquisition to
        release, so the guarantee is checked by causing the failure instead of
        by reading the source for one particular spelling of the handler.
        """
        dkr = self._Docker()
        model = SimpleNamespace(generate=lambda prompt: "unused")
        original = model.generate
        with patch.object(execution_sample, "DockerManager", lambda **kw: dkr), \
                patch.object(execution_sample, "prepare_instrumented_source"), \
                patch.object(execution_sample, "infer_setup",
                             side_effect=KeyboardInterrupt("interrupted mid-run")):
            with pytest.raises(KeyboardInterrupt):
                execution_sample.execute_sample(
                    "print(1)", "candidate.py", [{"input": "x"}], [], {},
                    model, True, 1, str(tmp_path))
        assert dkr.cleaned and dkr.closed
        assert model.generate is original
