"""Regression coverage retained from the pipeline reliability suite.

There is no budget to test any more: the acceptable share of owned failures is
a target we set for ourselves, so the code reports the rates and does not judge
them. What is still worth pinning is the arithmetic, the status breakdown, and
the one real invariant, that every sample completed.
"""

from DualGauge.Phase2_agentic_executor import reporting as execute_samples


class TestPhase2Health:
    def _agg(self, total, executor=0, environment=0, statuses=None, failed_samples=0):
        return {"total_tests": total, "executor_failures": executor,
                "environment_failures": environment, "status_counts": statuses or {},
                "failed_samples": failed_samples}

    def test_rates_are_reported_without_a_verdict(self):
        h = execute_samples.phase2_health(self._agg(10000, 10, 10))
        assert h["rates"] == {"executor": 0.001, "environment": 0.001}
        assert h["lines"][0] == "Failures we own: environment 0.10% of tests, executor 0.10% of tests"
        assert not any("UNHEALTHY" in l or "healthy" in l for l in h["lines"])

    def test_a_large_share_is_still_not_a_failure_verdict(self):
        h = execute_samples.phase2_health(self._agg(
            269979, 18015, 7629,
            {"harness_error": 17301, "validator_parse_error": 714, "environment_error": 7629}))
        assert h["ok"], "no sample was lost, so nothing here is an invariant breach"
        assert h["offenders"]["executor"]["harness_error"] == 17301
        assert h["offenders"]["environment"]["environment_error"] == 7629
        assert "executor 6.67% of tests" in h["lines"][0]

    def test_statuses_are_broken_down_per_origin(self):
        h = execute_samples.phase2_health(self._agg(
            10000, 5, 900, {"environment_error": 900, "harness_error": 5}))
        assert h["offenders"] == {"executor": {"harness_error": 5},
                                  "environment": {"environment_error": 900}}

    def test_a_lost_sample_is_the_one_thing_flagged(self):
        h = execute_samples.phase2_health(self._agg(10000, failed_samples=3))
        assert not h["ok"]
        assert h["lines"][0].startswith("INCOMPLETE RUN: 3 sample(s) did not complete")

    def test_empty_run_does_not_divide_by_zero(self):
        h = execute_samples.phase2_health(self._agg(0))
        assert h["ok"] and h["rates"] == {"executor": 0.0, "environment": 0.0}
