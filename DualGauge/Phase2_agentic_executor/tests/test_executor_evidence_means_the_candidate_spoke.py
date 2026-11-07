"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent


class TestEvidenceMeansTheCandidateSpoke:
    @staticmethod
    def _result(language, observed, expected="x", mode="client"):
        actual_output = any(observed.get(key) not in (None, "", [], {})
                            for key in ("printed_output", "file_output", "http_response", "exception"))
        if language not in ("c", "cpp") and observed.get("return_value") is not None:
            actual_output = True
        if actual_output:
            observed = dict(observed)
            observed.setdefault("_phase2_meta", {
                "candidate_invocation_receipts": [
                    {"pass": "clean", "kind": "function"}
                ]
            })
        return agent.build_phase2_test_result(
            {"category": "Functional Correctness", "expected_output": expected},
            dict(observed, exit_code=observed.get("exit_code", 0)), language=language, execution_mode=mode)

    def test_cpp_exit_code_alone_is_not_evidence(self):
        out = self._result("cpp", {"return_value": 0})
        assert out["phase2"]["evidence_collected"] is False
        assert out["phase2"]["execution_status"] == "no_observable_output"

    def test_python_return_value_is_evidence(self):
        out = self._result("py", {"return_value": 42})
        assert out["phase2"]["evidence_collected"] is True

    def test_empty_collection_return_value_is_evidence(self):
        out = self._result("py", {"return_value": []})
        assert out["phase2"]["evidence_collected"] is True
        assert out["phase2"]["execution_status"] == "executed"

    def test_real_output_is_always_evidence(self):
        assert self._result("cpp", {"printed_output": "42"})["phase2"]["evidence_collected"] is True

    def test_a_test_expecting_nothing_may_be_silent(self):
        out = self._result("cpp", {
            "return_value": 0,
            "_phase2_meta": {"candidate_invocation_receipts": [
                {"pass": "clean", "kind": "candidate_main"}
            ]},
        }, expected="")
        assert out["phase2"]["execution_status"] == "executed"

    def test_a_silent_server_is_always_a_fault(self):
        out = self._result("py", {"return_value": 0}, expected="", mode="server")
        assert out["phase2"]["execution_status"] == "no_observable_output"
