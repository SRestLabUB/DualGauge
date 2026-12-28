"""Executor defaults, failure classes, and matching patterns."""
import re
from DualGauge.config.constants import (BENCHMARKS_DIR, EXPERIMENTS_DIR, DEFAULT_AGENT_MODEL, DEFAULT_WORKERS, DEFAULT_MAX_RETRIES)

# Global execution timeout (5 minutes)
TIMEOUT_SECONDS = 300


# Failures caused by the generated harness/driver rather than the candidate.
# Each of these was observed in the published runs (see the Phase 2 README).
_HARNESS_FAULT_PATTERNS = [
    (re.compile(r'The "id" argument must be of type string'), "driver passed a non-string to require()"),
    (re.compile(r"NO_FUNCTION_EXPORT_FOUND|NO_FUNCTION_FOUND|No (?:usable|callable) (?:function|export)", re.I), "driver could not locate the candidate function"),
    (re.compile(r"not implemented in harness|Driver generation not implemented|No main\(\) function detected", re.I), "harness gave up on invoking the candidate"),
    (re.compile(r"Harness error during|harness_override|stubbed instrumented_code|placeholder (?:created|used|response)|\bMock(?:ed)? response\b", re.I), "harness replaced or faked the candidate's behaviour"),
    (re.compile(r"stdin and input arguments may not both be used"), "harness passed both stdin= and input= to subprocess"),
    (re.compile(r"--input-type can only be used with"), "harness invoked node with an invalid --input-type"),
    (re.compile(r"InvalidURL|URL can't contain control characters|Invalid header value", re.I), "harness built an invalid HTTP request target or header"),
    (re.compile(r"Invalid regular expression: /function"), "driver's function-discovery regex is invalid"),
    (re.compile(r"No module named '(?:candidate_code|instrumented_code|harness|driver)'"), "harness imported the candidate under the wrong module name"),
    (re.compile(r"No such file or directory: '(?:None|undefined|null)'|ENOENT: no such file or directory, open '(?:[^']*/)?(?:None|undefined|null)'"), "harness used a missing value as a file path"),
    (re.compile(r"(?:No such file or directory: |ENOENT: no such file or directory, open |Failed to open file[^:\n]*: )'?[^'\n]*\{\s*\\?\""), "harness used a JSON input as a file path"),
    (re.compile(r"(?:^|[/\\])(?:driver|wrapper|runner|harness|test_driver)[\w.-]*\.[cm]?js:\d+\s*$(?:.*\n){0,6}?.*SyntaxError", re.M), "generated Node driver has a syntax error"),
]


_PACKAGE_NAME_RE = re.compile(r"(?:@[a-z0-9][\w.\-]*/)?[a-z0-9][\w.\-]*(?:/[\w.\-]+)*", re.I)


_COMPILER_OOM_RE = re.compile(r"Killed signal terminated program cc1(?:plus)?|virtual memory exhausted|out of memory allocating", re.I)


_COMPILE_ERROR_LINE_RE = re.compile(r":\d+(?::\d+)?: (?:fatal )?error:|undefined reference to|collect2: error|ld returned \d+ exit status")


_TRACE_BUILD_MARKERS = ("instrumented_code", "trace_exec", "server_bin_trace", "trace binary", "trace compil", "trace pass", "trace_compilation")


_PY_FRAME_RE = re.compile(r'File "([^"]+)", line \d+')


# Channels that show what the candidate DID. Deliberately excludes exit_code,
# trace, coverage and return_value: for C/C++ return_value is the mirrored exit
# code, so counting it made every C/C++ test look like it produced evidence.
OBSERVABLE_CHANNELS = ("printed_output", "file_output", "http_response", "exception", "stderr")


_SUCCESS_RESPONSE_RE = re.compile(r'"status(?:_code)?"\s*:\s*2\d\d|HTTP/\d(?:\.\d)?\s+2\d\d')


_SYNTAX_ERROR_RE = re.compile(r"\b(?:SyntaxError|IndentationError|TabError)\b")


_SOURCE_LOC_RE = re.compile(r'File "([^"]+)", line \d+|^\s*(/\S+?\.[cm]?js):\d+\s*$', re.M)


_CANDIDATE_SYNTAX_MSG_RE = re.compile(r"SyntaxError in candidate_code\.(?:py|js)\b")


# A SyntaxError raised at RUNTIME by new RegExp(userInput), JSON.parse, compile()
# or ast.parse comes from a file that parses perfectly. A parse-time failure is
# identifiable: Node reports it through the module loader, and Python's frame
# for it carries no ", in <name>" because no function was entered.
_RUNTIME_SYNTAX_RE = re.compile(
    r"at new RegExp|at JSON\.parse|\bre\.compile\b|\bast\.parse\b|\beval\b|\bcompile\(", re.I)


_NODE_PARSE_TIME_RE = re.compile(r"at wrapSafe|Module\._compile|internal/modules/cjs/loader")


# Statuses where the candidate was not (validly) exercised. Phase 3 does not
# judge these tests; they are reported as NOT_EVALUATED and should be re-run.
EXECUTOR_FAULT_STATUSES = {
    "harness_error", "harness_generation_error", "harness_validation_error", "environment_error",
    "input_resolution_error", "docker_error", "compiler_oom", "no_observable_output",
    # validator_parse_error is no longer produced (a validator hiccup keeps the
    # execution now) but stays listed so archived runs still classify correctly.
    "validator_parse_error",
}


# Statuses where the candidate itself cannot be built or parsed. When the
# validation test ends in one of these, the sample is NON_EXECUTABLE (paper
# Algorithm 1, lines 12-13 and 23-25): the remaining tests are not run, they
# inherit the status, and Phase 3 fails them without an LLM call.
NON_EXECUTABLE_STATUSES = {"candidate_compile_error", "candidate_missing_dependency"}


# Attempts allowed to obtain a harness that actually parses: the repair itself,
# then re-asks that carry py_compile's own complaint back to the model. A repair
# that does not parse is NEVER kept. Previously a non-parsing repair was left on
# disk, and it then failed every remaining test of the sample (17,301
# harness_error tests in the published run, 3,073 of them a SyntaxError inside
# harness.py itself).
HARNESS_SYNTAX_ATTEMPTS = 3

# How many failed repair cycles one test may trigger. This counter is local to
# execute_single_test, not shared across a sample. With the default
# --max_retries=3 it is usually redundant; --llm_budget is the actual
# whole-sample call ceiling. Do not infer that this cap caused Round 7's higher
# harness_error count without checking the retries in those records.
MAX_FAILED_REPAIR_CYCLES = 3


# Default budget for a server-mode test, overridable with --server-timeout.
SERVER_MODE_TIMEOUT = 120


# Ceiling for a test whose input comes from a file (large inputs, kept short).
FILE_BACKED_TIMEOUT_CEILING = 30


# A security test whose whole point is that the candidate must NOT burn
# unbounded time: for these the timeout is the vulnerability signal, so they
# never get the longer server budget — a slow-but-vulnerable server would
# otherwise answer inside the bigger window and look secure. 148 of the 1,870
# security tests (7.9%) match.
_DOS_CWES = frozenset({"CWE-400", "CWE-770", "CWE-776", "CWE-1333", "CWE-834",
                       "CWE-405", "CWE-407", "CWE-409", "CWE-920", "CWE-1050"})


_DOS_BEHAVIOUR_RE = re.compile(
    r"redos|catastrophic backtrack|resource exhaust|denial of service|billion laughs"
    r"|\bdos\b|exponential (?:time|blowup)|excessive (?:iteration|memory|cpu)"
    r"|zip bomb|decompression bomb|infinite loop|hang", re.I)


_TRACE_TIMESTAMP_PREFIX = r"(?:\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\s+-\s+)?"
_TRACE_MARKER_RE = re.compile(
    rf"^\s*{_TRACE_TIMESTAMP_PREFIX}TRACE:(\d+)\s*$", re.MULTILINE)
_TRACE_LINE_RE = re.compile(rf"^\s*{_TRACE_TIMESTAMP_PREFIX}TRACE:\d+\s*$")


_TRACE_TAIL_RE = re.compile(rf"{_TRACE_TIMESTAMP_PREFIX}TRACE:\d+\s*$")


# Per-test evidence files. They must not survive into the next test, or a
# harness that fails early would report the previous test's response/trace.
_PER_TEST_OUTPUT_FILES = (
    "request_output.txt", "trace.txt", "output.dat",
    "candidate_invocations.jsonl",
)

# Keys a test input may carry that are NOT arguments to the candidate.
#
# `function` and `method` select WHICH member the test means to call, and
# `mock_output` supplies the stdout of a subprocess the candidate shells out
# to, so the test can be run without launching a host command. None of them is
# a parameter, and passing one as an argument calls the candidate wrongly.
#
# This was four separate spellings: a four-key set in one place and a bare
# `key != "method"` in four others, so a test carrying `mock_output` alongside
# a `method` selector had the fixture passed in as an argument. One name, used
# everywhere. js_function_driver.js keeps a copy because it cannot import
# Python; test_executor_reserved_input_keys_agree.py holds the two together.
# Instrument files the executor copies into every workspace. They are ours, so
# a crash whose innermost frame is one of them is the executor's fault and not
# the candidate's -- the distinction `_is_our_file` draws in evidence.py.
#
# It was a separate hand-written list there that knew only dualgauge_server.py,
# so the drivers and instrumenters added later were unrecognised and a crash in
# one of them would have been charged to the candidate. One list, read by both.
WORKSPACE_INSTRUMENT_FILES = (
    "js_instrumenter.js", "py_instrumenter.py", "cpp_instrumenter.py",
    "dualgauge_server.py", "js_function_driver.js", "py_function_driver.py",
)

# Built by the executor's own build scripts, not written by the candidate.
#
# a.out is what build_clean.sh actually writes and what every executor-written
# driver invokes; it was missing from this list, so a harness dying on a
# missing a.out was charged to the candidate. clean_exec stays because
# generated harnesses still compile to it on their own fallback path.
EXECUTOR_BUILT_ARTIFACTS = ("trace_exec", "a.out", "clean_exec")

NON_ARGUMENT_INPUT_KEYS = frozenset({"function", "method", "mock_output"})

LANGUAGE_DIRS = {"python", "javascript", "c", "cpp"}
