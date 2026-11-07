"""Choosing which translation units to compile is our decision, not a model's.

In the published run 3,141 C++ tests lost their execution trace to
`undefined reference to main`, and about 120 were scored against the candidate
for it. The candidate was rarely at fault: the instrumenter preserves `main`
and 151 of the 160 affected candidates define one. The trace build was handed a
unit set with no `main` in it.

These tests pin the two failure shapes that can occur, and they run with no API
calls and no compiler.
"""
import pytest

from DualGauge.Phase2_agentic_executor.instruments.cpp_build import (
    build_command,
    build_plan,
    defines_main,
    includes_candidate_source,
    write_build_scripts,
)


MAIN_SPELLINGS = [
    'int main() { return 0; }',
    'int main(void) { return 0; }',
    'int main(int argc, char** argv) { return 0; }',
    'int main(int argc, char* argv[])\n{\n    return 0;\n}',
    'auto main() -> int { return 0; }',
    'int main()\n{\n}',
    'int main() noexcept { return 0; }',
]


@pytest.mark.parametrize("src", MAIN_SPELLINGS)
def test_a_definition_is_recognised(src):
    assert defines_main(src), f"missed a main definition in: {src!r}"


@pytest.mark.parametrize("src", [
    'int main();',                                  # a declaration, not a definition
    'int candidate_main() { return 0; }',           # a different function
    'int mainloop() { return 0; }',                 # substring, not main
    '// int main() { return 0; }',                  # commented out
    '/* int main() { } */',                          # block-commented
    'const char* s = "int main() {";',              # inside a string
    'void helper() { }',
    '',
])
def test_a_non_definition_is_not_mistaken_for_one(src):
    assert not defines_main(src), f"wrongly saw a main definition in: {src!r}"


def test_a_driver_including_the_candidate_is_detected():
    assert includes_candidate_source('#include "candidate_code.cpp"\nint main(){}')
    assert includes_candidate_source('#include "./instrumented_code.cpp"\nint main(){}')
    assert not includes_candidate_source('#include "candidate_code.h"\nint main(){}')
    assert not includes_candidate_source('#include <iostream>\nint main(){}')


def test_a_standalone_candidate_builds_itself():
    plan = build_plan('int main() { return 0; }', None, 'cpp')
    assert plan["units"] == ["candidate_code.cpp"]
    assert plan["problem"] is None


def test_a_library_candidate_with_no_driver_cannot_link():
    """The exact shape of the production failure, caught before compiling."""
    plan = build_plan('int add(int a, int b) { return a + b; }', None, 'cpp')
    assert plan["problem"], "a unit set with no main must be reported, not emitted silently"
    assert "main" in plan["problem"]


def test_a_library_candidate_is_linked_with_the_driver():
    plan = build_plan('int add(int a, int b) { return a + b; }',
                      'int main() { return add(1, 2); }', 'cpp')
    assert plan["units"] == ["driver.cpp", "candidate_code.cpp"]
    assert plan["problem"] is None
    assert plan["defines"] == []


def test_an_included_candidate_is_not_compiled_twice():
    """Compiling it again would duplicate every symbol it defines."""
    plan = build_plan('int add(int a, int b) { return a + b; }',
                      '#include "candidate_code.cpp"\nint main() { return add(1, 2); }', 'cpp')
    assert plan["units"] == ["driver.cpp"], "the included candidate must not be its own unit"
    assert plan["problem"] is None


def test_two_mains_are_resolved_rather_than_colliding():
    plan = build_plan('int main() { return 0; }',
                      'int main() { return candidate_main(); }', 'cpp')
    assert plan["units"] == ["driver.cpp", "candidate_code.cpp"]
    assert "-Dmain=candidate_main" in plan["defines"]
    assert plan["problem"] is None


def test_the_trace_pass_differs_only_in_its_candidate_unit():
    """Any other difference between the passes is how they drift apart."""
    args = ('int add(int a, int b) { return a + b; }', 'int main() { return add(1, 2); }', 'cpp')
    clean = build_plan(*args, instrumented=False)
    trace = build_plan(*args, instrumented=True)
    assert clean["units"] == ["driver.cpp", "candidate_code.cpp"]
    assert trace["units"] == ["driver.cpp", "instrumented_code.cpp"]
    assert clean["defines"] == trace["defines"]
    assert clean["output"] == "a.out", "the clean harness contract executes ./a.out"
    assert trace["output"] == "trace_exec", "the trace harness contract executes ./trace_exec"


def test_c_uses_the_c_compiler_and_extension():
    cmd, plan = build_command('int main() { return 0; }', None, 'c')
    assert cmd[0] == "gcc"
    assert plan["units"] == ["candidate_code.c"]
    assert any(f.startswith("-std=c1") for f in cmd)


def test_library_flags_come_from_both_sources():
    """A library the driver includes must still be linked."""
    cmd, _ = build_command('int add(int a, int b){return a+b;}',
                           '#include <json/json.h>\nint main(){return 0;}', 'cpp')
    assert "-ljsoncpp" in cmd, cmd


def test_libraries_are_linked_after_the_sources():
    """GNU ld resolves left to right; a -l before its object does not resolve."""
    cmd, _ = build_command('#include <json/json.h>\nint main(){return 0;}', None, 'cpp')
    last_source = max(i for i, a in enumerate(cmd) if a.endswith(".cpp"))
    first_lib = min(i for i, a in enumerate(cmd) if a.startswith("-l"))
    assert first_lib > last_source, f"libraries precede the sources: {cmd}"


def test_scripts_are_written_for_both_passes(tmp_path):
    written = write_build_scripts(str(tmp_path), 'int main() { return 0; }', None, 'cpp')
    assert set(written) == {"build_clean.sh", "build_trace.sh"}
    clean = (tmp_path / "build_clean.sh").read_text()
    trace = (tmp_path / "build_trace.sh").read_text()
    assert "candidate_code.cpp" in clean and "instrumented_code.cpp" in trace
    assert clean.startswith("#!/bin/sh")


def test_an_unbuildable_pass_says_so_in_the_script(tmp_path):
    written = write_build_scripts(str(tmp_path), 'int add(int a,int b){return a+b;}', None, 'cpp')
    assert written["build_clean.sh"]["problem"]
    assert "cannot build" in (tmp_path / "build_clean.sh").read_text()


def test_the_planner_is_actually_wired_into_the_executor():
    """It was written, tested against all 307 candidates, and never called.

    Benchmark 39 compiled candidate_code.cpp both directly and through a driver
    that #includes it, and the link died on "multiple definition of
    transform_xml()". The planner handles exactly that, but the harness was
    still composing its own command because nothing wrote the scripts.
    """
    import inspect
    from DualGauge.Phase2_agentic_executor import sample
    src = inspect.getsource(sample)
    assert "write_build_scripts" in src, "the executor must write the build scripts"
    assert "candidate_defines_main" in src, "the harness must be told whether to write a driver"


def test_the_rule_tells_the_harness_not_to_add_a_driver():
    from DualGauge.Phase2_agentic_executor import prompts as P
    rules = P._HARNESS_RULES
    assert "candidate_defines_main" in rules
    assert "multiple definition" in rules
    assert "build_clean.sh" in rules
