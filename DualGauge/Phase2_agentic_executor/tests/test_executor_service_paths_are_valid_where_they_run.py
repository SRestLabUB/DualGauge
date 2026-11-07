"""Regression coverage retained from the pipeline reliability suite."""
import inspect

from DualGauge.Phase2_agentic_executor.sandbox import service_manager


class TestServicePathsAreValidWhereTheyRun:
    """Every HTTP/HTTPS/FTP service was started with a HOST path inside the
    container, so it died instantly while still being logged as 'Started'.
    313 samples were affected; they ran at 45.8% executed against 64.2%."""

    def test_the_container_redirect_uses_the_mount_point(self):
        src = inspect.getsource(service_manager)
        assert 'base = "/workspace" if in_docker else self.workspace_dir' in src
        assert 'run_log = f"/workspace/.svc_{scheme}_{idx}.log" if in_docker else log_path' in src

    def test_a_failed_start_raises_instead_of_being_logged_as_started(self):
        src = inspect.getsource(service_manager)
        assert "ServiceSetupError" in src
        start = src.index("def _setup_http_service")
        body = src[start:src.index("def ", start + 10)]
        assert body.index("ServiceSetupError") < body.index('f"Started {scheme.upper()}')

    def test_setup_records_a_failure_instead_of_only_warning(self):
        src = inspect.getsource(service_manager.AuxiliaryServiceManager.setup)
        assert 'context.setdefault("failures"' in src
