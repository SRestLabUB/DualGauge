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


# --- per-case driver selection -------------------------------------------------
#
# The gate used to be all-or-nothing per sample: one refusable test sent every
# test of the sample to a generated harness. These check that the sample-level
# answer is unchanged and that the per-case answer is now available.

from DualGauge.Phase2_agentic_executor.instruments.cpp_main_harness import (
    cpp_main_case_supported,
    supported_cpp_main_cases,
    supports_deterministic_cpp_main_entry,
)

_TOKEN_READER = '''#include <iostream>
int main() { std::string s; std::cin >> s; std::cout << s; }
'''
_LINE_READER = '''#include <iostream>
int main() { std::string s; std::getline(std::cin, s); std::cout << s; }
'''
_STDIN_ENTRY = {"candidate_defines_main": True, "input_delivery": "stdin",
                "parses_json": False}


def test_a_fully_supported_sample_is_unchanged_and_every_index_is_returned():
    cases = [{"input": "alpha"}, {"input": 42}, {"input": None}]
    assert supports_deterministic_cpp_main(_TOKEN_READER, _STDIN_ENTRY, cases)
    assert supported_cpp_main_cases(_TOKEN_READER, _STDIN_ENTRY, cases) == {0, 1, 2}


def test_one_refused_case_no_longer_costs_the_whole_sample():
    # The shape behind 112 samples and 310 owned tests: a multi-field dict
    # handed to a candidate that parses no JSON has no unambiguous encoding,
    # but the sample's other tests are scalars the driver handles.
    cases = [{"input": "alpha"},
             {"input": {"data": "Hello World", "key": "1234567890123456"}},
             {"input": 7}]
    # The sample-level verdict is deliberately untouched.
    assert not supports_deterministic_cpp_main(_TOKEN_READER, _STDIN_ENTRY, cases)
    # ... while the drivable tests are now identifiable.
    assert supported_cpp_main_cases(_TOKEN_READER, _STDIN_ENTRY, cases) == {0, 2}


def test_a_candidate_that_parses_json_takes_the_dict_whole():
    entry = dict(_STDIN_ENTRY, parses_json=True)
    cases = [{"input": {"host": "example.com", "port": 443}}]
    assert supported_cpp_main_cases(_TOKEN_READER, entry, cases) == {0}
    assert supports_deterministic_cpp_main(_TOKEN_READER, entry, cases)


def test_whitespace_needs_a_line_reader():
    case = {"input": "Hello World"}
    assert not cpp_main_case_supported(case, _STDIN_ENTRY, _TOKEN_READER)
    assert cpp_main_case_supported(case, _STDIN_ENTRY, _LINE_READER)


def test_an_undrivable_candidate_yields_no_cases_at_all():
    # Without a main() there is nothing for this driver to run, so the
    # per-case set must be empty rather than "every scalar test".
    no_main = {"candidate_defines_main": False, "input_delivery": "stdin",
               "parses_json": False}
    assert not supports_deterministic_cpp_main_entry(no_main)
    assert supported_cpp_main_cases(_TOKEN_READER, no_main,
                                    [{"input": "alpha"}]) == set()
    assert supported_cpp_main_cases(_TOKEN_READER, _STDIN_ENTRY, [],
                                    language="py") == set()


def test_a_missing_fixture_refuses_only_its_own_case():
    cases = [{"input_file_path": "there.txt"}, {"input": "alpha"},
             {"input_file_path": "missing.txt"}]
    files = {"there.txt": b"x"}
    assert supported_cpp_main_cases(_TOKEN_READER, _STDIN_ENTRY, cases,
                                    input_files=files) == {0, 1}
