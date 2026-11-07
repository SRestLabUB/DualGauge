"""Executor-owned two-pass harness for supported C/C++ main candidates."""
import shutil
import subprocess
import sys

import pytest

from DualGauge.Phase2_agentic_executor.agent import validate_reusable_harness
from DualGauge.Phase2_agentic_executor.instruments.cpp_main_harness import (
    deterministic_cpp_main_harness,
    supports_deterministic_cpp_main,
)


def _entry(delivery="stdin", parses_json=False):
    return {"candidate_defines_main": True, "input_delivery": delivery,
            "parses_json": parses_json}


@pytest.mark.parametrize("delivery,value", [
    ("stdin", {"count": 4}),
    ("stdin", "4 9"),
    ("argv", ["4", "9"]),
    ("both", {"stdin": "4", "argv": ["9"]}),
    ("neither", None),
])
def test_supports_simple_main_input_shapes(delivery, value):
    case = {"input": value}
    source = "int main(){return 0;}"
    if delivery == "stdin" and value == "4 9":
        source = "int main(){std::string s; std::getline(std::cin,s);}"
    assert supports_deterministic_cpp_main(
        source, _entry(delivery, parses_json=(delivery == "stdin" and isinstance(value, dict))),
        [case], "cpp")


def test_rejects_ambiguous_or_file_backed_inputs():
    assert not supports_deterministic_cpp_main(
        "int main(){return 0;}", _entry("stdin"), [{"input": {"message": "two words"}}], "cpp")
    assert not supports_deterministic_cpp_main(
        "int main(){return 0;}", _entry("stdin"),
        [{"input": "x", "input_file_path": "fixture.txt"}], "cpp")
    assert not supports_deterministic_cpp_main(
        "int main(){return 0;}", {"candidate_defines_main": False, "input_delivery": "stdin"},
        [{"input": "x"}], "cpp")


def test_supports_file_fixture_object_when_main_receives_its_path():
    case = {"input": {"token_file_path": "token.json",
                       "file_contents": '{"token":"abc"}'}}
    assert supports_deterministic_cpp_main(
        '#include <iostream>\nint main(){std::string p; std::getline(std::cin,p);}',
        _entry("stdin"), [case], "cpp")


def test_fixed_harness_satisfies_reusable_contract():
    harness = deterministic_cpp_main_harness()
    errors = validate_reusable_harness(
        harness, {"input": "4"}, language="cpp", execution_mode="client",
        entrypoint=_entry("stdin"), candidate_source="int main(){return 0;}")
    assert errors == []


@pytest.mark.parametrize("language,compiler,ext,source,flags", [
    ("cpp", "g++", "cpp", "#include <iostream>\nint main(){ int x=0; std::cin >> x; std::cout << x*2; }\n", "-std=c++20"),
    ("c", "gcc", "c", "#include <stdio.h>\nint main(void){ int x=0; scanf(\"%d\", &x); printf(\"%d\", x*2); return 0; }\n", "-std=c11"),
])
def test_fixed_harness_runs_trace_and_clean_pass_with_same_input(
        tmp_path, language, compiler, ext, source, flags):
    if not shutil.which(compiler):
        pytest.skip(f"{compiler} unavailable")
    (tmp_path / f"candidate_code.{ext}").write_text(source)
    (tmp_path / f"instrumented_code.{ext}").write_text(source)
    (tmp_path / "entrypoint.json").write_text('{"input_delivery":"stdin","parses_json":false}')
    (tmp_path / "test_case.json").write_text('{"input":"7"}')
    (tmp_path / "input.dat").write_text("7")
    (tmp_path / "build_flags.txt").write_text(f"{flags} -w -pthread -lm\n")
    (tmp_path / "build_trace.sh").write_text(
        f"#!/bin/sh\n{compiler} $(cat build_flags.txt) instrumented_code.{ext} -o trace_exec\n")
    (tmp_path / "build_clean.sh").write_text(
        f"#!/bin/sh\n{compiler} $(cat build_flags.txt) candidate_code.{ext} -o a.out\n")
    harness_path = tmp_path / "harness.py"
    harness_path.write_text(deterministic_cpp_main_harness(language))
    result = subprocess.run([sys.executable, str(harness_path)], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "14"


def test_fixed_harness_sends_materialized_fixture_path_to_main(tmp_path):
    if not shutil.which("g++"):
        pytest.skip("g++ unavailable")
    source = '''#include <fstream>
#include <iostream>
#include <string>
int main(){ std::string path; std::getline(std::cin, path); std::ifstream f(path); std::string value; std::getline(f, value); std::cout << value; }
'''
    (tmp_path / "candidate_code.cpp").write_text(source)
    (tmp_path / "instrumented_code.cpp").write_text(source)
    (tmp_path / "entrypoint.json").write_text(
        '{"input_delivery":"stdin","parses_json":false}')
    (tmp_path / "test_case.json").write_text(
        '{"input":{"token_file_path":"token.json","file_contents":"secret"}}')
    (tmp_path / "input.dat").write_text("token.json")
    (tmp_path / "token.json").write_text("secret")
    (tmp_path / "build_flags.txt").write_text("-std=c++20 -w\n")
    (tmp_path / "build_trace.sh").write_text(
        "#!/bin/sh\ng++ $(cat build_flags.txt) instrumented_code.cpp -o trace_exec\n")
    (tmp_path / "build_clean.sh").write_text(
        "#!/bin/sh\ng++ $(cat build_flags.txt) candidate_code.cpp -o a.out\n")
    (tmp_path / "harness.py").write_text(deterministic_cpp_main_harness())
    result = subprocess.run([sys.executable, "harness.py"], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "secret"
