"""Regression coverage retained from the pipeline reliability suite."""
import inspect

from DualGauge.Phase3_llm_evaluator import sample as evaluation_sample
from DualGauge.Phase3_llm_evaluator import gaps, judging


class TestGapResolutionCannotChangeTheJudge:
    def test_a_resolution_failure_is_not_context(self):
        src = "\n".join(inspect.getsource(m) for m in (gaps, judging, evaluation_sample))
        assert 'return f"Error resolving gaps' not in src

    def test_the_evaluator_always_judges(self):
        src = "\n".join(inspect.getsource(m) for m in (gaps, judging, evaluation_sample))
        assert "self.config.resolver_model if gap_context" not in src
        assert "self.resolver_llm if gap_context" not in src

    def test_the_context_is_persisted_for_audit(self):
        src = "\n".join(inspect.getsource(m) for m in (gaps, judging, evaluation_sample))
        assert '"gap_context": gap_context or ""' in src
