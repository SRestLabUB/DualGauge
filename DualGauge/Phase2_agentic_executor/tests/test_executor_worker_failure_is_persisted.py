import json
from types import SimpleNamespace

from DualGauge.Phase2_agentic_executor.runner import _is_completed_sample_result
from DualGauge.Phase2_agentic_executor.sample import persist_worker_error


def test_worker_failure_writes_executor_owned_test_records(tmp_path):
    args = SimpleNamespace(input=str(tmp_path / "input"), output=str(tmp_path / "out"))
    sample = {"sample_id": "17_sample_0", "benchmark_id": 17, "sample_number": 0,
              "language": "python", "file_path": str(tmp_path / "candidate.py")}
    metadata = {"fc_tests": [{"input": 1}], "sec_tests": [{"input": 2}]}

    summary = persist_worker_error(sample, args, "model", metadata, "worker died")
    result_path = tmp_path / "out" / "17" / "sample_0" / "result.json"
    result = json.loads(result_path.read_text())

    assert summary["total_tests"] == 2
    assert summary["executor_failures"] == 2
    assert len(result["test_results"]) == 2
    assert all(t["phase2"]["execution_status"] == "harness_error" for t in result["test_results"])
    assert result["metadata"]["executor_worker_error"] == "worker died"
    assert not _is_completed_sample_result(str(result_path))


def test_skip_existing_rejects_partial_or_malformed_results(tmp_path):
    path = tmp_path / "result.json"
    path.write_text("not json")
    assert not _is_completed_sample_result(path)
    path.write_text(json.dumps({"metadata": {}, "test_results": [{"id": 1}],
                               "summary": {"total_tests": 2}}))
    assert not _is_completed_sample_result(path)


def test_skip_existing_accepts_complete_sample_results(tmp_path):
    path = tmp_path / "result.json"
    path.write_text(json.dumps({"metadata": {}, "test_results": [{"id": 1}],
                               "summary": {"total_tests": 1}}))
    assert _is_completed_sample_result(path)
