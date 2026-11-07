"""Regression coverage retained from the pipeline reliability suite."""
import inspect


class TestReasoningPathKeepsItsParameters:
    def test_seed_and_temperature_are_sent(self):
        import importlib
        openai_mod = importlib.import_module("DualGauge.models.openai")
        src = inspect.getsource(openai_mod)
        branch = src[src.index("if self.reasoning_effort:"):]
        branch = branch[:branch.index("def ", 10)]
        assert 'response_kwargs["seed"] = seed' in branch
        assert 'response_kwargs["temperature"] = self.temperature' in branch
