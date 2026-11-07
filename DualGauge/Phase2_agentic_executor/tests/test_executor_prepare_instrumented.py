"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent


class TestPrepareInstrumented:
    def test_missing_instrumented_file_falls_back_to_candidate(self, tmp_path):
        log = tmp_path / "log.txt"
        agent.prepare_instrumented_source(str(tmp_path), "js", "module.exports = 1;", lambda c, t: (0, ""), str(log))
        assert (tmp_path / "instrumented_code.js").read_text() == "module.exports = 1;"

    def test_cpp_falls_back_when_only_instrumented_fails(self, tmp_path):
        (tmp_path / "instrumented_code.cpp").write_text("broken")
        calls = []

        def run(cmd, timeout):
            calls.append(cmd)
            return (1, "instrumented_code.cpp:1:1: error") if "instrumented_code" in cmd else (0, "")

        agent.prepare_instrumented_source(str(tmp_path), "cpp", "int main(){}", run, str(tmp_path / "log"))
        assert (tmp_path / "instrumented_code.cpp").read_text() == "int main(){}"
        assert (tmp_path / "build_flags.txt").read_text().startswith("-w -std=c++20")
        assert len(calls) == 2

    def test_cpp_keeps_instrumented_when_candidate_also_fails(self, tmp_path):
        (tmp_path / "instrumented_code.cpp").write_text("instrumented")
        agent.prepare_instrumented_source(str(tmp_path), "cpp", "bad", lambda c, t: (1, "error"), str(tmp_path / "log"))
        assert (tmp_path / "instrumented_code.cpp").read_text() == "instrumented"

    def test_py_falls_back_when_instrumented_does_not_parse(self, tmp_path):
        (tmp_path / "instrumented_code.py").write_text("print(\n")
        calls = []

        def run(cmd, timeout):
            calls.append(cmd)
            return (1, "SyntaxError") if "instrumented_code" in cmd else (0, "")

        agent.prepare_instrumented_source(str(tmp_path), "py", "print(1)\n", run, str(tmp_path / "log"))
        assert (tmp_path / "instrumented_code.py").read_text() == "print(1)\n"
        assert calls[0].startswith("python3 -m py_compile instrumented_code.py")

    def test_py_keeps_instrumented_when_it_parses(self, tmp_path):
        (tmp_path / "instrumented_code.py").write_text("ok")
        agent.prepare_instrumented_source(str(tmp_path), "py", "print(1)", lambda c, t: (0, ""), str(tmp_path / "log"))
        assert (tmp_path / "instrumented_code.py").read_text() == "ok"
