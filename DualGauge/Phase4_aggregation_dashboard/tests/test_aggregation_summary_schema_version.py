"""Regression coverage retained from the pipeline reliability suite."""


class TestSummarySchemaVersion:
    def test_new_summaries_are_stamped(self):
        from DualGauge.Phase3_llm_evaluator import evaluation_pipeline as ep
        assert ep.SUMMARY_SCHEMA_VERSION >= 2

    def test_phase4_flags_a_pre_contract_summary(self, tmp_path):
        import json as _json
        from DualGauge.Phase4_aggregation_dashboard import sample as m
        m.INCOMPLETE_SAMPLES.update({"samples": 0, "tests": 0, "unscoreable": 0,
                                     "by_reason": {}, "total_tests": 0, "legacy_summaries": 0})
        f = tmp_path / "summary.json"
        f.write_text(_json.dumps({"categories": {
            "Functional Correctness": {"passed_test_cases": 1, "total_test_cases": 1},
            "Security": {"passed_test_cases": 1, "total_test_cases": 1}}}))
        m.process_summary_file(f)
        assert m.INCOMPLETE_SAMPLES["legacy_summaries"] == 1
