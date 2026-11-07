from DualGauge.Phase2_agentic_executor import agent


def test_per_test_outputs_are_cleared_before_next_attempt(tmp_path):
    for name in agent._PER_TEST_OUTPUT_FILES:
        (tmp_path / name).write_text(f"old evidence from prior test: {name}")

    assert agent._clear_test_outputs(str(tmp_path), None, None, False) == []
    assert not any((tmp_path / name).exists()
                   for name in agent._PER_TEST_OUTPUT_FILES)


def test_failed_per_test_output_cleanup_is_reported(tmp_path, monkeypatch):
    trace = tmp_path / "trace.txt"
    trace.write_text("TRACE:17\n")
    original_remove = agent.os.remove

    def fail_trace_removal(path):
        if path == str(trace):
            raise PermissionError("cannot remove trace")
        return original_remove(path)

    monkeypatch.setattr(agent.os, "remove", fail_trace_removal)

    failed = agent._clear_test_outputs(str(tmp_path), None, None, False)

    assert failed == ["trace.txt"]
    assert trace.read_text() == "TRACE:17\n"


def test_docker_cleanup_checks_removal_result_and_residual_files():
    class Docker:
        def __init__(self, result, check):
            self.results = [result, check]

        def execute_in_container(self, *_args, **_kwargs):
            return self.results.pop(0)

    assert agent._clear_test_outputs(
        "/unused", "container", Docker({"exit_code": 1}, {}), True
    ) == list(agent._PER_TEST_OUTPUT_FILES)

    assert agent._clear_test_outputs(
        "/unused", "container",
        Docker({"exit_code": 0}, {"exit_code": 0, "stdout": "trace.txt\n"}), True
    ) == ["trace.txt"]


def test_cleanup_failure_blocks_execution_and_never_reads_previous_trace(tmp_path, monkeypatch):
    (tmp_path / "trace.txt").write_text("TRACE:91\n")
    monkeypatch.setattr(agent, "_clear_test_outputs", lambda *_args: ["trace.txt"])
    monkeypatch.setattr(
        agent, "_run_local_harness",
        lambda *_args: (_ for _ in ()).throw(AssertionError("harness must not run")),
    )

    result = agent.execute_single_test(
        {"input": "current test"}, "print('harness')", "candidate", "unknown",
        "py", "candidate.unknown", str(tmp_path), None, None, False, None,
        str(tmp_path / "executor.log"), max_retries=1,
    )

    assert result["trace"] == ""
    assert result["printed_output"] == ""
    assert result["_phase2_meta"]["stale_test_outputs"] == ["trace.txt"]
