"""The three copies of the reserved-input-key set must say the same thing.

A test input may carry keys that are not arguments to the candidate:
`function` and `method` select WHICH member the test means to call, and
`mock_output` supplies the stdout of a subprocess so the candidate can run
without launching a host command.

Before this was named, it existed in four spellings: a four-element set in
entrypoint.py and a bare `key != "method"` in three other places. A test
carrying `mock_output` next to a `method` selector therefore had the fixture
passed in as an argument on the paths that only knew about `method`.

Two of the copies cannot import the Python constant: js_function_driver.js is
JavaScript, and py_function_driver.py is copied into the container workspace
and run on its own with nothing but the standard library. So they are checked
here instead, by reading them.
"""
import re
from pathlib import Path

from DualGauge.Phase2_agentic_executor.config import NON_ARGUMENT_INPUT_KEYS

INSTRUMENTS = Path(__file__).resolve().parents[1] / "instruments"


def _literal_set(text, pattern):
    match = re.search(pattern, text)
    assert match, "the mirrored constant is missing or was renamed"
    return set(re.findall(r'"([^"]+)"', match.group(1)))


def test_the_set_is_what_the_benchmark_actually_uses():
    """Keys nothing uses are speculative hardcoding; `operation` was one."""
    assert NON_ARGUMENT_INPUT_KEYS == {"function", "method", "mock_output"}


def test_the_javascript_driver_agrees():
    text = (INSTRUMENTS / "js_function_driver.js").read_text(encoding="utf-8")
    mirrored = _literal_set(
        text, r"NON_ARGUMENT_INPUT_KEYS\s*=\s*new Set\(\[([^\]]*)\]\)")
    assert mirrored == set(NON_ARGUMENT_INPUT_KEYS)


def test_the_standalone_python_driver_agrees():
    text = (INSTRUMENTS / "py_function_driver.py").read_text(encoding="utf-8")
    mirrored = _literal_set(
        text, r"NON_ARGUMENT_INPUT_KEYS\s*=\s*frozenset\(\{([^}]*)\}\)")
    assert mirrored == set(NON_ARGUMENT_INPUT_KEYS)


def test_the_standalone_driver_imports_nothing_from_the_package():
    """Why it needs its own copy: it runs alone inside the container."""
    text = (INSTRUMENTS / "py_function_driver.py").read_text(encoding="utf-8")
    assert "from DualGauge" not in text
    assert "import DualGauge" not in text


def test_no_site_filters_on_a_bare_method_key_any_more():
    """The spelling that caused the disagreement must not come back."""
    for name in ("entrypoint.py", "py_function_harness.py", "py_function_driver.py"):
        text = (INSTRUMENTS / name).read_text(encoding="utf-8")
        assert 'key != "method"' not in text, name
    text = (INSTRUMENTS / "js_function_driver.js").read_text(encoding="utf-8")
    assert 'key !== "method"' not in text
