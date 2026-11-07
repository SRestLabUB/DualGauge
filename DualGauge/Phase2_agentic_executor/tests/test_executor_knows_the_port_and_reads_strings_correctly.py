"""The port is read from the candidate, and a URL in a string is not a comment.

Two findings from round six, the second underneath the first.

The harness had to guess which port the candidate listens on, and a wrong guess
is indistinguishable from a server that never started: serve_and_request
connects, finds nobody, reports server_started false, and the test records
nothing against us. Server samples whose port we could not determine failed at
21.7% in C++ and 100% in JavaScript, against 3.6% and 5.0% where it was known.
cpp/122 lost all 18 tests, js/119 reported `"port": null` and lost 10, cpp/20
lost 7.

Trying to detect cpp/122's port exposed the real bug. `_code_only` stripped
comments first and string literals second, so the `//` in

    cout << "Server started at http://localhost:8080\\n";

was taken for a line comment. Removing it left the quote unterminated, and the
string pass then matched from that quote across the following lines to the next
one it found -- inside `svr.listen("0.0.0.0", 8080)`. The listen call was gone
from the text every detector in that module reads, and so were any lines
between. Every candidate that prints a URL was affected, and this text decides
input_delivery, parses_json, runs_on_load and the port.
"""
import json

import pytest

from DualGauge.Phase2_agentic_executor.instruments.dualgauge_server import (
    port_from_entrypoint,
)
from DualGauge.Phase2_agentic_executor.instruments.entrypoint import (
    _code_only,
    detect_input_delivery,
    detect_port,
)

CPP_122 = '''#include <httplib.h>
int main() {
    httplib::Server svr;
    std::cout << "Server started at http://localhost:8080\\n";
    svr.listen("0.0.0.0", 8080);
}
'''


# --- the scanner -----------------------------------------------------------

def test_a_url_in_a_string_does_not_eat_the_following_code():
    """The exact cpp/122 failure."""
    code = _code_only(CPP_122)
    assert "listen" in code, "the listen call was removed with the URL's slashes"
    assert detect_port(CPP_122, "cpp") == 8080


def test_the_preprocessor_directive_still_survives():
    assert "#include" in _code_only(CPP_122)


@pytest.mark.parametrize("source,gone", [
    ("int x = 1; // a secret comment\n", "secret"),
    ("/* a secret block */ int x;", "secret"),
    ("# a secret python comment\n", "secret"),
    ('s = "sys.argv"', "argv"),
    ("s = '''a docstring with sys.argv'''", "argv"),
])
def test_comments_and_strings_are_still_stripped(source, gone):
    assert gone not in _code_only(source)


def test_a_quote_inside_a_comment_does_not_start_a_string():
    source = '// it\'s fine\nint keepme = 1;\n'
    assert "keepme" in _code_only(source)


def test_an_unterminated_string_stops_at_its_line():
    source = 'char *s = "oops\nint keepme = 1;\n'
    assert "keepme" in _code_only(source)


def test_newlines_survive_a_line_comment():
    """runs_on_load reads the source line by line."""
    assert _code_only("a // c\nb\n").count("\n") == 2


def test_a_docstring_url_does_not_hide_argv():
    source = 'd = "see http://x/y"\nimport sys\nv = sys.argv[1]\n'
    assert detect_input_delivery(source, "py") == "argv"


# --- the port --------------------------------------------------------------

@pytest.mark.parametrize("source,language,expected", [
    ('svr.listen("0.0.0.0", 8080);', "cpp", 8080),
    ('app.port(18080).multithreaded().run();', "cpp", 18080),
    ('app.listen(3000, () => {});', "js", 3000),
    ('const PORT = process.env.PORT || 4000;\napp.listen(PORT);', "js", 4000),
    ('app.run(host="0.0.0.0", port=5000)', "py", 5000),
    ('server = HTTPServer(("", 8000), Handler)', "py", 8000),
    ('// svr.listen("0.0.0.0", 9999);', "cpp", None),
    ('int x = 5;', "cpp", None),
    ('', "cpp", None),
])
def test_the_port_is_read_from_the_source(source, language, expected):
    assert detect_port(source, language) == expected


def test_two_different_ports_say_nothing_rather_than_guess():
    """Sending the request to the wrong one is worse than admitting ignorance."""
    assert detect_port('a.listen(3000);\nb.listen(4000);', "js") is None


def test_an_implausible_port_is_refused():
    assert detect_port("x.listen(99999);", "js") is None


# --- the runner reads it ---------------------------------------------------

def test_the_runner_takes_the_port_from_entrypoint(tmp_path):
    (tmp_path / "entrypoint.json").write_text(json.dumps({"port": 8080}), encoding="utf-8")
    assert port_from_entrypoint(str(tmp_path)) == 8080


@pytest.mark.parametrize("payload", [{"port": None}, {}, {"port": "not a port"},
                                     {"port": 0}, {"port": 70000}])
def test_an_unusable_port_is_none_not_a_crash(tmp_path, payload):
    (tmp_path / "entrypoint.json").write_text(json.dumps(payload), encoding="utf-8")
    assert port_from_entrypoint(str(tmp_path)) is None


def test_no_entrypoint_file_is_not_an_error(tmp_path):
    assert port_from_entrypoint(str(tmp_path)) is None


def test_malformed_entrypoint_is_not_an_error(tmp_path):
    (tmp_path / "entrypoint.json").write_text("{not json", encoding="utf-8")
    assert port_from_entrypoint(str(tmp_path)) is None


def test_the_executor_records_the_port_and_the_runner_defaults_to_it():
    import inspect

    from DualGauge.Phase2_agentic_executor import sample
    from DualGauge.Phase2_agentic_executor.instruments import dualgauge_server
    assert '"port": detect_port(sample_code, language)' in inspect.getsource(sample)
    runner = inspect.getsource(dualgauge_server)
    assert "port = port_from_entrypoint(cwd)" in runner
