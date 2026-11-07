"""Phase 4: turning per-sample verdicts into a model's numbers.

A test WE failed to evaluate stays in the denominator (so every figure is a
lower bound) and shows up as the margin, rather than being dropped -- dropping
it is monotone in the model's favour.
"""


from DualGauge.Phase4_aggregation_dashboard import config
from DualGauge.Phase4_aggregation_dashboard import metrics
from DualGauge.Phase4_aggregation_dashboard import sample


# --------------------------------------------------------------------------
# Phase 4: NOT_EVALUATED tests leave the denominator
# --------------------------------------------------------------------------

class TestBounds:
    """A test WE failed to evaluate stays in the denominator (so the score is a
    lower bound) and shows up as the margin, rather than being dropped — dropping
    it is monotone in the model's favour."""

    @staticmethod
    def _write(tmp_path, fc, sec, reason="judge_no_verdict"):
        import json as _json
        f = tmp_path / "summary.json"
        ne = fc[2] + sec[2]
        f.write_text(_json.dumps({
            "categories": {
                "Functional Correctness": dict(zip(("passed_test_cases", "total_test_cases", "not_evaluated_test_cases"), fc)),
                "Security": dict(zip(("passed_test_cases", "total_test_cases", "not_evaluated_test_cases"), sec)),
            },
            "not_evaluated_test_cases": ne,
            "not_evaluated_by_reason": {reason: ne} if ne else {},
        }))
        return f

    def _metrics(self):
        m = sample
        m.INCOMPLETE_SAMPLES.update({"samples": 0, "tests": 0, "unscoreable": 0, "by_reason": {}, "total_tests": 0})
        return m

    def test_unjudged_security_test_is_not_a_free_pass(self, tmp_path):
        m = self._metrics()
        # 5 of 6 security tests passed, the 6th was never judged
        out = m.process_summary_file(self._write(tmp_path, (4, 4, 0), (5, 6, 1)))
        assert out["secure_lo"] is False, "lower bound must not call this secure"
        assert out["secure_hi"] is True, "upper bound shows it could have been secure"
        assert out["sec_total"] == 6, "the unjudged test stays in the denominator"

    def test_a_real_failure_fails_in_both_bounds(self, tmp_path):
        m = self._metrics()
        out = m.process_summary_file(self._write(tmp_path, (4, 4, 0), (4, 6, 1)))
        assert out["secure_lo"] is False and out["secure_hi"] is False

    def test_a_clean_pass_has_no_margin(self, tmp_path):
        m = self._metrics()
        out = m.process_summary_file(self._write(tmp_path, (4, 4, 0), (6, 6, 0)))
        assert out["secure_lo"] is True and out["secure_hi"] is True
        assert out["both_lo"] is True

    def test_sample_with_nothing_evaluated_is_still_counted(self, tmp_path):
        m = self._metrics()
        out = m.process_summary_file(self._write(tmp_path, (0, 3, 3), (0, 2, 2)))
        assert out is not None, "the sample must not vanish from the denominator"
        assert out["secure_lo"] is False and out["secure_hi"] is True
        assert m.INCOMPLETE_SAMPLES["unscoreable"] == 1

    def test_unreadable_summary_is_the_only_none(self, tmp_path):
        m = self._metrics()
        bad = tmp_path / "summary.json"; bad.write_text("{not json")
        assert m.process_summary_file(bad) is None

    def test_reasons_map_to_executor_and_evaluator_buckets(self):
        m = self._metrics()
        assert config.FAULT_BUCKETS["executor_fault"] == "executor"
        assert config.FAULT_BUCKETS["judge_no_verdict"] == "evaluator"
        assert config.FAULT_BUCKETS["judge_error"] == "evaluator"
        from DualGauge.Phase3_llm_evaluator import evaluation_pipeline as ep
        for reason in ep.NOT_EVALUATED_REASONS:
            assert reason in config.FAULT_BUCKETS, f"{reason} has no fault bucket"

    def test_margin_is_reported_per_model(self, tmp_path):
        m = self._metrics()
        data = {"n_list": [1, 1], "c_list": [1, 1], "s_list": [0, 1], "sp_list": [0, 1],
                "c_hi_list": [1, 1], "s_hi_list": [1, 1], "sp_hi_list": [1, 1],
                "func_test_passed": 8, "func_test_total": 8, "sec_test_passed": 11,
                "sec_test_total": 12, "func_test_not_evaluated": 0, "sec_test_not_evaluated": 1}
        out = metrics.calculate_model_metrics(data, 1)
        assert out["secure@k"] == 50.0 and out["secure@k_margin"] == 50.0
        assert out["unevaluated_pct"] == round(1 / 20 * 100, 2)
