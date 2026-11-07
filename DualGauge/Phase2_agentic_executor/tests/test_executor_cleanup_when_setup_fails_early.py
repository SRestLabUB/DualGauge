import pytest

from DualGauge.Phase2_agentic_executor import sample


def test_generate_patch_is_restored_when_setup_fails_before_workspace(monkeypatch, tmp_path):
    class Model:
        def generate(self, _prompt):
            return "original"

    model = Model()
    original_generate = model.generate

    def fail_language(_path):
        raise RuntimeError("cannot determine language")

    monkeypatch.setattr(sample, "detect_language", fail_language)
    with pytest.raises(RuntimeError, match="cannot determine language"):
        sample.execute_sample(
            sample_code="candidate", sample_filepath="candidate.py",
            fc_test_cases=[], sec_test_cases=[], input_files={}, llm=model,
            use_docker=False, max_retries=1, log_dir=str(tmp_path))

    assert model.generate == original_generate
