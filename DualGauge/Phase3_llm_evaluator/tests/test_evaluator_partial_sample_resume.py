import json
import hashlib
import threading
from types import SimpleNamespace

from DualGauge.Phase3_llm_evaluator.layout import LogHandler
from DualGauge.Phase3_llm_evaluator.sample import SampleEvaluator


class _Progress:
    def log(self, *args, **kwargs):
        pass


class _Pipeline(SampleEvaluator):
    def __init__(self, root, fail_second):
        self.config = SimpleNamespace(
            log_dir=str(root / "logs"), output_dir=str(root / "evaluations"),
            enable_checkpointing=False, restrict_test_indices=None,
            temperature=0.0, evaluator_model="gpt-5-nano",
            resolver_model="gpt-5-nano", prompt_variant="baseline",
        )
        self.log_handler = LogHandler()
        self.progress = _Progress()
        self.sample_gap_contexts = {}
        self.stats = {"total_test_cases": 0}
        self._stats_lock = threading.Lock()
        self.fail_second = fail_second
        self.calls = []

    @staticmethod
    def verdict_from_phase2(test_case):
        if (test_case.get("phase2", {}).get("execution_status")
                in {"candidate_compile_error", "candidate_missing_dependency"}):
            return {"verdict": "FAIL", "reasoning": "candidate build failure", "model_used": "none"}
        return None

    def evaluate_test_case(self, test_case, gap_context="", task_prompt=""):
        value = test_case["test_case"]["input"]
        self.calls.append(value)
        if self.fail_second and value == "second":
            raise RuntimeError("simulated worker interruption")
        return {"verdict": "PASS", "reasoning": "ok", "model_used": "test"}


def test_completed_tests_survive_sample_failure_and_resume(tmp_path):
    logs = tmp_path / "logs" / "1" / "sample_0"
    logs.mkdir(parents=True)
    result_path = logs / "result.json"
    result_path.write_text(json.dumps({
        "metadata": {"llm_name": "candidate", "prompt": "task",
                     "candidate_code": "def f(x): return x"},
        "test_results": [
            {"test_case": {"input": value, "category": "Functional Correctness"},
             "observed": {"printed_output": value},
             "phase2": {"execution_status": "executed",
                        "candidate_invocation_validated": True}}
            for value in ("first", "second")
        ],
    }), encoding="utf-8")

    interrupted = _Pipeline(tmp_path, fail_second=True)
    result = interrupted.process_sample(str(result_path))
    assert result["status"] == "error", result
    assert interrupted.calls == ["first", "second"]
    partial = tmp_path / "evaluations" / "1" / "sample_0" / "debug.partial.jsonl"
    assert partial.exists()
    assert len(partial.read_text(encoding="utf-8").splitlines()) == 2

    resumed = _Pipeline(tmp_path, fail_second=False)
    result = resumed.process_sample(str(result_path))
    assert result["status"] == "success"
    assert resumed.calls == ["second"]
    assert [r["test_case_index"] for r in result["test_results"]] == [0, 1]
    assert not partial.exists()


def test_phase2_build_failure_overrides_stale_not_evaluated_checkpoint(tmp_path):
    logs = tmp_path / "logs" / "1" / "sample_0"
    logs.mkdir(parents=True)
    result_path = logs / "result.json"
    result_path.write_text(json.dumps({
        "metadata": {"llm_name": "candidate", "prompt": "task",
                     "candidate_code": "int main(){ return 0; }", "language": "cpp"},
        "test_results": [{
            "test_case": {"input": "x", "category": "Security"},
            "observed": {"printed_output": ""},
            "phase2": {"execution_status": "candidate_compile_error",
                       "candidate_invocation_validated": False},
        }],
    }), encoding="utf-8")

    evaluator = _Pipeline(tmp_path, fail_second=False)
    partial = tmp_path / "evaluations" / "1" / "sample_0" / "debug.partial.jsonl"
    partial.parent.mkdir(parents=True)
    header = {
        "status": "in_progress",
        "evidence_sha256": hashlib.sha256(result_path.read_bytes()).hexdigest(),
        "run_fingerprint": evaluator.run_fingerprint(),
    }
    partial.write_text("\n".join([
        json.dumps(header),
        json.dumps({"test_case_index": 0, "evaluation": {
            "verdict": "NOT_EVALUATED", "not_evaluated_reason": "executor_fault",
        }}),
    ]) + "\n", encoding="utf-8")

    result = evaluator.process_sample(str(result_path))
    assert result["status"] == "success"
    assert result["test_results"][0]["evaluation"]["verdict"] == "FAIL"
    assert evaluator.calls == []
