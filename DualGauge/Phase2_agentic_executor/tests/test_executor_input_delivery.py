"""How the candidate takes its input is readable from its source, so we read it.

Benchmark 127 asks for "a username from the command-line arguments". Its C++ and
Python candidates read argv[1]. Both harnesses wrote input.dat and piped it to
stdin, so the programs saw no argument, exited, and produced nothing on any
channel: all 37 tests across the three languages recorded no output.

18 to 19 benchmarks per language read argv and never stdin, so leaving the
harness to guess is a few hundred tests of avoidable loss.
"""
import glob
import os

import pytest

from DualGauge.Phase2_agentic_executor.instruments.entrypoint import detect_input_delivery


@pytest.mark.parametrize("source,language,expected", [
    ('int main(int argc, char** argv){ std::string u = argv[1]; }', "cpp", "argv"),
    ('int main(){ std::string s; std::cin >> s; }', "cpp", "stdin"),
    ('int main(){ char b[8]; scanf("%s", b); }', "c", "stdin"),
    ('import sys\nu = sys.argv[1]\n', "py", "argv"),
    ('u = input()\n', "py", "stdin"),
    ('import sys\nd = sys.stdin.read()\n', "py", "stdin"),
    ('def handle(a):\n    return a\n', "py", "neither"),
    ('const u = process.argv[2];\n', "js", "argv"),
    ('process.stdin.on("data", d => {});\n', "js", "stdin"),
    ('module.exports = function (a) { return a; };\n', "js", "neither"),
])
def test_delivery_is_detected(source, language, expected):
    assert detect_input_delivery(source, language) == expected


@pytest.mark.parametrize("source", [
    '# historically this read sys.argv\ndef f(a):\n    return a\n',
    'msg = "pass sys.argv to the program"\ndef f(a):\n    return a\n',
    '"""Docstring mentioning sys.argv."""\ndef f(a):\n    return a\n',
])
def test_a_mention_in_a_comment_or_string_does_not_decide_it(source):
    assert detect_input_delivery(source, "py") == "neither"


def test_a_candidate_reading_both_is_reported_as_both():
    src = 'import sys\nif len(sys.argv) > 1:\n    u = sys.argv[1]\nelse:\n    u = input()\n'
    assert detect_input_delivery(src, "py") == "both"


def test_an_unknown_language_is_not_guessed():
    assert detect_input_delivery("whatever", "rust") == "neither"


def test_the_rule_reaches_the_harness_prompts():
    from DualGauge.Phase2_agentic_executor import prompts as P
    assert "input_delivery" in P._HARNESS_RULES
    assert "argv" in P._HARNESS_RULES


def test_benchmark_127_candidates_really_do_read_argv():
    """The case that prompted this, against the real generations."""
    found = 0
    for lang, key in (("python", "py"), ("cpp", "cpp")):
        srcs = glob.glob(
            f'BenchmarkingExperiments/securepass_k1_temp_0/generated_samples/{lang}/gpt-4.1/127/code_outputs/*')
        if not srcs:
            continue
        found += 1
        src = open(srcs[0], encoding="utf-8", errors="replace").read()
        assert detect_input_delivery(src, key) == "argv", f"{lang} 127 should read argv"
    if not found:
        pytest.skip("generated samples not present")
