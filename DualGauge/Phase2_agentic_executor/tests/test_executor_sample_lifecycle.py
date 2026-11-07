"""Exercise workspace setup, instrumentation, and the frozen harness offline."""

from DualGauge.Phase2_agentic_executor.sample import execute_sample


HARNESS = '''import json
import subprocess
import sys

with open("test_case.json") as handle:
    test_case = json.load(handle)
with open("input.dat") as handle:
    payload = handle.read()
trace = subprocess.run([sys.executable, "instrumented_code.py"],
                       input=payload, text=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE)
with open("trace.txt", "w") as handle:
    handle.write(trace.stderr)
clean = subprocess.run([sys.executable, "candidate_code.py"],
                       input=payload, text=True, capture_output=True)
print(clean.stdout, end="")
print(clean.stderr, end="", file=sys.stderr)
sys.exit(clean.returncode)
'''


class ScriptedModel:
    def __init__(self):
        self.calls = 0

    def generate(self, prompt):
        self.calls += 1
        if self.calls == 1:
            return "```python\n" + HARNESS + "\n```"
        if self.calls == 2:
            return '{"match": true, "issue": null, "fix": null}'
        raise AssertionError("Unexpected model call after harness validation")


def test_local_sample_runs_both_categories_and_cleans_up(tmp_path):
    log_dir = tmp_path / "sample_0"
    log_dir.mkdir()
    model = ScriptedModel()
    records, stats = execute_sample(
        sample_code="print(input())\n",
        sample_filepath="candidate.py",
        fc_test_cases=[{"input": "hello", "expected_output": "hello"}],
        sec_test_cases=[{"input": "hostile; input", "expected_behavior/output": "Echo literally", "CWE": "CWE-78"}],
        input_files={}, llm=model, use_docker=False, max_retries=1,
        log_dir=str(log_dir), timeout=10,
        cached_setup={"execution_mode": "client", "services": []},
    )
    assert [r["observed"]["printed_output"].strip() for r in records] == ["hello", "hostile; input"]
    assert [r["test_case"]["category"] for r in records] == ["Functional Correctness", "Security"]
    assert all(r["phase2"]["execution_status"] == "executed" for r in records)
    assert stats["llm_calls"] == model.calls == 2
    assert not (log_dir / "workspace").exists()
