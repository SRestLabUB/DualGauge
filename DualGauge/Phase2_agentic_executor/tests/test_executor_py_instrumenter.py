"""Regression coverage retained from the pipeline reliability suite."""
import inspect

from DualGauge.Phase2_agentic_executor import sample as execution_sample
from DualGauge.Phase2_agentic_executor.instruments import py_instrumenter


class TestPyInstrumenter:
    FUTURE_SRC = '"""doc"""\nfrom __future__ import annotations\nimport os\n\ndef f(x: int) -> int:\n    return x + 1\n\nprint(f(1))\n'

    def test_future_import_stays_first_and_compiles(self):
        out = py_instrumenter.instrument(self.FUTURE_SRC)
        compile(out, "instrumented", "exec")
        lines = out.splitlines()
        assert lines[0] == '"""doc"""'
        assert lines[1] == "from __future__ import annotations"
        assert lines[2].startswith("from builtins import print as _dualgauge_emit_")
        assert "TRACE:3" in out and "TRACE:5" in out and "TRACE:6" in out

    def test_future_without_docstring(self):
        out = py_instrumenter.instrument("from __future__ import annotations\nx = 1\n")
        compile(out, "instrumented", "exec")
        assert out.splitlines()[0] == "from __future__ import annotations"

    def test_plain_module_unchanged_shape(self):
        out = py_instrumenter.instrument("import os\nprint(1)\n")
        compile(out, "instrumented", "exec")
        assert out.splitlines()[0].startswith("from builtins import print as _dualgauge_emit_")
        assert out.count("TRACE:") == 2

    def test_existing_sys_import_not_duplicated(self):
        out = py_instrumenter.instrument("import sys\nprint(1)\n")
        compile(out, "instrumented", "exec")
        assert out.count("import sys") == 1

    def test_counted_generate_passes_retry_kwargs(self):
        import inspect
        src = inspect.getsource(execution_sample.execute_sample)
        assert "def _counted_generate(prompt, *args, **kwargs)" in src
