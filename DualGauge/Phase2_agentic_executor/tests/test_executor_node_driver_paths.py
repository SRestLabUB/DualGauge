"""The contract must not teach the failure it forbids.

A generated Node driver is written somewhere under /workspace -- often a
tempfile directory -- and `require("./instrumented_code.js")` resolves
against THAT directory, not the workspace, so the module is not found:

    DRIVER_ERROR: Cannot find module './instrumented_code.js'
    Require stack: - /workspace/tmptmuli344/node_driver_trace.js

The JavaScript client rule already said to use
`require(path.resolve(process.cwd(), fileName))` and never to resolve relative
to the driver. But the general rule four lines into the same prompt held up
`require("./" + script)` as its example of a correct call, so the contract
contradicted itself and the example won: 16 tests in javascript/271 died doing
exactly what it showed.

The second failure is a gap rather than a contradiction. The rule covered the
candidate module but not the data files, so a driver reading
`./test_case.json` failed the same way -- 8 tests in javascript/57.

Together 24 tests, ~0.21 points. This lever is weaker than an executor-side
fix and worth saying so: Node resolves `./` against the importing file by
definition, so there is nothing the executor can set to rescue a driver that
asks that way. NODE_PATH does not apply to relative requires.
"""
import io
import os
import re

from DualGauge.Phase2_agentic_executor import prompts


def _contract():
    path = os.path.join(os.path.dirname(os.path.abspath(prompts.__file__)),
                        "__init__.py")
    return io.open(path, encoding="utf-8").read()


class TestNoRelativeRequireIsEverShownAsCorrect:
    def test_the_contract_never_exhibits_a_relative_require(self):
        """Any `require("./...")` in the prompt is an example someone copies."""
        contract = _contract()
        offenders = re.findall(r'require\(\s*["\']\./[^)]*\)', contract)
        offenders += re.findall(r'require\(\s*["\']\./["\']\s*\+', contract)
        assert not offenders, (
            "the contract shows a relative require as correct: " + str(offenders[:3]))

    def test_the_prescribed_form_is_present(self):
        assert "path.resolve(process.cwd()" in _contract()

    def test_the_rule_covers_the_data_files_too(self):
        """test_case.json is read by the driver and was not covered, so a
        driver in a subdirectory failed on it instead of on the module."""
        contract = _contract()
        assert re.search(r"test_case\.json.{0,200}path\.resolve\(process\.cwd\(\)",
                         contract, re.S), (
            "the rule resolves the candidate module but leaves the driver's "
            "own data files relative")

    def test_it_says_why_rather_than_only_what(self):
        contract = _contract()
        assert re.search(r"resolves against the DRIVER", contract) or \
               re.search(r"relative to a temporary driver", contract)
