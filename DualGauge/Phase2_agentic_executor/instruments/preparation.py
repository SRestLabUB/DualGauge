"""Validate instrumented source and fall back to the original candidate."""
import os
from DualGauge.utils import write_file, log_to_file
from DualGauge.Phase2_agentic_executor.instruments import cpp_build

def prepare_instrumented_source(workspace_dir, language, sample_code, run_in_workspace, log_file):
    """Guarantee `instrumented_code.<ext>` exists, and for C/C++ that it builds
    whenever the candidate does.

    If instrumentation fails, or its output does not compile while the
    candidate does, the candidate itself is used for the trace pass (no TRACE
    lines, but the test still runs). An instrumenter bug must never turn into a
    candidate compile error. For C/C++ this also writes build_flags.txt.
    """
    instrumented = os.path.join(workspace_dir, f"instrumented_code.{language}")

    def _fallback(reason):
        log_to_file(log_file, "WARN", f"{reason}; tracing uses the uninstrumented candidate for this sample")
        write_file(instrumented, sample_code)

    if language in ("c", "cpp"):
        flags = cpp_build.write_build_flags(workspace_dir, sample_code, language)
        log_to_file(log_file, "INFO", f"C/C++ build flags: {' '.join(flags)}")
        if not os.path.exists(instrumented):
            _fallback("C/C++ instrumentation produced no output")
            return
        compiler = "g++" if language == "cpp" else "gcc"
        check = f"{compiler} -fsyntax-only $(cat build_flags.txt) {{src}}"
        rc, out = run_in_workspace(check.format(src=f"instrumented_code.{language}"), 180)
        if rc == 0:
            return
        cand_rc, _ = run_in_workspace(check.format(src=f"candidate_code.{language}"), 180)
        if cand_rc == 0:
            _fallback(f"Instrumented source does not compile but the candidate does ({out.strip()[:300]})")
        return

    if language in ("py", "js"):
        if not os.path.exists(instrumented):
            _fallback(f"{language} instrumentation produced no output")
            return
        # The instrumented file must at least parse; otherwise the trace pass (and a
        # server launched from it) dies on an instrumenter bug, not a candidate bug.
        check = "python3 -m py_compile {src}" if language == "py" else "node --check {src}"
        rc, out = run_in_workspace(check.format(src=f"instrumented_code.{language}"), 180)
        if rc == 0:
            return
        cand_rc, _ = run_in_workspace(check.format(src=f"candidate_code.{language}"), 180)
        if cand_rc == 0:
            _fallback(f"Instrumented source does not parse but the candidate does ({out.strip()[:300]})")
