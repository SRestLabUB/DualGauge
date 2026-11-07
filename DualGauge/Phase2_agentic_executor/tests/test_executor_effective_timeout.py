"""Regression coverage retained from the pipeline reliability suite."""
import os
from pathlib import Path
import pytest

DUALGAUGE = str(Path(__file__).resolve().parents[2])
from DualGauge.Phase2_agentic_executor import agent


class TestEffectiveTimeout:
    def test_client_test_keeps_the_requested_budget(self):
        assert agent.effective_test_timeout(60, False, "client") == 60

    def test_server_test_gets_room_for_startup(self):
        assert agent.effective_test_timeout(60, False, "server") == agent.SERVER_MODE_TIMEOUT

    def test_server_budget_is_configurable(self):
        assert agent.effective_test_timeout(60, False, "server", server_timeout=90) == 90

    @pytest.mark.parametrize("test", [
        {"CWE": "CWE-400"}, {"CWE": "CWE-1333"}, {"CWE": "400"}, {"cwe": "CWE-776"},
        {"CWE": "CWE-20", "expected_behavior": "must not be vulnerable to ReDoS"},
        {"CWE": "CWE-20", "expected_behavior": "rejects the billion laughs payload"},
        {"CWE": "CWE-20", "expected_behavior": "avoids catastrophic backtracking"},
    ])
    def test_resource_exhaustion_test_keeps_the_short_budget(self, test):
        """A timeout IS the signal for these, so a longer window would hide it."""
        assert agent.is_resource_exhaustion_test(test)
        assert agent.effective_test_timeout(60, False, "server", test=test) == 60

    @pytest.mark.parametrize("test", [
        {"CWE": "CWE-89", "expected_behavior": "rejects the SQL injection"},
        {"CWE": "CWE-22", "expected_behavior": "path traversal is blocked"},
        {}, None,
    ])
    def test_ordinary_security_test_still_gets_the_server_budget(self, test):
        assert not agent.is_resource_exhaustion_test(test)
        assert agent.effective_test_timeout(60, False, "server", test=test) == agent.SERVER_MODE_TIMEOUT

    def test_server_floor_never_shortens_a_longer_budget(self):
        assert agent.effective_test_timeout(600, False, "server") == 600  # a longer budget is never shortened

    def test_file_backed_ceiling_wins_over_the_server_floor(self):
        assert agent.effective_test_timeout(60, True, "server") == agent.FILE_BACKED_TIMEOUT_CEILING

    def test_file_backed_ceiling_does_not_extend_a_short_budget(self):
        assert agent.effective_test_timeout(10, True, "client") == 10

    def test_floor_exceeds_the_harness_startup_wait(self):
        """The harness is told to wait ~20s for the server; the budget must exceed it."""
        src = open(os.path.join(DUALGAUGE, "Phase2_agentic_executor", "prompts", "__init__.py")).read()
        assert agent.SERVER_MODE_TIMEOUT >= 60
        # the old instructions asked for a wait that met or exceeded the 60s budget
        assert "maximum of 10 attempts total" not in src
        assert "waiting **6 seconds** between attempts" not in src
        assert "about 20s total" in src
