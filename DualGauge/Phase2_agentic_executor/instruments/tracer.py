import base64
import binascii
import json
import re
from DualGauge.Phase2_agentic_executor.config import _TRACE_MARKER_RE


_ENCODED_STDERR = re.compile(r"^\s*STDERR \(base64\):\s*([A-Za-z0-9+/]*={0,2})\s*$")


def parse_trace_output(raw_output, target_filename, language):
    """Parse trace output based on language.

    All languages now emit TRACE:<lineno> to stderr via static instrumentation,
    so py, c, cpp reuse the same JS TRACE: parser.
    """
    if language not in ("py", "c", "cpp", "js"):
        raise NotImplementedError(f"{language} tracing not implemented")
    # Only instrumenter markers are traces. Subprocess tracebacks, compiler
    # errors, and candidate stderr are diagnostics, not proof that the trace
    # pass ran. Callers retain marker-free text separately as trace_error.
    return compress_trace(_parse_js_trace(raw_output))


def trace_text_from_execution(stdout="", stderr=""):
    """Recover instrumenter stderr embedded by a harness in its result output.

    A few generated harnesses serialize the trace subprocess result as JSON and
    then exit nonzero before copying its stderr to trace.txt. Inspect direct
    harness streams for exact markers and structured output only in explicitly
    named trace fields; the caller still applies the strict marker parser. A
    single known ISO-like timestamp prefix is accepted for harnesses that
    logged each captured marker instead of preserving stderr verbatim.
    """
    chunks = [str(stderr or ""), str(stdout or "")]
    trace_keys = {"trace_stderr", "trace_run_stderr", "instrumented_stderr",
                  "trace_output", "trace"}

    def visit(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in trace_keys and isinstance(child, str):
                    chunks.append(child)
                else:
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for raw in (stdout, stderr):
        if not raw:
            continue
        try:
            visit(json.loads(raw))
        except (TypeError, ValueError):
            pass
    return "\n".join(chunk for chunk in chunks if chunk)


def _parse_js_trace(trace_content):
    """Parse JS trace output.

    Handles instrumented format: TRACE:<lineno>, optionally preceded by the
    harness logger's ``YYYY-MM-DD HH:MM:SS - `` prefix.
    Marker-free stderr is not a trace. In particular, do not let a syntax
    error from a generated trace driver count as collected candidate evidence.
    """
    trace_lines = []
    for line in trace_content.splitlines():
        match = _TRACE_MARKER_RE.fullmatch(line)
        if match:
            trace_lines.append(int(match.group(1)))
            continue

        # Some generated JS harnesses preserve the instrumented process's
        # stderr in a structured diagnostic instead of writing it directly to
        # trace.txt. Recover only an exact, valid base64 stderr field, then
        # accept only standalone TRACE:<line> markers from its decoded lines.
        # Driver logs, stdout, and arbitrary base64 diagnostics remain errors.
        encoded = _ENCODED_STDERR.fullmatch(line)
        if encoded:
            try:
                decoded = base64.b64decode(encoded.group(1), validate=True).decode(
                    "utf-8", errors="replace")
            except (binascii.Error, ValueError):
                continue
            for decoded_line in decoded.splitlines():
                marker = _TRACE_MARKER_RE.fullmatch(decoded_line)
                if marker:
                    trace_lines.append(int(marker.group(1)))

    return trace_lines


def compress_trace(trace_lines):
    """Remove consecutive duplicates from trace."""
    if not trace_lines:
        return ""
    
    compressed = []
    for line in trace_lines:
        if not compressed or compressed[-1] != line:
            compressed.append(line)
    
    return "->".join(str(line) for line in compressed)
