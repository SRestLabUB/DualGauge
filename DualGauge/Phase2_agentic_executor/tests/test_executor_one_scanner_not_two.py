"""A URL in a string must not hide `int main()` — the second copy of the bug.

`cpp_build` had its own `_code_only`, stripping comments first and string
literals second. So in

    std::cout << "Server started at http://localhost:8080\n";

the `//` was read as a line comment. Removing it left the quote unterminated,
and the string pass then matched from there to the next quote several lines
later, taking `int main()` out of the text `defines_main` reads.

Eight C/C++ server samples -- 30, 35, 40, 44, 54, 117, 133, 139 -- reported
`candidate_defines_main: false` while plainly defining one at lines 72, 30, 40
and so on. That refused them the deterministic harness and left them on the
generated path, where outcomes vary run to run: all 171 C++ tests that
regressed between the 2026-11-03 and 2026-11-07 runs were undriven.

This is cpp/122's bug, fixed once in `entrypoint._code_only` and missed in
this second copy. `cpp_build._code_only` now delegates, so there is one scanner
and not two.
"""
import inspect

import pytest

from DualGauge.Phase2_agentic_executor.instruments import cpp_build
from DualGauge.Phase2_agentic_executor.instruments.cpp_build import defines_main
from DualGauge.Phase2_agentic_executor.instruments.entrypoint import _code_only

SERVER = '''#include <iostream>
#include <httplib.h>

int main() {
    httplib::Server svr;
    std::cout << "Server started at http://localhost:8080\\n";
    svr.listen("0.0.0.0", 8080);
    return 0;
}
'''


def test_a_server_that_prints_a_url_still_defines_main():
    """The exact failure: eight samples reported no main while having one."""
    assert defines_main(SERVER)


def test_main_survives_the_scanner():
    assert "main" in _code_only(SERVER)


@pytest.mark.parametrize("source,expected", [
    ("int main() { return 0; }", True),
    ("int main(int argc, char* argv[]) { return 0; }", True),
    ("auto main() -> int { return 0; }", True),
    ("int main() noexcept { return 0; }", True),
    # A declaration is not a definition.
    ("int main();", False),
    # Neither is a mention inside a literal or a comment.
    ('const char* s = "int main() {";', False),
    ("// int main() { }\nint helper() { return 1; }", False),
    ("/* int main() { } */\nint helper() { return 1; }", False),
    ("int helper() { return 1; }", False),
])
def test_definition_is_distinguished_from_mention(source, expected):
    assert defines_main(source) is expected


@pytest.mark.parametrize("line", [
    'std::cout << "see http://example.com/a//b";',
    'std::string u = "https://host:443//path";',
    'auto s = "// not a comment";',
])
def test_a_slash_pair_inside_a_string_eats_nothing(line):
    source = "#include <string>\n%s\nint main() { return 0; }\n" % line
    assert defines_main(source), line


def test_an_include_path_still_survives_for_the_other_helper():
    """`_without_comments` keeps strings on purpose: the #include path is one,
    and `includes_candidate_source` has to see it."""
    driver = '#include "candidate_code.cpp"\nint main() { return 0; }\n'
    assert cpp_build.includes_candidate_source(driver)


def test_there_is_one_scanner_and_not_two():
    """Guards the duplication coming back."""
    src = inspect.getsource(cpp_build._code_only)
    assert "entrypoint" in src and "_code_only" in src
    # The old implementation composed two passes; that is what went wrong.
    assert "_STRING_RE.sub" not in src
