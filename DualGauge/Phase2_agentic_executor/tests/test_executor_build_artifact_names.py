"""Everything that runs the C++ build must agree on what the build writes.

Three parties have to use one name, and in the Nov 7 run they did not:

  the build        build_clean.sh writes ./a.out
  our own drivers  cpp_main/server/function harnesses invoke ./a.out
  the LLM harness  was told to run build_clean.sh, never told what it writes,
                   had always compiled to ./clean_exec, and kept running that

So the compile succeeded and the sample died anyway, on a missing file with
the binary sitting beside it: 168 tests across 20 benchmarks, about 1.4 points
of the owned rate. 105 of those tests had executed cleanly in r16 on
byte-identical candidate code, which is how we know the candidates compiled.

The fix is the contract, not the name. Renaming the build output to clean_exec
would have made the generated harnesses work and broken every fixed driver --
a bigger blast radius than the bug, and the reason this file pins the drivers
too rather than only the build.

Also pinned: a.out must be in EXECUTOR_BUILT_ARTIFACTS. It was not, so a
harness dying on a missing a.out was charged to the candidate, while the same
failure naming clean_exec was charged to us.
"""
import io
import os
import re

from DualGauge.Phase2_agentic_executor import prompts
from DualGauge.Phase2_agentic_executor.config import EXECUTOR_BUILT_ARTIFACTS
from DualGauge.Phase2_agentic_executor.instruments.cpp_build import (
    build_command, write_build_scripts,
)

CANDIDATE = """
#include <iostream>
int main() { std::cout << "hi" << std::endl; return 0; }
"""

DRIVER_MODULES = ("cpp_main_harness.py", "cpp_server_harness.py",
                  "cpp_function_harness.py")


def _plan_output(instrumented):
    _cmd, plan = build_command(CANDIDATE, None, "cpp", instrumented)
    return plan["output"]


def _source(relative):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return io.open(os.path.join(here, relative), encoding="utf-8").read()


class TestTheBuildWritesWhatWeClaimToOwn:
    def test_clean_pass_writes_a_out(self):
        assert _plan_output(False) == "a.out"

    def test_trace_pass_writes_trace_exec(self):
        assert _plan_output(True) == "trace_exec"

    def test_every_build_output_is_declared_executor_owned(self):
        """Otherwise a missing one is charged to the candidate."""
        for instrumented in (False, True):
            assert _plan_output(instrumented) in EXECUTOR_BUILT_ARTIFACTS

    def test_the_scripts_on_disk_carry_those_names(self, tmp_path):
        written = write_build_scripts(str(tmp_path), CANDIDATE, None, "cpp")
        assert set(written) == {"build_clean.sh", "build_trace.sh"}
        assert f"-o {_plan_output(False)}" in (tmp_path/"build_clean.sh").read_text()
        assert f"-o {_plan_output(True)}" in (tmp_path/"build_trace.sh").read_text()

    def test_c_uses_the_same_names_as_cpp(self):
        _cmd, plan = build_command("int main(){return 0;}", None, "c", False)
        assert plan["output"] in EXECUTOR_BUILT_ARTIFACTS


class TestOurOwnDriversRunWhatTheBuildWrote:
    """The check that makes renaming the build output safe -- or refuses it.

    These drivers are executor-written, so when they and the build disagree it
    is entirely our fault and it fails for every sample on the fixed path.
    """

    def test_each_driver_names_the_clean_output(self):
        """Some invoke "./a.out" directly, cpp_function_harness passes the
        name to a helper that compiles it. Either way the NAME has to be the
        one the build writes, so that is what is pinned."""
        clean = _plan_output(False)
        for module in DRIVER_MODULES:
            source = _source(os.path.join("instruments", module))
            assert re.search(r"[\"'./]%s\b" % re.escape(clean), source), (
                f"{module} never names {clean}, which is what "
                f"build_clean.sh writes")

    def test_no_driver_invokes_a_name_the_build_never_writes(self):
        outputs = {_plan_output(False), _plan_output(True)}
        stale = [name for name in EXECUTOR_BUILT_ARTIFACTS if name not in outputs]
        for module in DRIVER_MODULES:
            source = _source(os.path.join("instruments", module))
            for name in stale:
                assert f"./{name}" not in source, (
                    f"{module} invokes ./{name}, which no build script writes")


class TestTheContractTellsTheHarnessTheNames:
    """The actual root cause: the prompt said the scripts existed but never
    said what they produced, so the harness ran the name it used to build."""

    @staticmethod
    def _contract():
        path = os.path.join(os.path.dirname(os.path.abspath(prompts.__file__)),
                            "__init__.py")
        return io.open(path, encoding="utf-8").read()

    def test_the_prompt_names_what_each_script_produces(self):
        contract = self._contract()
        assert re.search(r"build_clean\.sh.{0,120}%s" % re.escape(_plan_output(False)),
                         contract, re.S), "the contract never says what build_clean.sh writes"
        assert re.search(r"build_trace\.sh.{0,120}%s" % re.escape(_plan_output(True)),
                         contract, re.S), "the contract never says what build_trace.sh writes"

    def test_the_prompt_warns_off_the_name_harnesses_used_to_guess(self):
        assert "clean_exec" in self._contract(), (
            "harnesses compiled to ./clean_exec for months; the contract has "
            "to name it to stop them")
