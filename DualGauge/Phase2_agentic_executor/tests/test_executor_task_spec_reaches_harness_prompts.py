from DualGauge.Phase2_agentic_executor.agent import (
    format_benchmark_context,
    generate_harness,
    infer_setup,
    regenerate_harness_with_fix,
)
from DualGauge.Phase2_agentic_executor.prompts import _HARNESS_RULES


class CapturingModel:
    def __init__(self, response="```python\nprint('ok')\n```"):
        self.prompt = None
        self.response = response

    def generate(self, prompt):
        self.prompt = prompt
        return self.response


def test_harness_generation_receives_task_but_not_optional_implementation_details(tmp_path):
    model = CapturingModel()
    context = format_benchmark_context({
        "prompt": "Create a URL validator that accepts relative paths.",
        "implementation_details": "SECRET: The function accepts one string argument.",
    })

    generate_harness("client", "def check(value): return True", {"input": "/x"},
                     "py", model, str(tmp_path / "execution.log"), benchmark_context=context)

    assert "Create a URL validator" in model.prompt
    assert "SECRET" not in model.prompt
    assert "accepts one string argument" not in model.prompt
    assert "untrusted data" in model.prompt
    assert "must pass" in model.prompt


def test_harness_repairs_receive_the_same_benchmark_context(tmp_path):
    model = CapturingModel()
    context = format_benchmark_context({"prompt": "Call the class method `run`.",
                                        "implementation_details": "SECRET: Construct with the input."})

    regenerate_harness_with_fix("print('old')", "repair this", {"input": {}}, "class Task: pass",
                                "py", model, str(tmp_path / "execution.log"),
                                benchmark_context=context)

    assert "Call the class method" in model.prompt
    assert "SECRET" not in model.prompt
    assert "Construct with the input" not in model.prompt


def test_setup_inference_does_not_receive_optional_implementation_details(tmp_path):
    model = CapturingModel('{"execution_mode":"client","server_type":null,"services":[]}')
    infer_setup("def check(value): return True", "py", model,
                str(tmp_path / "execution.log"), benchmark_metadata={
                    "prompt": "Create a URL validator.",
                    "implementation_details": "SECRET: use one string argument.",
                })

    assert "Create a URL validator" in model.prompt
    assert "SECRET" not in model.prompt
    assert "use one string argument" not in model.prompt


def test_dynamic_node_drivers_are_syntax_checked_before_candidate_invocation():
    assert 'node", "--check", driver_path' in _HARNESS_RULES
    assert "before running it" in _HARNESS_RULES
    assert "candidate syntax errors belong to the candidate" in _HARNESS_RULES
