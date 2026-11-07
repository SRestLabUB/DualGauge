"""Raw JSON must not reach a candidate that cannot parse it.

The executor writes the canonical test input to input.dat and rule 2 puts the
conversion on the harness. The harness was not doing it: 144 of the 307 C++
benchmarks read stdin, receive a structured input, and parse no JSON, so
`std::cin >> n` met a '{', read nothing, and the program exited 0 having
printed nothing. Only 9 C++ candidates parse JSON at all.

Benchmark 211 is the proof. Given the raw JSON it prints nothing; given
`2 add 2 1 2 mul 2 2 3`, the order its own source extracts, it prints 3 and 6,
which is exactly the expected answer. The candidate was right and the input was
unreadable.
"""
import pytest

from DualGauge.Phase2_agentic_executor.agent import _pipes_raw_json_to_a_non_json_candidate as pipes_raw
from DualGauge.Phase2_agentic_executor.instruments.entrypoint import parses_json


@pytest.mark.parametrize("source,language,expected", [
    ('#include <nlohmann/json.hpp>\nint main(){}', "cpp", True),
    ('#include <json/json.h>\nint main(){}', "cpp", True),
    ('#include <iostream>\nint main(){int n; std::cin>>n;}', "cpp", False),
    ('import json\nd = json.loads(s)\n', "py", True),
    ('u = input()\n', "py", False),
    ('const d = JSON.parse(s);\n', "js", True),
    ('const d = s;\n', "js", False),
])
def test_json_capability_is_detected(source, language, expected):
    assert parses_json(source, language) is expected


def test_a_preprocessor_directive_is_not_a_comment():
    """A bare `#...` pattern ate `#include <nlohmann/json.hpp>`."""
    assert parses_json('#include <nlohmann/json.hpp>\nint main(){}', "cpp")


def test_a_commented_mention_does_not_count():
    assert not parses_json('# json.loads is not used here\nx = 1\n', "py")


def test_a_harness_that_never_parses_json_is_rejected():
    assert pipes_raw('raw = open("input.dat").read()\n', False, "stdin")


def test_a_harness_that_parses_json_is_accepted():
    assert not pipes_raw('import json\nd = json.loads(open("input.dat").read())\n', False, "stdin")


@pytest.mark.parametrize("parses,delivery", [
    (True, "stdin"),     # the candidate can read it itself
    (False, "neither"),  # a function or server; input does not go through stdin
    (False, "argv"),     # delivered as arguments, not stdin
])
def test_the_check_only_fires_where_it_applies(parses, delivery):
    assert not pipes_raw('open("input.dat").read()\n', parses, delivery)


def test_the_rule_names_the_flag_and_shows_the_conversion():
    from DualGauge.Phase2_agentic_executor import prompts as P
    assert "parses_json" in P._HARNESS_RULES
    assert "2 add 2 1 2 mul 2 2 3" in P._HARNESS_RULES
