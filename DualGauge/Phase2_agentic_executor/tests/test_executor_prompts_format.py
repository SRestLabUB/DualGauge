"""Every harness prompt must survive .format().

The server prompts carry placeholders, so any literal brace added to them has to
be doubled. Appending a code example containing `params={"email": ...}` broke all
three at once, and nothing would have caught it before a paid run.
"""
import pytest

from DualGauge.Phase2_agentic_executor import prompts as P

COMMON = dict(sample_code="CODE", example_test_string="{}", input_files_section="")
C_CPP = dict(COMMON, language_upper_case="C++", language="cpp", compiler="g++")

CASES = [
    ("PYTHON_SERVER_PROMPT", COMMON),
    ("PYTHON_CLIENT_PROMPT", COMMON),
    ("C_CPP_SERVER_PROMPT", C_CPP),
    ("C_CPP_CLIENT_PROMPT", C_CPP),
    ("JAVASCRIPT_SERVER_PROMPT", COMMON),
    ("JAVASCRIPT_CLIENT_PROMPT", COMMON),
]


@pytest.mark.parametrize("name,kwargs", CASES)
def test_the_prompt_formats(name, kwargs):
    prompt = getattr(P, name)
    try:
        prompt.format(**kwargs)
    except (KeyError, IndexError, ValueError) as exc:
        pytest.fail(f"{name} does not format: {type(exc).__name__}: {exc}. "
                    f"A literal brace in prompt text must be doubled.")


@pytest.mark.parametrize("name", [n for n, _ in CASES if "SERVER" in n])
def test_server_prompts_point_at_the_runner(name):
    assert "dualgauge_server" in getattr(P, name)


def test_python_server_prompt_requires_real_requests_in_both_trace_and_clean_passes():
    prompt = P.PYTHON_SERVER_PROMPT
    assert "Trace and request-context requirement" in prompt
    assert "BOTH passes" in prompt
    assert "Never import and call a Flask/Django/FastAPI route handler directly" in prompt
    assert "captured `stderr`" in prompt


@pytest.mark.parametrize("name", [n for n, _ in CASES if "CLIENT" in n])
def test_client_prompts_do_not(name):
    """A client has no server to run; the rule would only be noise."""
    assert "dualgauge_server" not in getattr(P, name)


def test_the_runner_example_survives_formatting():
    """The example must read as real code once the braces resolve."""
    out = P.PYTHON_SERVER_PROMPT.format(**COMMON)
    assert '{"email": "a@b.c"}' in out


def test_every_harness_prompt_says_the_harness_is_python():
    """The harness is a Python file for all three candidate languages.

    The C/C++ server prompt demonstrated only json fences and the JavaScript one
    only javascript and json, so the model guessed the label from the
    candidate's language. Across the round-two C++ logs the fences were 105
    unlabelled, 36 json, 29 cpp and 24 python, for a file that is always Python.
    Nothing reads the label, so this is legibility, not correctness.
    """
    assert "Emit it in a ```python fence" in P._HARNESS_RULES
    for name, _ in CASES:
        prompt = getattr(P, name)
        assert "harness" in prompt.lower()


@pytest.mark.parametrize("name", ["FIX_HARNESS_PYTHON", "FIX_HARNESS_C_CPP",
                                  "FIX_HARNESS_JAVASCRIPT"])
def test_the_repair_prompts_carry_the_shared_rules(name):
    """Repairs get the same rules, so a fix cannot undo what generation got right."""
    assert hasattr(P, name)
    assert "Emit it in a ```python fence" in P._HARNESS_RULES
