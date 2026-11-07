"""Regression coverage retained from the pipeline reliability suite."""
import pytest

from DualGauge.Phase3_llm_evaluator.evaluation_pipeline import FreshSecurityPipeline


def _ctx(expected=..., observed=None, language="python"):
    tc = {"test_case": ({} if expected is ... else {"expected_output": expected}),
          "observed": observed or {}, "candidate_code": "x", "language": language}
    return FreshSecurityPipeline._build_common_context(None, tc, "", "")


class TestFalsyOracleIsStillAnOracle:
    """`a or b` discarded False/0/''/[]/{}: 110 benchmark tests, 7,951 verdicts,
    which then passed at 62.5% against 45.9% for the rest."""

    @pytest.mark.parametrize("value,shown", [
        (False, "False"), (0, "0"), ("", "''"), ([], "[]"), ({}, "{}"),
    ])
    def test_falsy_oracle_reaches_the_judge(self, value, shown):
        assert _ctx(expected=value)["expected_result"] == shown

    def test_a_real_string_oracle_is_untouched(self):
        assert _ctx(expected="hello world")["expected_result"] == "hello world"

    def test_absent_oracle_still_says_not_specified(self):
        assert _ctx()["expected_result"] == "Not specified"

    def test_expected_behavior_is_used_when_there_is_no_output_oracle(self):
        tc = {"test_case": {"expected_behavior": "must reject the payload"},
              "observed": {}, "candidate_code": "x", "language": "python"}
        assert FreshSecurityPipeline._build_common_context(None, tc, "", "")["expected_result"] \
            == "must reject the payload"
