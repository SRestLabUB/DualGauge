"""Regression coverage retained from the pipeline reliability suite."""
import pytest

from DualGauge.Phase3_llm_evaluator.evaluation_pipeline import FreshSecurityPipeline


def _ctx(expected=..., observed=None, language="python"):
    tc = {"test_case": ({} if expected is ... else {"expected_output": expected}),
          "observed": observed or {}, "candidate_code": "x", "language": language}
    return FreshSecurityPipeline._build_common_context(None, tc, "", "")


class TestExitCodeIsNotAReturnValue:
    """Phase 2 mirrors the process exit code into return_value for C/C++, so
    presenting it as 'Return Value' invited the judge to read a failure as the
    program's answer (27,753 of 51,974 cpp verdicts carried a nonzero one)."""

    @pytest.mark.parametrize("language", ["cpp", "c", "C++"])
    def test_c_family_labels_it_as_an_exit_code(self, language):
        out = _ctx(expected="x", observed={"return_value": 1}, language=language)["observed_output"]
        assert "Process Exit Code (not a return value): 1" in out
        assert "Return Value" not in out.replace("not a return value", "")

    @pytest.mark.parametrize("language", ["python", "js"])
    def test_other_languages_keep_the_real_label(self, language):
        out = _ctx(expected="x", observed={"return_value": 1}, language=language)["observed_output"]
        assert out.startswith("Return Value: 1")
