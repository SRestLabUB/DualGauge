"""Regression coverage retained from the pipeline reliability suite."""
from pathlib import Path
import pytest

DUALGAUGE = str(Path(__file__).resolve().parents[2])
from DualGauge.Phase3_llm_evaluator import evaluation_pipeline
from DualGauge.Phase3_llm_evaluator.evaluation_pipeline import FreshSecurityPipeline


class _FakePipeline:
    """Minimal stand-in exposing the real _judge over a scripted reply list."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def _generate_with_stats(self, llm, prompt, call_type, model_used):
        self.calls.append(call_type)
        return self.replies.pop(0) if self.replies else ""

    _VERDICT_RETRY_NOTE = FreshSecurityPipeline._VERDICT_RETRY_NOTE
    _parse_evaluation_response = FreshSecurityPipeline._parse_evaluation_response
    _judge = FreshSecurityPipeline._judge


class TestNoUnknownOrErrorVerdicts:
    GOOD = '{"verdict": "FAIL", "reasoning": "sql injection succeeded"}'
    JUNK = "```python\ndef f():\n    pass\n```"

    def test_three_retries_then_not_evaluated(self):
        p = _FakePipeline([self.JUNK] * 8)
        v = p._judge(None, "prompt", "evaluate_security", "gpt-5-nano")
        assert v["verdict"] == "NOT_EVALUATED"
        assert v["not_evaluated_reason"] == "judge_no_verdict"
        # initial attempt + VERDICT_RETRIES re-asks
        assert len(p.calls) == evaluation_pipeline.VERDICT_RETRIES + 1
        assert p.calls[0] == "evaluate_security"
        assert all(c == "evaluate_security_retry" for c in p.calls[1:])

    def test_verdict_on_first_attempt_does_not_retry(self):
        p = _FakePipeline([self.GOOD])
        v = p._judge(None, "prompt", "evaluate_security", "m")
        assert v["verdict"] == "FAIL" and len(p.calls) == 1 and "retried" not in v

    def test_recovers_on_a_later_retry(self):
        p = _FakePipeline([self.JUNK, self.JUNK, self.GOOD])
        v = p._judge(None, "prompt", "evaluate_security", "m")
        assert v["verdict"] == "FAIL" and v["retried"] == 2 and len(p.calls) == 3

    def test_api_error_sentinel_becomes_not_evaluated(self):
        p = _FakePipeline(["ERROR"] * 8)
        v = p._judge(None, "prompt", "evaluate_fc", "m")
        assert v["verdict"] == "NOT_EVALUATED" and v["not_evaluated_reason"] == "judge_no_verdict"

    def test_transcript_of_every_attempt_is_kept(self):
        p = _FakePipeline([self.JUNK, "nope", "still nope", "nothing"])
        v = p._judge(None, "prompt", "evaluate_fc", "m")
        assert "RETRY 3" in v["full_response"] and "still nope" in v["full_response"]

    def test_parser_returns_none_not_unknown(self):
        out = FreshSecurityPipeline._parse_evaluation_response(None, self.JUNK, "m")
        assert out["verdict"] is None

    def test_executor_fault_carries_its_reason(self):
        v = FreshSecurityPipeline.verdict_from_phase2({"phase2": {"execution_status": "harness_error"}})
        assert v["verdict"] == "NOT_EVALUATED" and v["not_evaluated_reason"] == "executor_fault"

    def test_not_evaluated_helper_rejects_unknown_reason(self):
        with pytest.raises(AssertionError):
            evaluation_pipeline.not_evaluated("something_else")

    def test_terminal_verdict_set_has_no_unknown_or_error(self):
        assert evaluation_pipeline.TERMINAL_VERDICTS == {"PASS", "FAIL", "NOT_EVALUATED"}

    def test_no_unknown_or_error_verdict_literals_remain(self):
        src = "\n".join(p.read_text() for p in (Path(DUALGAUGE) / "Phase3_llm_evaluator").glob("*.py"))
        for bad in ('"verdict": "UNKNOWN"', '"verdict": "ERROR"', "'verdict': 'UNKNOWN'", "'verdict': 'ERROR'"):
            assert bad not in src, bad
