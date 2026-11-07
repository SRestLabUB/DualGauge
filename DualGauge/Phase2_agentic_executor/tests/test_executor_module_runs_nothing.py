"""A module of pure definitions does nothing when you spawn it.

`node candidate_code.js` on a file that only declares functions executes the
declarations, prints nothing and exits 0. The harness has to require it and
call the function entrypoint.json names.

Measured across round five's 100 JavaScript samples, which is why this check
exists and why it is narrow:

    definitions only, harness never names the function   20.3% of tests ours
    definitions only, harness names the function          4.3%
    runs on load,     harness never names the function    5.4%
    runs on load,     harness names the function          2.2%

131 of JavaScript's 156 failures we own sat in the first row. Two earlier checks
in this session rejected correct work, so this one fires only where the evidence
says it helps: a resolved function AND a candidate that runs nothing on load.
"""
import pytest

from DualGauge.Phase2_agentic_executor.agent import _ignores_a_module_that_runs_nothing as ignores
from DualGauge.Phase2_agentic_executor.instruments.entrypoint import runs_on_load


@pytest.mark.parametrize("source,expected", [
    ('function a(x){ return x; }\nconst b = (y) => y;\n', False),
    ('function a(){}\nmodule.exports = a;\n', False),
    ('function a(){ b(); }\nfunction b(){}\n', False),
    ('function a(){}\na();\n', True),
    ('const app = express();\napp.listen(3000);\n', True),
    ('function a(){}\nif (x) { a(); }\n', True),
    ('for (const t of tests) { run(t); }\n', True),
])
def test_top_level_execution_is_detected(source, expected):
    assert runs_on_load(source, "js") is expected


def test_other_languages_are_never_flagged():
    """Python and C/C++ are driven differently; this is a JavaScript shape."""
    assert runs_on_load('def f(): pass', "py") is True
    assert runs_on_load('int main(){}', "cpp") is True


DEFS_ONLY = {"function": "parse_part", "runs_on_load": False}


def test_a_harness_that_spawns_a_definitions_only_module_is_rejected():
    assert ignores('cmd = [node_executable, script]\n', DEFS_ONLY)


def test_naming_the_function_is_accepted():
    assert not ignores('driver = "const r = mod.parse_part(input);"\n', DEFS_ONLY)


def test_declaring_the_function_is_not_a_call():
    entry = {"function": "listDocumentCacheTags", "runs_on_load": False}
    harness = '''driver = """
function listDocumentCacheTags(config_file) { return []; }
"""
'''
    assert ignores(harness, entry)


def test_direct_entrypoint_call_is_accepted():
    entry = {"function": "listDocumentCacheTags", "runs_on_load": False}
    harness = '''driver = """
function listDocumentCacheTags(config_file) { return []; }
const result = listDocumentCacheTags(input);
"""
'''
    assert not ignores(harness, entry)


def test_python_definition_is_not_mistaken_for_a_call():
    entry = {"function": "inputInt", "runs_on_load": False}
    harness = "def inputInt():\n    return input()\n"
    assert ignores(harness, entry)


@pytest.mark.parametrize("entry", [
    {"function": "app", "runs_on_load": True},     # spawning is correct here
    {"function": None, "runs_on_load": False},     # nothing resolved to call
    {},                                            # no entrypoint data at all
    {"function": "f"},                             # runs_on_load unknown
])
def test_the_check_does_not_fire_outside_its_evidence(entry):
    assert not ignores('cmd = [node_executable, script]\n', entry)


def test_the_rule_reaches_the_prompts():
    from DualGauge.Phase2_agentic_executor import prompts as P
    assert "runs_on_load" in P._HARNESS_RULES
