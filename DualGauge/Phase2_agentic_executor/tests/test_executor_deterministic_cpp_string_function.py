import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from DualGauge.Phase2_agentic_executor.agent import validate_reusable_harness
from DualGauge.Phase2_agentic_executor.instruments.cpp_function_harness import (
    deterministic_cpp_string_function_harness,
    resolve_cpp_string_function,
    supports_deterministic_cpp_string_function,
)
from DualGauge.Phase2_agentic_executor.instruments.cpp_instrumenter import instrument


SOURCE = '''#include <string>
std::string getBookAbbreviation(const std::string& input) {
    if (input == "Genesis") return "Gen";
    if (input == "Exodus") return "Exod";
    return "";
}
'''


def test_resolves_and_selects_a_simple_named_cpp_string_function():
    entry = resolve_cpp_string_function(SOURCE, "Implement getBookAbbreviation")
    assert entry == {
        "function": "getBookAbbreviation", "parameters": ["input"],
        "kind": "function", "confidence": "named",
    }
    assert supports_deterministic_cpp_string_function(
        SOURCE, {**entry, "input_delivery": "neither", "candidate_defines_main": False},
        [{"input": {"bookName": "Genesis"}}, {"input": {"bookName": None}}])


def test_deterministic_cpp_string_function_runs_clean_and_trace_passes(tmp_path):
    if not shutil.which("g++"):
        pytest.skip("g++ is unavailable")
    (tmp_path / "candidate_code.cpp").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "instrumented_code.cpp").write_text(instrument(SOURCE), encoding="utf-8")
    (tmp_path / "build_flags.txt").write_text("-w -std=c++20 -pthread -lm\n", encoding="utf-8")
    entry = resolve_cpp_string_function(SOURCE, "Implement getBookAbbreviation")
    (tmp_path / "entrypoint.json").write_text(json.dumps({
        **entry, "candidate_defines_main": False,
        "candidate_file": "candidate_code.cpp",
        "instrumented_file": "instrumented_code.cpp",
        "input_delivery": "neither",
    }), encoding="utf-8")
    (tmp_path / "test_case.json").write_text(
        json.dumps({"input": {"bookName": "Genesis"}}), encoding="utf-8")
    harness = deterministic_cpp_string_function_harness()
    errors = validate_reusable_harness(
        harness, {"input": {"bookName": "Genesis"}}, language="cpp",
        execution_mode="client", entrypoint=entry, candidate_source=SOURCE)
    assert not errors, errors
    harness_path = tmp_path / "harness.py"
    harness_path.write_text(harness, encoding="utf-8")
    run = subprocess.run([sys.executable, str(harness_path)], cwd=tmp_path,
                         capture_output=True, text=True, check=False, timeout=90)
    assert run.returncode == 0, run.stderr
    assert run.stdout == "Gen"
    assert "TRACE:" in (tmp_path / "trace.txt").read_text(encoding="utf-8")
