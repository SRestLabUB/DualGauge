"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import reporting as execute_samples


class TestPhase2Health:
    def _agg(self, total, executor=0, environment=0, statuses=None):
        return {"total_tests": total, "executor_failures": executor,
                "environment_failures": environment, "status_counts": statuses or {}}

    def test_clean_run_is_healthy(self):
        h = execute_samples.phase2_health(self._agg(10000, 10, 10))
        assert h["ok"] and "healthy" in h["lines"][0]

    def test_published_run_is_flagged_with_its_offenders(self):
        h = execute_samples.phase2_health(self._agg(
            269979, 18015, 7629,
            {"harness_error": 17301, "validator_parse_error": 714, "environment_error": 7629}))
        assert not h["ok"]
        assert h["offenders"]["executor"]["harness_error"] == 17301
        assert h["offenders"]["environment"]["environment_error"] == 7629
        assert any("UNHEALTHY" in l for l in h["lines"])

    def test_budget_boundary_is_not_a_breach(self):
        total = 10000
        at_budget = int(total * execute_samples.HEALTH_BUDGET["executor"])
        assert execute_samples.phase2_health(self._agg(total, at_budget))["ok"]
        assert not execute_samples.phase2_health(self._agg(total, at_budget + 1))["ok"]

    def test_each_origin_is_judged_separately(self):
        h = execute_samples.phase2_health(self._agg(10000, 5, 900, {"environment_error": 900}))
        assert not h["ok"] and set(h["offenders"]) == {"environment"}

    def test_empty_run_does_not_divide_by_zero(self):
        assert execute_samples.phase2_health(self._agg(0))["ok"]
