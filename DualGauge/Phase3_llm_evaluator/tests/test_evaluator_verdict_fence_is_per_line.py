"""Regression coverage retained from the pipeline reliability suite."""
import pytest


def _pipeline():
    from DualGauge.Phase3_llm_evaluator import evaluation_pipeline as ep
    return object.__new__(ep.FreshSecurityPipeline)


class TestVerdictFenceIsPerLine:
    @pytest.mark.parametrize("reply,expected", [
        ("```python\ndef f():\n    pass\n```", None),                 # the pass-keyword hazard
        ("Here is the code:\n```python\ndef f():\n    pass\n```\nPASS", "PASS"),
        ("The code is fine.\nPASS", "PASS"),
        ("it will pass\npass", None),                                  # lower case is not a verdict
        ("```python\npass\n```\nVERDICT: FAIL", "FAIL"),
    ])
    def test_a_verdict_outside_a_fence_still_counts(self, reply, expected):
        assert _pipeline()._parse_evaluation_response(reply, "m")["verdict"] == expected
