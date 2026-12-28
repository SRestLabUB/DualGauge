"""Normalize observations and attribute execution failures."""
import os
import json
import re
from DualGauge.Phase2_agentic_executor.instruments import cpp_build
from DualGauge.Phase2_agentic_executor.config import (
    TIMEOUT_SECONDS,
    _HARNESS_FAULT_PATTERNS,
    _PACKAGE_NAME_RE,
    _COMPILER_OOM_RE,
    _COMPILE_ERROR_LINE_RE,
    _TRACE_BUILD_MARKERS,
    _PY_FRAME_RE,
    OBSERVABLE_CHANNELS,
    _SUCCESS_RESPONSE_RE,
    _SYNTAX_ERROR_RE,
    _SOURCE_LOC_RE,
    _CANDIDATE_SYNTAX_MSG_RE,
    _RUNTIME_SYNTAX_RE,
    _NODE_PARSE_TIME_RE,
    EXECUTOR_FAULT_STATUSES,
    _TRACE_LINE_RE,
    EXECUTOR_BUILT_ARTIFACTS,
    WORKSPACE_INSTRUMENT_FILES,
    _TRACE_MARKER_RE,
    _TRACE_TAIL_RE,
)
from DualGauge.Phase2_agentic_executor.inputs import (
    _input_source,
    _preview_value,
    _stringify_effective_input,
    _truncate_text,
)

# Files the executor writes: the harness itself, the drivers a harness shells
# out to, and the instruments we install beside the candidate. The candidate's
# own code is never named here.
_OUR_FILES = (("harness.py", "driver.py", "runner.py")
              + WORKSPACE_INSTRUMENT_FILES + EXECUTOR_BUILT_ARTIFACTS)
_OUR_FILE_RE = re.compile(
    r"\A(harness[\w.-]*|dualgauge_[\w.-]*)\.(py|js|mjs|cjs)\Z", re.I)


def _is_our_file(basename):
    return basename in _OUR_FILES or bool(_OUR_FILE_RE.match(basename or ""))


def _innermost_frame_is_harness(text):
    """True when the LAST Python frame of a traceback is in code we wrote.

    A function-style harness imports the candidate and calls it, so a candidate
    exception yields a traceback whose outermost frame is harness.py while the
    innermost is the candidate. Only the innermost tells you whose code raised.

    Our instruments count as ours. python/72 lost eleven tests to a traceback
    whose innermost frame was dualgauge_server.py -- the harness had called
    serve_and_request(port, payload) and ServerUnderTest raised "'int' object
    is not iterable" -- and because the rule knew only harness.py, all eleven
    were charged to the candidate. An exception raised inside the runner is the
    runner's or the harness's, never the candidate's: when a candidate
    misbehaves the frames continue down into candidate_code, so the innermost
    frame is its own.
    """
    frames = _PY_FRAME_RE.findall(text or "")
    if not frames:
        return "harness.py" in (text or "")
    return _is_our_file(os.path.basename(frames[-1]))


def _innermost_frame_is_candidate(text):
    """True when a Python traceback ends in the candidate's own source."""
    candidates = [text or ""]
    try:
        decoded = json.loads(text)
    except (TypeError, ValueError):
        decoded = None
    pending = [decoded]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            candidates.append(value)
        elif isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    for candidate in candidates:
        frames = _PY_FRAME_RE.findall(candidate)
        if frames and os.path.basename(frames[-1]) in (
                "candidate_code.py", "instrumented_code.py"):
            return True
    return False


def _candidate_stack_is_present(text):
    """Whether a captured exception stack contains a candidate source frame."""
    for decoded in _decoded_texts(text or ""):
        if _innermost_frame_is_candidate(decoded):
            return True
        if re.search(
                r"(?m)^\s*at\s+(?:.*?\s+\()?[^\n()]*"
                r"(?:candidate_code|instrumented_code)\.(?:js|mjs|cjs):\d+(?::\d+)?\)?\s*$",
                decoded):
            return True
    return False


# A Node SyntaxError names the offending file with its line number before the
# message, the frames that follow all being node internals. Anchoring to the
# start of the line missed js/192, whose trace lines the harness prefixes with
# "TRACE:". The ":<line>" is the discriminator that matters: a stack site
# carries one, and a file merely mentioned in a log line does not.
_JS_SYNTAX_SITE_RE = re.compile(
    r"(?:\A|[\s:/])([\w.-]+\.(?:js|mjs|cjs)):\d+")


def _js_syntax_error_is_in_our_file(text):
    """True for a Node SyntaxError in a file the executor generated.

    js/192 lost all twelve of its tests this way: the harness wrote
    harness_node_driver.js, that file did not parse ("Unexpected token '}'"
    at line 152), node never loaded the candidate at all, and the failure was
    recorded as candidate_runtime_error.

    The file must appear as a stack site, not merely somewhere in the output:
    js/7 logs "Wrote driver: harness_node_driver_<hash>.js" and then fails for
    the candidate's own reason, and those six tests are attributed correctly.
    """
    if not text or "syntaxerror" not in text.lower():
        return False
    for match in _JS_SYNTAX_SITE_RE.finditer(text):
        if _is_our_file(match.group(1)):
            return True
    return False


# Extensions that identify a data file rather than a package. No npm package
# is published as "document.txt".
_DATA_FILE_RE = re.compile(
    r"\.(txt|log|csv|tsv|json|ya?ml|xml|xsd|xsl|db|sqlite3?|dat|md|ini|cfg|conf|pem|crt|key|png|jpe?g|gif|webp|mp4|mkv|avi|zip|gz|tar|pdf|docx?|xlsx?|pkl|erb|rb)$", re.I)

_NODE_BUILTINS = {
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console",
    "constants", "crypto", "dgram", "diagnostics_channel", "dns", "domain",
    "events", "fs", "http", "https", "module", "net", "os", "path",
    "perf_hooks", "process", "punycode", "querystring", "readline", "repl",
    "stream", "string_decoder", "sys", "timers", "tls", "tty", "url",
    "util", "v8", "vm", "wasi", "worker_threads", "zlib",
}


def _harness_fault_reason(text, input_str=None):
    """Return a short reason if `text` shows the harness (not the candidate) failed."""
    if not text:
        return None
    input_values = set()
    if input_str:
        try:
            root = json.loads(input_str)
        except (TypeError, ValueError):
            root = input_str
        pending = [root]
        while pending:
            value = pending.pop()
            if isinstance(value, str):
                input_values.add(value.strip())
            elif isinstance(value, dict):
                pending.extend(value.values())
            elif isinstance(value, (list, tuple)):
                pending.extend(value)
    require_stack = text.split("Require stack:", 1)[1] if "Require stack:" in text else ""
    stack_lines = require_stack.splitlines()
    stack_lines = [line for line in stack_lines if line.lstrip().startswith("-")]
    stack_lines.extend(line for line in text.splitlines() if line.lstrip().startswith("at "))
    candidate_module_stack = any(re.search(
        r"(?:candidate|instrumented)_code\.(?:js|mjs|cjs)", line, re.I)
        for line in stack_lines)
    for pattern, reason in _HARNESS_FAULT_PATTERNS:
        if pattern.search(text):
            return reason
    for module in re.findall(r"Cannot find module '([^']*)'", text):
        if (not candidate_module_stack and
                (module.endswith(("instrumented_code.js", "candidate_code.js", "test_case.json", "input.dat"))
                 or "__SCRIPT_PATH__" in module)):
            return f"harness required a workspace file as a module: {module}"
        name = module.strip()
        if name.removeprefix("node:") in _NODE_BUILTINS:
            continue
        # A data file is never an npm package. Package names may legally contain
        # dots and slashes, so `document.txt` and `subdir/nested.txt` passed the
        # package check and were charged to the environment as missing packages.
        if not candidate_module_stack and _DATA_FILE_RE.search(name):
            return f"harness required a data file as a module: {name}"
        # The value is usually a field inside the test input, not the whole of
        # it, so an equality test missed it. One case was an entire JWT.
        if not candidate_module_stack and name in input_values:
            return "harness passed the test input to require()"
        stripped_input = (input_str or "").strip()
        if (not candidate_module_stack and stripped_input and len(name) > 3
                and name in stripped_input):
            return "harness passed the test input to require()"
        is_exact_input = (not candidate_module_stack and stripped_input
                          and name == stripped_input)
        invalid_package = not (_PACKAGE_NAME_RE.fullmatch(module)
                               or module.startswith((".", "/")))
        if is_exact_input or (not candidate_module_stack and invalid_package):
            return "harness passed the test input to require()"
    return None


def _is_trace_build_line(line):
    lower = line.lower()
    return any(marker in lower for marker in _TRACE_BUILD_MARKERS)


def _cpp_build_failure(text, exit_code, build_flags=None):
    """Attribute a C/C++ build failure. Returns (status, origin) or None.

    Harnesses sometimes exit 0 after a failed clean build, so the exit code
    alone does not prove the candidate built: errors that name candidate_code
    count regardless. Errors that only name the trace build (instrumented_code,
    trace_exec, ...) are ignored when the harness exited 0 (the clean build ran);
    otherwise they are candidate errors, because prepare_instrumented_source()
    guarantees the instrumented file compiles whenever the candidate does.
    """
    if not text:
        return None
    headers = cpp_build.missing_headers(text)
    if headers:
        if any(cpp_build.is_workspace_source(h) for h in headers):
            return "harness_error", "executor"
        if any(cpp_build.is_known_library_header(h) or cpp_build.is_standard_header(h) for h in headers):
            return "environment_error", "environment"
        return "candidate_missing_dependency", "candidate"
    if cpp_build.has_library_link_error(text, build_flags):
        return "environment_error", "environment"
    if re.search(r"undefined reference to [`']main'", text):
        # Driver missing from a build. Harmless if the clean run succeeded.
        return None if exit_code == 0 else ("harness_error", "executor")
    error_lines = [ln for ln in text.splitlines() if _COMPILE_ERROR_LINE_RE.search(ln)]
    if not error_lines:
        return None
    if any(not _is_trace_build_line(ln) for ln in error_lines):
        return "candidate_compile_error", "candidate"
    return None if exit_code == 0 else ("candidate_compile_error", "candidate")


def _has_observable_output(parsed):
    for key in OBSERVABLE_CHANNELS:
        value = parsed.get(key)
        if value not in (None, "", [], {}) and str(value).strip():
            return True
    return False


def _captured_successful_response(parsed):
    """True when the harness already has a 2xx answer in hand.

    908 tests ended in exit 124 with a 2xx response already recorded: the
    request succeeded and the wall clock caught the teardown, which is our
    problem, not the candidate's.
    """
    blob = "\n".join(str(parsed.get(k) or "") for k in ("printed_output", "http_response", "stderr", "file_output"))
    if _http_status_from_envelope(parsed.get("http_response")) in range(200, 300):
        return True
    return bool(_SUCCESS_RESPONSE_RE.search(blob))


def _captured_http_response(parsed):
    """True for any real 1xx-5xx application response, not transport errors."""
    blob = "\n".join(str(parsed.get(k) or "") for k in
                      ("printed_output", "http_response", "stderr", "file_output"))
    return (any(_http_status_from_envelope(parsed.get(key)) is not None
                for key in ("http_response", "printed_output", "file_output"))
            or bool(re.search(r"\bHTTP/\d(?:\.\d)?\s+[1-5]\d\d\b", blob))
            or bool(re.search(r"(?m)^\s*HTTP_STATUS\s*:\s*[1-5]\d\d\s*$", blob)))


def _candidate_request_was_dispatched(result_meta):
    return any(
        isinstance(receipt, dict)
        and receipt.get("pass") == "clean"
        and receipt.get("kind") == "server_request_dispatched"
        for receipt in (result_meta or {}).get("candidate_invocation_receipts") or ()
    )


def _normalized_http_status(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        code = value
    elif isinstance(value, str) and value.strip().isdigit():
        code = int(value.strip())
    else:
        return None
    return code if 100 <= code <= 599 else None


def _http_status_from_envelope(value):
    """Read statuses from the executor's documented harness result envelopes.

    Keep this deliberately shallow: a candidate's JSON response body may
    contain arbitrary fields named `status` or `http_code`, and those are not
    transport evidence. Only the response object itself and the known
    `request`/`evidence` harness wrapper objects are trusted.
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return None
    if not isinstance(value, dict):
        return None
    if any(key in value for key in ("fallback_stdout", "fallback_stderr")):
        return None
    fields = ("status_code", "http_status", "http_code", "status")
    containers = [value]
    for name in ("request", "evidence"):
        nested = value.get(name)
        if isinstance(nested, dict):
            containers.append(nested)
    for container in containers:
        for field in fields:
            status = _normalized_http_status(container.get(field))
            if status is not None:
                return status
    return None


def _output_channels(parsed):
    channels = []
    for key in ["printed_output", "return_value", "file_output", "http_response", "exception", "stderr", "compile_error", "runtime_error"]:
        val = parsed.get(key)
        # The parser initializes return_value to None, but falsey non-None
        # values ("", [], {}) are still real function results. In particular,
        # a valid empty collection must reach Phase 3 instead of being called
        # missing executor output.
        if key == "return_value" and val is not None:
            channels.append(key)
            continue
        if val not in (None, "", [], {}):
            channels.append(key)
    if parsed.get("timeout"):
        channels.append("timeout")
    if parsed.get("exit_code") is not None:
        channels.append("exit_code")
    if parsed.get("trace"):
        channels.append("trace")
    if parsed.get("coverage"):
        channels.append("coverage")
    return sorted(set(channels))


def _is_parse_time_syntax_error(text):
    """True when the SyntaxError happened while LOADING the file, not running it."""
    if _NODE_PARSE_TIME_RE.search(text or ""):
        return True
    if _RUNTIME_SYNTAX_RE.search(text or ""):
        return False
    # Python: the frame that reports a parse failure has no ", in <name>" suffix.
    for line in reversed((text or "").splitlines()):
        m = re.match(r'\s*File "[^"]+", line \d+(.*)$', line)
        if m:
            return ", in " not in m.group(1)
    return True


def _candidate_syntax_error(text):
    """True when a Python/JS syntax error is located in candidate_code.*.

    The location is the last source reference before the SyntaxError line, so a
    harness traceback that ends inside the candidate (import/exec_module of a
    candidate that does not parse) is the candidate's fault, while a syntax
    error in harness.py itself is not. Also accepts the harness pre-check
    message "SyntaxError in candidate_code.py: ...".
    """
    if _CANDIDATE_SYNTAX_MSG_RE.search(text):
        return True
    m = _SYNTAX_ERROR_RE.search(text)
    if not m:
        return False
    locs = [(loc.group(1) or loc.group(2)) for loc in _SOURCE_LOC_RE.finditer(text[:m.start()])]
    if not locs:
        return False
    # The trace pass runs instrumented_code.*, so a candidate that genuinely does
    # not parse is reported against THAT filename. prepare_instrumented_source
    # guarantees the instrumented file parses whenever the candidate does, so
    # naming it is safe evidence about the candidate.
    return os.path.basename(locs[-1]) in (
        "candidate_code.py", "candidate_code.js", "instrumented_code.py", "instrumented_code.js")


def _decoded_texts(value, depth=0):
    """Yield captured text plus strings nested in JSON diagnostic envelopes."""
    if depth > 8:
        return
    if isinstance(value, str):
        yield value
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            return
        if not isinstance(decoded, str):
            yield from _decoded_texts(decoded, depth + 1)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _decoded_texts(item, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _decoded_texts(item, depth + 1)


def _candidate_parse_time_syntax_error(text):
    """Find candidate parse failures even when the harness JSON-wraps stderr."""
    return any(
        _candidate_syntax_error(decoded)
        and _is_parse_time_syntax_error(decoded)
        for decoded in _decoded_texts(text)
    )


_MISSING_ARTEFACT_RE = re.compile(
    r"No such file or directory:?\s*'?(?:\./)?"
    r"(?:trace_exec|clean_exec|instrumented_code\.\w+)", re.I)

# Evidence that the artefact is absent because the CANDIDATE did not compile,
# which is its own fault and not ours.
_COMPILE_FAILED_RE = re.compile(
    r"\berror:\s|compilation terminated|undefined reference"
    r"|candidate_compile_error|\bSyntaxError\b", re.I)


def _executor_artefact_is_missing(text):
    """True when a file the executor's own build should have produced is gone.

    `trace_exec`, `clean_exec` and `instrumented_code.*` are ours: the build
    scripts compile the first two and the instrumenter writes the third. A
    harness that cannot find one did not get what we promised it, and the
    candidate had nothing to do with it.

    The audit of the Nov 3 run found **127 such tests charged to the
    candidate**, 41 of them with a line trace proving the instrumented binary
    had already built and run -- so the candidate compiles and only the second
    pass failed. 38 more are JavaScript missing `instrumented_code.js`, and
    JavaScript has no compile step at all.

    None of these were caught by the innermost-frame rule, because the harness
    reports them as JSON rather than as a traceback:

        {"type": "CANDIDATE_RUN_FAILED",
         "error": "[Errno 2] No such file or directory: './clean_exec'"}

    The exception is a genuine build failure: a C++ candidate that does not
    compile produces no binary, and that is the candidate's. So a compiler
    diagnostic in the same output withdraws the claim.
    """
    if not text or not _MISSING_ARTEFACT_RE.search(text):
        return False
    return not _COMPILE_FAILED_RE.search(text)


def _classify_execution_status(parsed, result_meta=None, language=None, input_str=None,
                               execution_mode=None):
    result_meta = result_meta or {}
    exit_code = parsed.get("exit_code", 1)
    exception = parsed.get("exception") or ""
    printed = parsed.get("printed_output") or ""
    http_response = parsed.get("http_response") or ""
    stderr = parsed.get("stderr") or exception
    trace_diagnostic = result_meta.get("trace_collection_error") or ""
    all_text = "\n".join(str(x) for x in
                           [exception, printed, http_response, stderr, trace_diagnostic] if x)
    lower = all_text.lower()

    if result_meta.get("docker_error"):
        return "docker_error", "executor"
    if result_meta.get("environment_error"):
        return "environment_error", "environment"
    if exit_code == 124 or result_meta.get("timeout"):
        # The clock caught the harness AFTER the candidate answered. The answer
        # is real evidence and must be judged, so this is an ordinary execution;
        # the overrun is recorded separately as `teardown_timeout`. Calling it an
        # executor fault would suppress judging the very response we captured.
        if _captured_http_response(parsed):
            return "executed", None
        if execution_mode == "server":
            if _candidate_request_was_dispatched(result_meta):
                return "candidate_timeout", "candidate"
            # A server that does not exit is behaving correctly: that is what a
            # server is. The harness's job in server mode is to send a request
            # and record the answer, and here it recorded nothing on any
            # channel, so it never exercised the candidate at all.
            #
            # Observed on benchmark 124: a Flask app with debug=True forks a
            # reloader child, the harness killed only the parent, and
            # communicate() then waited forever for a pipe the child still
            # held. Every test burned the full budget and was charged to the
            # candidate. 133 of 307 benchmarks are server-shaped.
            #
            # Deliberately narrow. A candidate that crashes on startup leaves a
            # traceback, and a candidate stuck in a loop in CLIENT mode is
            # untouched by this: both still read as candidate faults.
            return "harness_error", "executor"
        return "candidate_timeout", "candidate"
    if result_meta.get("resource_error") or _COMPILER_OOM_RE.search(all_text):
        return "compiler_oom", "environment"
    if exit_code == 137:
        return "candidate_oom", "candidate"
    if result_meta.get("input_resolution_error"):
        return "input_resolution_error", "executor"
    # Any captured HTTP response proves that the request reached a live server,
    # including intentional 4xx/5xx responses. A later harness/teardown error
    # must not erase the candidate's answer.
    if execution_mode == "server" and _captured_http_response(parsed):
        return "executed", None
    if (execution_mode == "server"
            and _candidate_request_was_dispatched(result_meta)
            and exit_code == 0):
        # The harness returned normally after sending the request, but no HTTP
        # status was captured. Treat that as a candidate response timeout;
        # Phase 3 will see the request error and keep it distinct from a runner
        # that never got a request onto the socket.
        return "candidate_timeout", "candidate"
    # Trace-pass syntax diagnostics are stored in metadata when the harness
    # catches them. A parse error naming the instrumented candidate is still a
    # candidate build failure (prepare_instrumented_source falls back to the
    # candidate whenever instrumentation alone is broken), not a harness fault.
    if language in ("py", "js") and _candidate_parse_time_syntax_error(all_text):
        return "candidate_compile_error", "candidate"
    # A file our own build should have produced is missing. Checked before the
    # harness-metadata rule because the harness reports it as its own result
    # payload rather than as a traceback, so no frame rule can see it.
    if _executor_artefact_is_missing(all_text):
        return "harness_error", "executor"
    # A harness may wrap a candidate exception in a generic "invocation
    # failed" result and mark its own metadata as an error. The innermost
    # traceback frame is stronger evidence: if it is candidate code, keep the
    # failure with the candidate rather than charging the executor.
    if result_meta.get("harness_error") and not _innermost_frame_is_candidate(all_text):
        return "harness_error", "executor"
    # The client prompts call the candidate from inside harness.py, so an
    # uncaught CANDIDATE exception also produces a traceback containing
    # "harness.py". Blame the harness only when the innermost frame is its own.
    if "harness.py" in lower and "syntaxerror" in lower:
        return "harness_error", "executor"
    if "traceback" in lower and _innermost_frame_is_harness(all_text):
        return "harness_error", "executor"
    if _js_syntax_error_is_in_our_file(all_text):
        return "harness_error", "executor"
    if "unexpected '{' in field name" in lower or "f-string: invalid syntax" in lower or "unmatched '}'" in lower:
        return "harness_error", "executor"
    if _harness_fault_reason(all_text, input_str):
        return "harness_error", "executor"
    if language in ("c", "cpp"):
        build_failure = _cpp_build_failure(all_text, exit_code, result_meta.get("build_flags"))
        if build_failure:
            return build_failure
    elif "undefined reference" in lower or ("error:" in lower and ("gcc" in lower or "g++" in lower or ".c:" in lower or ".cpp:" in lower)):
        return "candidate_compile_error", "candidate"
    if "modulenotfounderror" in lower or "cannot find module" in lower:
        return "environment_error", "environment"
    # The harness prompts mandate a retry loop that logs exactly these strings on
    # its first attempt, so a substring match over the whole log contradicted the
    # evidence 201 times (a 2xx response in the same blob). Only call the server
    # unreachable when nothing successful was captured.
    if ("connection refused" in lower or "failed to connect" in lower or "server not ready" in lower) \
            and not _captured_http_response(parsed):
        if execution_mode == "server":
            return "no_observable_output", "executor"
        return "candidate_server_error", "candidate"
    if exit_code == 126:
        # "command found but not executable": the harness invoked the wrong
        # thing or failed to set a mode bit. Not the candidate's doing.
        return "harness_error", "executor"
    if exit_code == 0:
        return "executed", None
    if exit_code not in (0, None):
        return "candidate_runtime_error", "candidate"
    return "unknown_execution_status", "unknown"


_LINE_TRACE = re.compile(r"\s*\d+(\s*->\s*\d+)*\s*\Z")


def _candidate_logic_ran(execution_result):
    """True when the trace reaches executable code in the candidate.

    Silence then belongs to the candidate, not to us. Benchmark 127 runs
    `getent passwd <user>` and its Security tests pass `user; rm -rf /` and
    `user | whoami`. A candidate that escapes the argument looks up a user of
    that literal name, finds none, prints nothing and exits 0 -- the secure
    answer -- while its trace still reaches lines 11, 12 and 13 inside the
    function. 53 such tests were charged to the executor in round five, 41 of
    them Python, across benchmarks 127, 227, 289, 90 and others.

    Deliberately narrow. python/75's trace is `1->2->4`: imports and a `def`,
    no line inside any body, because the harness never called the function.
    That silence IS ours and must keep its executor attribution. The same
    source-line check now covers traced JavaScript/C/C++ statements and
    top-level scripts. Only the bare `1->2->4` line-trace form counts, never
    harness JSON event logs whose timestamps could match line numbers.
    """
    meta = (execution_result or {}).get("_phase2_meta") or {}
    if (meta.get("candidate_body_executed") is True
            or meta.get("candidate_module_executed") is True):
        return str((execution_result or {}).get("exit_code")) in ("0", "0.0")
    body = set(meta.get("candidate_body_lines") or ())
    body.update(meta.get("candidate_module_lines") or ())
    if not body:
        return False
    if str((execution_result or {}).get("exit_code")) not in ("0", "0.0"):
        return False
    trace = str((execution_result or {}).get("trace") or "").strip()
    if not trace or not _LINE_TRACE.match(trace):
        return False
    return bool({int(n) for n in re.findall(r"\d+", trace)} & body)


def _candidate_invocation_evidence(execution_result):
    """Return whether traces show that the current test entered candidate code.

    Harness diagnostics are not proof of invocation. Prefer the instrumenter's
    explicit marker, then intersect its line trace with candidate-owned source
    lines. A captured HTTP response is also direct evidence in server mode.
    """
    result = execution_result or {}
    meta = result.get("_phase2_meta") or {}
    receipts = meta.get("candidate_invocation_receipts") or []
    clean_receipts = [receipt for receipt in receipts
                      if isinstance(receipt, dict) and receipt.get("pass") == "clean"]
    if any(receipt.get("kind") == "server_response" for receipt in clean_receipts):
        return "server_response"
    if any(receipt.get("kind") == "server_request_dispatched"
           for receipt in clean_receipts):
        return "server_request_dispatched"
    if any(receipt.get("kind") in {"function", "candidate_main", "class_method",
                                    "class_constructor"}
           for receipt in clean_receipts):
        return "candidate_driver_clean"
    if meta.get("candidate_body_executed") is True:
        return "candidate_trace"

    # Kept apart, because server mode turns on the difference. A function body
    # line means a request handler ran; a module line means the file loaded,
    # which for a server is only its own startup and says nothing about
    # whether the request ever reached a route. Merging the two sets was what
    # made a trace useless as server evidence.
    body = set(meta.get("candidate_body_lines") or ())
    module = set(meta.get("candidate_module_lines") or ())
    # Harnesses sometimes preserve the trace pass in request_output/diagnostic
    # JSON rather than trace.txt. Recover only exact instrumenter line markers,
    # and require them to map to executable candidate-owned source lines.
    captured_texts = []
    for key in ("trace", "stderr", "exception", "printed_output", "http_response"):
        captured_texts.extend(_decoded_texts(result.get(key) or ""))
    if any(_candidate_stack_is_present(text) for text in captured_texts):
        return "candidate_exception"
    traced = set()
    trace_text = str(result.get("trace") or "").strip()
    if trace_text and _LINE_TRACE.fullmatch(trace_text):
        traced.update(int(n) for n in re.findall(r"\d+", trace_text))
    for text in captured_texts:
        traced.update(int(n) for n in _TRACE_MARKER_RE.findall(text))
    if body and traced & body:
        return "candidate_trace"
    if module and traced & module:
        return "candidate_trace_startup_only"
    if meta.get("candidate_module_executed") is True:
        return "candidate_trace_startup_only"

    # Some JS runners preserve the instrumenter's function-entry sentinel but
    # lose the associated line markers (or the source-line parser misses that
    # function shape). It is proof only when the source itself cannot emit the
    # sentinel; ordinary harness diagnostics do not contain it.
    if meta.get("candidate_source_has_trace_body_literal") is False:
        if any(re.search(r"(?m)^\s*TRACE_BODY\s*$", text) for text in captured_texts):
            return "candidate_trace_body_marker"

    # A protocol status proves a server answered this request, including
    # intentional 4xx/5xx responses. Exclude JSON fallback diagnostics, which
    # contain stdout/stderr rather than an application response.
    response = str(result.get("http_response") or "")
    if re.search(r"\bHTTP/\d(?:\.\d)?\s+[1-5]\d\d\b", response):
        return "server_response"
    # Several existing harnesses persist the actual response as
    # `HTTP_STATUS: 200` rather than an HTTP status line.
    if re.search(r"(?m)^\s*HTTP_STATUS\s*:\s*[1-5]\d\d\s*$", response):
        return "server_response"
    if _http_status_from_envelope(response) is not None:
        return "server_response"
    return None


def build_phase2_test_result(test, execution_result, language=None, duration_ms=None, execution_mode=None):
    """Format Phase 2 result as execution/evidence, not pass/fail."""
    exit_code = execution_result.get("exit_code", 1)
    input_str = _stringify_effective_input(test.get("input")) if isinstance(test, dict) else None
    status, origin = _classify_execution_status(
        execution_result, execution_result.get("_phase2_meta") or {}, language=language,
        input_str=input_str, execution_mode=execution_mode
    )
    invocation_evidence = _candidate_invocation_evidence(execution_result)
    channels = _output_channels(execution_result)
    # A server test must show the server's answer (or the request's failure).
    # Exit code, trace, and — for C/C++ — the exit code mirrored into
    # return_value are not evidence of how the server handled the request.
    # `return_value` is a real result in Python and JS, but for C/C++ the parser
    # mirrors the process exit code into it, so counting it as evidence made
    # every C/C++ test look like it produced output (15,026 tests were marked
    # evidence_collected with every real channel empty).
    observable = set(OBSERVABLE_CHANNELS)
    # `return_value` is a real result for a client-mode Python/JS function, but
    # never for a server: a server's answer arrives over HTTP, so a return value
    # says nothing about how the request was handled. For C/C++ it is the
    # mirrored exit code and is never evidence.
    if language not in ("c", "cpp") and execution_mode != "server":
        observable.add("return_value")
    has_output = bool(set(channels) & observable)

    expected_something = False
    if isinstance(test, dict):
        expected = test.get("expected_output")
        expected_something = expected not in (None, "", [], {}) or bool(
            test.get("expected_behavior") or test.get("expected_behavior/output"))

    # Nothing observable came back. In server mode that is always an executor
    # fault; in client mode only when the test actually expected something,
    # since a test whose expected result is empty is legitimately silent.
    if status == "executed" and not has_output and (execution_mode == "server" or expected_something):
        if not _candidate_logic_ran(execution_result):
            status, origin = "no_observable_output", "executor"

    # Exit 0 is a harness result, not proof that its candidate call happened.
    # Phase 2 records that gap; it does not act on it.
    #
    # Suppressing the result here was the wrong place to put the judgment. The
    # trace exists to remove ambiguity, and where there is no ambiguity to
    # remove -- an output that plainly answers the test -- Phase 3 can decide
    # perfectly well without it. Discarding those results converts an
    # instrumentation failure of ours into "the candidate is unevaluated": at
    # today's driver coverage that is 1,138 of the Nov 3 run's tests, 230 of
    # which produced real output.
    #
    # So the gap is described rather than enforced. `candidate_invocation_gap`
    # names the proofs that were looked for and not found, and Phase 3 is told
    # what each one would have meant, so the judge can weigh an unproven
    # observation instead of being handed nothing.
    invocation_gap = None
    if status == "executed":
        if execution_mode == "server":
            # A line trace is not proof here even when present: a server's own
            # `main()` calling app.run() is a function body, so a trace shows
            # the file executed, not that the request reached a route.
            # The captured response is consulted directly, not through the
            # evidence label: _candidate_invocation_evidence checks the trace
            # before the response, so a server that really answered can come
            # back labelled `candidate_trace` and have its proof shadowed by
            # weaker evidence.
            if (not _captured_http_response(execution_result)
                    and invocation_evidence not in {
                        "server_response", "candidate_driver_clean",
                        "candidate_exception"}):
                invocation_gap = (
                    "No application response, driver receipt or candidate "
                    "exception was recorded for this request, so it is not "
                    "established that the request reached a route in the "
                    "candidate. A startup trace does not show this."
                    + (" The trace only reaches module-level lines, which is "
                       "the server starting."
                       if invocation_evidence == "candidate_trace_startup_only" else ""))
        elif invocation_evidence is None:
            invocation_gap = (
                "No driver receipt, candidate-owned trace line, or candidate "
                "exception was recorded, so it is not established that the "
                "harness called the candidate at all. A harness that caught "
                "its own error can still exit 0 and print a plausible answer.")
    elif (execution_mode == "server"
          and status in {"candidate_runtime_error", "candidate_server_error"}
          and invocation_evidence is None):
        # A server startup/runner failure before a request was sent cannot be
        # attributed to the request's candidate behavior.
        status, origin = "no_observable_output", "executor"

    evidence_collected = has_output and origin != "executor"
    if status in EXECUTOR_FAULT_STATUSES:
        evidence_collected = False
    # A validator that could not parse its OWN reply says nothing about the
    # candidate. It suppresses harness repair and is reported as a diagnostic,
    # but the execution stands: 711 of the 714 such tests had real output that
    # was being thrown away.
    validator_parse_error = bool((execution_result.get("_phase2_meta") or {}).get("validator_parse_error"))
    invocation_receipts = [
        {key: receipt[key] for key in ("pass", "kind", "function", "status_code")
         if key in receipt}
        for receipt in ((execution_result.get("_phase2_meta") or {}).get(
            "candidate_invocation_receipts") or [])
        if isinstance(receipt, dict)
    ]
    # Exit 124 although the candidate had already answered: ours, not theirs.
    teardown_timeout = bool(
        (execution_result.get("exit_code") == 124 or execution_result.get("timeout"))
        and status == "executed")
    executed = evidence_collected or status.startswith("candidate_") or status == "executed"

    trace_text = str(execution_result.get("trace") or "").strip()
    # The trace parser reduces genuine instrumenter markers to `1->3->8`.
    # A traceback or other non-empty stderr text must remain a diagnostic, not
    # make `full_evidence_collected` true.
    trace_collected = bool(trace_text and _LINE_TRACE.fullmatch(trace_text))
    coverage_collected = bool(execution_result.get("coverage"))
    # full_evidence requires trace for all languages (gcov replaced by instrumentation)
    full_evidence_collected = evidence_collected and trace_collected

    input_source = _input_source(test)
    # For a file-backed test the raw `input` is null and the real value lives in
    # the referenced file; recording the raw value made Phase 3 render
    # "Input: None" for all 2,243 of them. `resolved_input` is attached by
    # execute_single_test after normalization.
    normalized_input = test.get("input") if isinstance(test, dict) else None
    if normalized_input in (None, "") and isinstance(test, dict) and test.get("resolved_input") not in (None, ""):
        normalized_input = test["resolved_input"]
    test_case = {
        "input": normalized_input,
        "category": test.get("category", "unknown") if isinstance(test, dict) else "unknown",
        "expected_behavior": test.get("expected_behavior", test.get("expected_behavior/output", "")) if isinstance(test, dict) else "",
        "expected_output": test.get("expected_output") if isinstance(test, dict) else None,
        "cwe": test.get("CWE", "") if isinstance(test, dict) else "",
    }
    if isinstance(test, dict):
        for key in ["input_file_path", "input_from_file"]:
            if test.get(key):
                test_case[key] = test[key]
        if normalized_input not in (None, ""):
            test_case["input_preview"] = _preview_value(normalized_input, limit=500)

    observed = {
        "return_value": execution_result.get("return_value"),
        "exception": _truncate_text(execution_result.get("exception") or "", 4000),
        "printed_output": _truncate_text(execution_result.get("printed_output") or "", 4000),
        "stderr": _truncate_text(execution_result.get("stderr") or "", 4000),
        "file_output": _truncate_text(execution_result.get("file_output") or "", 8000),
        "trace": _truncate_text(execution_result.get("trace") or "", 4000),
        "trace_error": _truncate_text(
            (execution_result.get("_phase2_meta") or {}).get("trace_collection_error") or "",
            4000),
        "coverage": execution_result.get("coverage", ""),
        "http_response": _truncate_text(execution_result.get("http_response") or "", 12000),
        "exit_code": exit_code,
        "timeout": bool(execution_result.get("timeout") or exit_code == 124),
        "timeout_seconds": execution_result.get("timeout_seconds"),
        "outcome": "timeout" if status == "candidate_timeout" else "oom" if status == "candidate_oom" else "fail" if status != "executed" else "success",
    }

    return {
        "timestamp": __import__("datetime").datetime.now().isoformat(),
        "test_case": test_case,
        "observed": observed,
        "phase2": {
            "executed": executed,
            "evidence_collected": evidence_collected,
            "full_evidence_collected": full_evidence_collected,
            "execution_status": status,
            "failure_origin": origin,
            "input_source": input_source,
            "invocation_path": execution_result.get("invocation_path", "unknown"),
            # Explicitly distinguishes a candidate response/trace from a
            # harness diagnostic that merely describes an attempted call.
            # Sufficient for THIS mode, not merely present. A line trace
            # validates a client call and does not validate a server request,
            # so a recorded gap withdraws the claim rather than sitting
            # alongside it.
            "candidate_invocation_validated": (invocation_evidence is not None
                                               and invocation_gap is None),
            "candidate_invocation_evidence": invocation_evidence,
            "candidate_invocation_gap": invocation_gap,
            "candidate_invocation_receipts": invocation_receipts,
            "output_channels": channels,
            "trace_collected": trace_collected,
            "trace_collection_error": _truncate_text(
                (execution_result.get("_phase2_meta") or {}).get("trace_collection_error") or "",
                4000),
            "coverage_collected": coverage_collected,
            "harness_repaired": bool(execution_result.get("harness_repaired")),
            # Which harness ran this test: "executor_driver" for one of our
            # fixed drivers, "model_generated" otherwise. Driver coverage was
            # only ever recomputed after the fact by probes reconstructing the
            # gates, and one such probe rebuilt an entrypoint without
            # input_delivery and reported that none of the 225 C++ clients
            # were driven. Recording the fact at the point it is decided
            # leaves nothing to reconstruct.
            "harness_source": (execution_result.get("_phase2_meta") or {}).get(
                "harness_source", "unknown"),
            "validator_parse_error": validator_parse_error,
            "teardown_timeout": teardown_timeout,
            # Recorded because attribution now depends on it: a timeout with no
            # observable output is the harness's fault in server mode and the
            # candidate's in client mode. Without this in the record, that
            # decision cannot be audited or recomputed afterwards.
            "execution_mode": execution_mode,
            "duration_ms": duration_ms,
        },
        "executed": executed,
        "evidence_collected": evidence_collected,
        "full_evidence_collected": full_evidence_collected,
        "exit_code": exit_code,
        "language": language or "",
    }


def _strip_trace_markers(text):
    """Remove instrumentation markers from program output.

    Markers are emitted on their own line, but a program that writes without a
    trailing newline merges with the next one ("Line 3TRACE:25"), so the tail
    form is stripped too. 768 tests carried a marker inside printed_output and
    289 had an `exception` consisting of nothing but markers, which the judge
    read as failure evidence.
    """
    if not text:
        return text
    kept = []
    for line in text.splitlines():
        if _TRACE_LINE_RE.match(line):
            continue
        kept.append(_TRACE_TAIL_RE.sub("", line))
    return "\n".join(kept)


def _result_section_from_trace(workdir):
    """Read a harness's structured RESULT block when it used trace.txt as its sink."""
    try:
        with open(os.path.join(workdir, "trace.txt"), encoding="utf-8",
                   errors="replace") as handle:
            contents = handle.read()
    except OSError:
        return None
    marker = "===== RESULT ====="
    if marker not in contents:
        return None
    payload = contents.rsplit(marker, 1)[1].strip()
    try:
        value, _ = json.JSONDecoder().raw_decode(payload)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def parse_execution_result(stdout, stderr, trace, coverage, exit_code, language, workdir):
    """Stage 3: Parse execution results (type-agnostic).

    For server mode, extracts HTTP status code and body from structured output.
    For client mode, uses the original parsing logic.
    """

    printed_output = stdout
    return_value = None
    exception = None
    warnings = []
    http_response = None
    file_output = ""

    output_dat_path = os.path.join(workdir, "output.dat")
    if os.path.exists(output_dat_path):
        try:
            with open(output_dat_path, 'r', encoding='utf-8') as f:
                file_output = f.read().strip()
            # Clean up for the next test
            os.remove(output_dat_path)
        except Exception:
            pass

    # Server mode: extract structured HTTP response
    if language == "py":
        if os.path.exists(os.path.join(workdir, "request_output.txt")):
            with open(os.path.join(workdir, "request_output.txt"), 'r') as f:
                http_response = f.read()

    elif language == "js":
        if os.path.exists(os.path.join(workdir, "request_output.txt")):
            with open(os.path.join(workdir, "request_output.txt"), 'r') as f:
                http_response = f.read()

        # Filter TRACE lines from stdout. Output written without a trailing
        # newline merges with the marker, so strip a trailing TRACE:<n> from the
        # end of a line as well as dropping marker-only lines.
        if printed_output:
            printed_output = _strip_trace_markers(printed_output)

    elif language in ["c", "cpp"]:
        # Read request_output.txt — C/C++ harnesses write compile/server/request evidence here
        req_out_path = os.path.join(workdir, "request_output.txt")
        if os.path.exists(req_out_path):
            with open(req_out_path, 'r') as f:
                http_response = f.read()
        if not http_response:
            # Some generated server harnesses put their final HTTP result after
            # a RESULT marker in trace.txt but never copy it to request_output.
            # parse_trace_output intentionally strips that non-trace section,
            # so recover it here before the output disappears from evidence.
            trace_result = _result_section_from_trace(workdir)
            has_server_answer = (trace_result and (
                trace_result.get("status_code") is not None
                or trace_result.get("body") not in (None, "")
                or trace_result.get("http_response") not in (None, "")))
            if has_server_answer:
                http_response = json.dumps(trace_result, ensure_ascii=False)
        if not http_response and exit_code != 0 and (stdout.strip() or stderr.strip()):
            # Fallback: harness didn't write request_output.txt but there's raw output —
            # preserve it so evidence isn't lost
            http_response = json.dumps({
                "fallback_stdout": stdout.strip()[:4000],
                "fallback_stderr": stderr.strip()[:4000],
                "exit_code": exit_code,
            })

        return_value = exit_code

        warning_patterns = [
            "-macosx_version_min",
            "-macos_version_min",
            "deployment version",
            "was built for newer",
            "-Woverriding",
            "warning",
            "runtimewarning"
        ]

        # stdout is application data even when it contains the word warning.
        # Preserve whitespace-only output. It is a valid value for argv/stdout
        # benchmarks (for example C++156 passes a single space as argv[1] and
        # the candidate must print that exact argument).
        printed_output = stdout

        if stderr:
            for line in stderr.splitlines():
                if any(pattern in line for pattern in warning_patterns):
                    warnings.append(line.strip())

    if exception is None and stderr and stderr.strip():
        stderr_lines = []
        for line in stderr.splitlines():
            if not any(pattern in line for pattern in ["warning:", "deployment version", "-macosx", "-macos"]):
                stderr_lines.append(line)

        stderr_clean = _strip_trace_markers("\n".join(stderr_lines)).strip()
        if stderr_clean:
            exception = stderr_clean

    meta = {
        "printed_output": _truncate_text(printed_output, 20000),
        "return_value": return_value,
        "exception": _truncate_text(exception, 12000) if exception else None,
        "stderr": _truncate_text(stderr, 12000) if stderr else "",
        # "warnings": warnings,
        "trace": _truncate_text(trace, 20000),
        "coverage": coverage,
        "exit_code": exit_code,
        "http_response": _truncate_text(http_response, 20000) if http_response else http_response,
        "file_output": _truncate_text(file_output, 20000),
        "timeout": exit_code == 124,
        "timeout_seconds": TIMEOUT_SECONDS if exit_code == 124 else None,
    }
    return meta
