"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent


class TestResolvedInputIsRecorded:
    """All 2,243 file-backed tests recorded input=null, so the judge read
    'Input: None' for every one of them."""

    def test_file_backed_input_is_recorded(self):
        test = {"input": None, "input_file_path": "test_dir/p.json",
                "resolved_input": '{"a": 1}', "category": "Security"}
        out = agent.build_phase2_test_result(test, {"exit_code": 0, "printed_output": "ok"}, language="py")
        assert out["test_case"]["input"] == '{"a": 1}'

    def test_an_inline_input_is_not_overwritten(self):
        test = {"input": "inline", "resolved_input": "other", "category": "Security"}
        out = agent.build_phase2_test_result(test, {"exit_code": 0}, language="py")
        assert out["test_case"]["input"] == "inline"
