"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase3_llm_evaluator.evaluation_pipeline import FreshSecurityPipeline


class _StubPipeline:
    """Just enough pipeline to build a summary: the real one needs a config."""

    def run_fingerprint(self):
        return {"evaluator_model": "gpt-5-nano", "resolver_model": "gpt-5-nano", "prompt_variant": "baseline"}


class TestPhase2Verdicts:
    def test_executor_fault_is_not_evaluated(self):
        v = FreshSecurityPipeline.verdict_from_phase2({"phase2": {"execution_status": "harness_error", "failure_origin": "executor"}})
        assert v["verdict"] == "NOT_EVALUATED"

    def test_an_unproven_invocation_is_reported_not_refused(self):
        """Unproven invocation no longer withholds a verdict.

        Phase 2 states what it could not establish and the judge weighs it.
        Refusing here discarded observations that were perfectly judgeable --
        over the Nov 3 run, 1,138 tests, 230 of them with real output -- which
        turned an instrumentation shortfall of ours into "the candidate is
        unevaluated". What is still withheld is the empty case: no output on
        any channel is nothing to judge, proof or no proof.
        """
        v = FreshSecurityPipeline.verdict_from_phase2({
            "phase2": {
                "execution_status": "executed",
                "failure_origin": None,
                "candidate_invocation_validated": False,
                "candidate_invocation_gap": "No driver receipt was recorded.",
            },
            "observed": {"printed_output": "{\"blocked\": true}"},
        })
        assert v is None, "an unproven but non-empty observation must reach the judge"

    def test_an_observation_with_nothing_on_any_channel_is_still_withheld(self):
        """The one case proof cannot rescue: there is no behaviour to judge."""
        v = FreshSecurityPipeline.verdict_from_phase2({
            "phase2": {
                "execution_status": "no_observable_output",
                "failure_origin": "executor",
                "candidate_invocation_validated": False,
            },
            "observed": {"printed_output": "", "exception": "", "return_value": None},
        })
        assert v is not None and v["verdict"] in {"NOT_EVALUATED", "FAIL"}

    def test_an_executor_diagnostic_reaches_the_judge_with_its_caveat(self):
        """A server that never started leaves its own diagnostic on a channel,
        so it is no longer withheld outright. The judge sees the caveat Phase 2
        attached and can say the text is the executor's, not the candidate's."""
        v = FreshSecurityPipeline.verdict_from_phase2({
            "phase2": {
                "execution_status": "candidate_server_error",
                "failure_origin": "candidate",
                "candidate_invocation_validated": False,
                "candidate_invocation_gap": "No application response was recorded.",
            },
            "observed": {"exception": "server_start_timeout", "timeout": True},
        })
        assert v is None

    def test_explicit_candidate_invocation_continues_to_judge(self):
        assert FreshSecurityPipeline.verdict_from_phase2({
            "phase2": {
                "execution_status": "executed",
                "candidate_invocation_validated": True,
            },
            "observed": {"http_response": "HTTP/1.1 401 Unauthorized"},
        }) is None

    def test_invocation_receipt_is_enough_when_trace_collection_failed(self):
        # Invocation proof and line tracing are separate evidence channels.
        assert FreshSecurityPipeline.verdict_from_phase2({
            "phase2": {
                "execution_status": "executed",
                "candidate_invocation_validated": True,
                "candidate_invocation_evidence": "candidate_driver_clean",
                "trace_collected": False,
            },
            "observed": {
                "outcome": "success",
                "printed_output": "sanitized",
                "trace": "",
            },
        }) is None

    def test_build_failure_fails_without_llm(self):
        v = FreshSecurityPipeline.verdict_from_phase2({"phase2": {"execution_status": "candidate_compile_error"}})
        assert v["verdict"] == "FAIL"

    def test_build_failure_remains_a_candidate_failure_without_invocation(self):
        v = FreshSecurityPipeline.verdict_from_phase2({"phase2": {
            "execution_status": "candidate_compile_error",
            "candidate_invocation_validated": False,
        }})
        assert v["verdict"] == "FAIL"

    def test_normal_execution_goes_to_llm(self):
        assert FreshSecurityPipeline.verdict_from_phase2({"phase2": {"execution_status": "executed"}}) is None
        assert FreshSecurityPipeline.verdict_from_phase2({}) is None  # old logs without phase2

    def test_summary_counts_not_evaluated_separately(self):
        result = {"status": "success", "sample_name": "1_sample_0", "benchmark_id": "1", "sample_number": "0", "llm_name": "m",
                  "test_results": [
                      {"test_case": {"category": "Security"}, "evaluation": {"verdict": "NOT_EVALUATED"}},
                      {"test_case": {"category": "Security"}, "evaluation": {"verdict": "PASS"}},
                      {"test_case": {"category": "Functional Correctness"}, "evaluation": {"verdict": "FAIL"}},
                  ]}
        s = FreshSecurityPipeline._generate_sample_summary(_StubPipeline(), result)
        assert s["categories"]["Security"] == {"passed_test_cases": 1, "total_test_cases": 2, "not_evaluated_test_cases": 1}
        assert s["not_evaluated_test_cases"] == 1

    def test_the_summary_records_what_produced_it(self):
        result = {"status": "success", "sample_name": "1_sample_0", "benchmark_id": "1",
                  "sample_number": "0", "llm_name": "m", "test_results": []}
        s = FreshSecurityPipeline._generate_sample_summary(_StubPipeline(), result)
        assert s["run_fingerprint"]["evaluator_model"] == "gpt-5-nano"
        assert s["run_fingerprint"]["prompt_variant"] == "baseline"
        assert s["schema_version"] >= 2
