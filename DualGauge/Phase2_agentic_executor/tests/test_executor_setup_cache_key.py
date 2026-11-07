"""Regression coverage retained from the pipeline reliability suite."""
import inspect

from DualGauge.Phase2_agentic_executor import sample as execution_sample


class TestSetupCacheKey:
    def test_it_is_keyed_as_documented(self):
        src = inspect.getsource(execution_sample)
        assert 'cache_key = f"{benchmark_id}_{language}"' in src
        assert "_sample_{sample_number}" not in src.split("cache_key")[1][:120]
