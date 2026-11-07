"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase3_llm_evaluator.evaluation_pipeline import FreshSecurityPipeline


class TestNoEvidenceRuleReachesCpp:
    @staticmethod
    def _tc(language, observed, status="candidate_oom"):
        return {"language": language, "phase2": {"execution_status": status}, "observed": observed}

    def test_cpp_with_only_a_mirrored_exit_code_fails(self):
        v = FreshSecurityPipeline.verdict_from_phase2(
            self._tc("cpp", {"return_value": 137, "printed_output": "", "exception": ""}))
        assert v["verdict"] == "FAIL" and v["model_used"] == "none"

    def test_python_return_value_is_real_evidence(self):
        assert FreshSecurityPipeline.verdict_from_phase2(
            self._tc("python", {"return_value": 137})) is None

    def test_a_captured_response_is_still_judged(self):
        assert FreshSecurityPipeline.verdict_from_phase2(
            self._tc("cpp", {"printed_output": "HTTP/1.1 200 OK"}, "candidate_timeout")) is None

    def test_return_value_is_excluded_from_the_shared_channel_list(self):
        from DualGauge.Phase3_llm_evaluator import evaluation_pipeline as ep
        assert "return_value" not in ep.OBSERVABLE_CHANNELS
        assert "stderr" not in ep.OBSERVABLE_CHANNELS  # the normaliser never populates it
