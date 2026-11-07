"""Regression coverage retained from the pipeline reliability suite."""
import pytest

from DualGauge.Phase2_agentic_executor import agent


class TestTimeoutNeedsOurOwnMarker:
    def test_the_word_in_candidate_source_is_not_a_timeout(self):
        msg = "  File 'c.py', line 3\n    r = requests.get(u, timeout=5)\nConnectionError: refused"
        assert agent._deterministic_error_category(msg) != "timeout"

    @pytest.mark.parametrize("msg", ["Command exceeded 60s and was terminated.",
                                     "the request timed out", "possible ddos"])
    def test_real_timeout_signals_still_match(self, msg):
        assert agent._deterministic_error_category(msg) == "timeout"
