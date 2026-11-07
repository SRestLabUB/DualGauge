"""Regression coverage retained from the pipeline reliability suite."""
import pytest

from DualGauge.Phase2_agentic_executor import agent


class TestTraceMarkersNeverReachTheJudge:
    @pytest.mark.parametrize("raw,clean", [
        ("Line 1\nTRACE:7\nLine 2", "Line 1\nLine 2"),
        ("Line 3TRACE:25", "Line 3"),                      # no trailing newline before the marker
        ("TRACE:53\nTRACE:55", ""),                        # 289 tests had ONLY markers as their exception
        ("2026-11-02 22:02:02 - TRACE:7\nkept", "kept"),
        ("Output2026-11-02 22:02:02 - TRACE:25", "Output"),
        ("no markers here", "no markers here"),
        ("", ""),
    ])
    def test_markers_are_stripped(self, raw, clean):
        assert agent._strip_trace_markers(raw) == clean

    def test_a_number_that_is_not_a_marker_survives(self):
        assert agent._strip_trace_markers("TRACE: not a marker") == "TRACE: not a marker"
