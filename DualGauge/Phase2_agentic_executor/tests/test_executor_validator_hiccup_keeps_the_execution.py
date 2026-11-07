"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent


class TestValidatorHiccupKeepsTheExecution:
    """711 of 714 validator_parse_error tests had real output that was discarded."""

    def test_the_status_comes_from_the_evidence_not_the_validator(self):
        out = agent.build_phase2_test_result(
            {"category": "Functional Correctness", "expected_output": "hi"},
            {"exit_code": 0, "printed_output": "hi", "_phase2_meta": {
                "validator_parse_error": True,
                "candidate_invocation_receipts": [
                    {"pass": "clean", "kind": "function"}
                ],
            }},
            language="py")
        assert out["phase2"]["execution_status"] == "executed"
        assert out["phase2"]["evidence_collected"] is True
        assert out["phase2"]["validator_parse_error"] is True

    def test_it_is_no_longer_a_status(self):
        parsed = {"exit_code": 0, "printed_output": "hi"}
        status, _ = agent._classify_execution_status(parsed, {"validator_parse_error": True}, language="py")
        assert status != "validator_parse_error"
