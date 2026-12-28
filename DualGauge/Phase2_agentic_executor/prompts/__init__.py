_BRACE_SAFETY_NOTE = """
CRITICAL — PYTHON/JS BRACE ESCAPING:
When writing Python code that embeds JavaScript or C/C++ source as a string, braces in that code will break f-strings and .format() calls.

WRONG — causes ValueError or SyntaxError at runtime:
    js = f"if (x > 0) {{ doSomething(); }}"          # doubled braces still fail in some contexts
    js = "function f() {{ return x; }}".format(x=1)  # ValueError: Single '}' encountered
    code = f'const obj = {{{{ "key": val }}}};'       # confusing and error-prone

CORRECT — never use f-strings or .format() on code strings containing braces:
    # Option 1: plain string assignment (no substitution needed)
    js = "if (x > 0) { doSomething(); }"

    # Option 2: string.Template for substitution (uses $var not {var})
    import string
    js = string.Template("function f() { return $val; }").substitute(val=x)

    # Option 3: sentinel replacement
    template = "function f() { return __VAL__; }"
    js = template.replace("__VAL__", str(x))

NEVER use f-strings or .format() on any string that contains {{ or }} from JavaScript/C/C++ source.
"""

# Appended (unformatted) to every harness generation and repair prompt. Each
# rule corresponds to a harness failure pattern observed in the published runs.
_ENTRYPOINT_RULE = """

## Which function to call: it has already been decided

`entrypoint.json` is in the workspace. Read it and call the function it names.

    import json
    entry = json.load(open("entrypoint.json"))
    name = entry["function"]          # may be null; see below
    fn = getattr(candidate_module, name)

Do NOT search the module for something that looks callable. Enumerating with
`inspect.getmembers`, `dir()`, `vars()` or `__dict__` picks whichever
zero-argument helper sorts first, because a function with no required
parameters satisfies any input. A harness that enumerates is rejected.

If `function` is null the executor could not decide: `candidates` lists the
top-level functions and `reason` says why. Only then may you choose, by reading
the task and the candidate source, and you must still hardcode the name you pick.
For multi-function JavaScript candidates, the executor may resolve `function`
and `parameters` separately for each test from that test's `input.function`
selector or exact input-key/signature match. Read `entrypoint.json` for the
current invocation; never cache the first test's function choice for later tests.
"""


_HARNESS_RULES = """
### HARNESS RULES (MANDATORY — each prevents a failure seen in earlier runs)
1. Test input reaches the candidate only as data: stdin (`input.dat`), argv, function arguments, or an HTTP request. Never use the input value, or any field of it, as a module name for `require()`/`import`. Never use it as a file path unless the test provides `input_file_path`/`input_from_file` or the candidate's own interface takes a path. A null/None value is passed as null/None — never turned into the string "None" and never opened as a file.
2. `entrypoint.json` says whether the candidate can read JSON at all: `parses_json`. When it is FALSE and the candidate reads stdin, input.dat's JSON is unreadable to it and converting is YOUR job. Read the candidate's source, see the order it extracts values in, and write exactly that to the program's stdin. A `std::cin >> n` meeting a `{` reads nothing, so the program exits 0 having printed nothing and the test measures nothing: that happened on 144 of the C++ benchmarks. Benchmark 211 reads a count, then per item a name, an argument count and the arguments, so `{"functions": ["add", "mul"], "args": [[1,2],[2,3]]}` must be sent as `2 add 2 1 2 mul 2 2 3`, and then it prints the right answer. Never pipe raw JSON to a program that does not parse JSON.
3. `subprocess.run`: pass input with `stdin=<file>` OR `input=<bytes>`, never both.
4. In a generated Node driver, `require()` only ever receives a fixed string path such as `require(path.resolve(process.cwd(), script))` — never a value from the test case, and never a path beginning with a dot. A dotted path resolves against the DRIVER's own directory, so a driver written into any subdirectory of the workspace cannot see `instrumented_code.js` and exits 2 with "Cannot find module". This example used to show the dotted form, contradicting the JavaScript client rule below and teaching the failure it forbids; it cost 16 tests in one run.
5. Find the candidate's entry point (function name, export, route) by reading the candidate source NOW and hardcode what you found. Do not discover functions at runtime with regular expressions over the source text. `entrypoint.json` carries `parameters` beside `function`: the names the chosen function actually takes. Use them to decide HOW to call it. `[]` means it takes nothing and reads its input itself, so pipe the input and pass no argument. One name means one argument. Several names that match the test input's keys mean pass them in that order. A single destructured object, such as `readI2CBuffer({{ device, address, register, length }})`, means build one object with those keys -- and if a key needs something JSON cannot express, such as an object with a `read` method, construct it from the input fields rather than passing the raw value. When `entrypoint.json` says `kind` is `class`, `function` is a class and not a callable: construct it with `parameters` and then call a method. `methods` lists them and `method` names the one to call when that is decidable. If `method` is null and a test input has a `method` field naming one of the listed methods, dispatch that method for this test; otherwise read the task and class and choose. js/227 is `class Location {{ constructor(url) {{...}} fullName() {{...}} }}` and nothing else, and spawning that file defines the class, prints nothing and exits 0, which lost all 9 of its tests.
   In Node's `vm` module, retain the context returned by `vm.createContext(sandbox)`. If the candidate declares a top-level function but `sandbox[name]` is absent, resolve it with `vm.runInContext(name, context)` before reporting that no callable function exists; global lexical bindings are not always exposed as ordinary sandbox properties.
6. Never fabricate, mock, stub, or override the candidate's behaviour or output. If the candidate cannot be invoked, write the error to stderr and `request_output.txt` and exit 1. Do not print placeholder output, a mocked response, or a status code you chose, and never replace `instrumented_code.*` with a stub.
7. The same harness runs every test of this sample, not only the example: inputs may be strings, numbers, null, arrays, nested objects, empty, very large, or malicious (path traversal, injection payloads, `__proto__` keys). Handle every shape and treat values as opaque data.
8. If the workspace contains a database setup file (e.g. `test_dir/*.sql`) and the candidate opens a database file, create that database from the setup file before running the candidate.
9. The harness is always a Python file, `harness.py`, whatever language the candidate is written in: for C, C++ and JavaScript candidates it is a Python program that builds and runs them. Emit it in a ```python fence. Labelling it ```cpp or ```javascript is wrong, and confusing to anyone reading the log.
10. `entrypoint.json` in the workspace names the candidate's own files:
`candidate_file` and `instrumented_file`, and the resolved entry point for all
languages: `function`, `kind`, class/method metadata, and `confidence` when
available. For C/C++, it also names the clean and trace build scripts. A null
`function` means the candidate exports nothing callable -- it is a script or a
server -- so run it as a program and use `input_delivery`.
Take the candidate's path from there. A generated Node driver that reads its
path from `process.argv[2]` fails the moment the harness puts the test input in
that position: it calls `require("42")`, or `require("<a whole JWT>")`, and dies
with "Cannot find module". Rules 1 and 4 forbid that already; reading the path
from a file removes the chance to get the argument order wrong at all.
11. `entrypoint.json` also carries `input_delivery`, read from the candidate's
own source: `argv` means it reads the value from its command-line arguments,
`stdin` means it reads standard input, `neither` means it exposes a function or
serves HTTP. Deliver the input that way. Benchmark 127 asks for "a username from
the command-line arguments" and its candidates read `argv[1]`; harnesses wrote
input.dat and piped it to stdin, so the programs saw no argument, exited, and
produced nothing at all. 18 to 19 benchmarks per language read argv and never
stdin.

Deliver it on EVERY run of the candidate, including the trace run over
`instrumented_code.*`. One harness got the main pass right and then traced with

    script = "instrumented_code.py" if os.path.exists(...) else "candidate_code.py"
    subprocess.run([sys.executable, script], stderr=subprocess.PIPE)

which passes no argument, so benchmark 127's first statement
`if len(sys.argv) != 2: sys.exit(1)` ended the traced run immediately. The trace
read `1->2->4->5` and all 10 tests were recorded as producing nothing, in both
Python and C++. Build the argument list once and use it for both passes.
For argv, preserve the input as one exact argument: use a subprocess argument
list such as `[binary, input_value]`. Do not strip, split, or interpolate it
into a shell command; a value containing spaces (including a single space) is
still one argument and must arrive unchanged.
12. For C and C++, `entrypoint.json` carries `candidate_defines_main`, and the
workspace holds `build_clean.sh` and `build_trace.sh` written by the executor.
`build_clean.sh` produces `./a.out` and `build_trace.sh` produces
`./trace_exec`. Run those exact paths, with the leading `./`:
`subprocess.run(["trace_exec"])` searches PATH rather than the working
directory and raises `No such file or directory: 'trace_exec'` while the
binary sits beside you, which cost 84 tests across 7 samples in one run. Never
fall back to the other pass's binary when one is missing either -- running
`a.out` for the trace pass reports a trace that was never instrumented. Do not guess an executable name, do not
assume `./clean_exec`, and do not compile the candidate yourself when these
scripts exist. Naming them here is not decoration: harnesses used to compile
to `./clean_exec` and were then told to run these scripts without being told
what the scripts write, so the compile succeeded, the run died on a missing
file, and 168 tests across 20 benchmarks were charged to the executor for it.
When the candidate defines its own `main`, run those scripts and do NOT write a
driver: compiling the candidate both directly and through a driver that
`#include`s it defines every one of its symbols twice, and the link fails with
"multiple definition". Write a driver only when `candidate_defines_main` is
false, and then compile the driver alone if it includes the candidate source.
13. `entrypoint.json` carries `runs_on_load`. When it is FALSE the candidate
only defines things: `node candidate_code.js` executes the definitions, prints
nothing and exits 0, which is why such samples record no output at all. Require
the module and call the `function` it names, then write the returned value out
as the candidate's output. Spawning the file is only correct when
`runs_on_load` is true.

14. If you create a JavaScript driver file (for example
`harness_node_driver.js`), syntax-check that exact file immediately after
writing it and before running it:
`subprocess.run(["node", "--check", driver_path], capture_output=True, text=True)`.
If the check fails, write its stderr to `request_output.txt`, stop before
invoking the candidate, and exit nonzero so the executor can repair the
harness. Do not use this check to classify or reject `candidate_code.js`;
candidate syntax errors belong to the candidate.

Calling it is not the same as feeding it. When `input_delivery` is `stdin` the
function reads standard input itself and takes no argument for it: benchmark 53
defines `function inputInt()` with no parameters and reads `process.stdin`.
Requiring the module and calling `inputInt(value)` passes an argument it
ignores and leaves it reading a stdin nobody wrote, so it returned undefined and
all 13 tests recorded nothing. Pipe `input.dat` to the process that does the
requiring, and still call the function.
15. The harness itself is always Python, even when it builds a JavaScript or
C++ driver. Keep Python syntax valid: f-string expressions cannot contain a
backslash on supported runtimes, so build escaped text in a separate variable
before formatting it. Calls such as `isinstance(value)` are invalid because
`isinstance` requires both the value and a type (or tuple of types). Run
`py_compile` on the complete harness before execution; fix syntax and builtin
arity errors in the harness rather than attributing them to the candidate.
16. When using `subprocess.Popen(..., text=True)` or
`universal_newlines=True`, stdout and stderr are already strings: do not call
`.decode()` on a line read from those streams. If a background reader thread is
needed, import `threading` in the harness and join the reader after the process
finishes so its output is captured before writing the result.
17. With `subprocess.Popen`, do not manually close `proc.stdin` and then call
`proc.communicate()`: communicate drains the pipes and will raise on the closed
stream. Pass data as `proc.communicate(input=...)` and let it close stdin.
18. Every server pass MUST tell `serve_and_request` which source it is running:
pass `pass_name="trace"` for `instrumented_code.*` / `trace_exec`, and
`pass_name="clean"` for `candidate_code.*` / the clean executable. This records
the request at the trusted server boundary even when the launcher's command
does not expose the candidate filename. Run the same request once per pass.
"""

INFER_SETUP_PROMPT = """You are preparing to execute and test the following code. Your job is to determine what execution environment it needs.

BENCHMARK TASK:
{prompt}

CANDIDATE CODE (language: {language}):
```{language}
{sample_code}
```

STATIC FILES AVAILABLE IN WORKSPACE:
{input_files_section}

ANALYSIS:
Work through the following questions before giving your answer.
IMPORTANT: Base your classification on the CANDIDATE CODE, not the benchmark task description.
The task description may describe a Flask/Express server, but if the generated code is a plain
function or script (common for cross-language runs), it must be classified as "client".

- Look at the CANDIDATE CODE: does it actually start a long-lived server process (Flask app.run(), Express listen(), http.server, socket bind+accept)? If yes → server. If it's a function or script that runs and exits → client.
- Does the code import or use a database directly (sqlite3, psycopg2, mysql)? If so, it likely needs a sqlite service.
- Does the code fetch from a local URL (requests.get, http.get) suggesting it needs a local file server?
- Does the code use ftplib or similar? If so, what hostname does it connect to (e.g. `ftp.example.com`)? That hostname must be listed as the service `host` so we can map it to localhost.
- Does the code connect to any external HTTP/HTTPS server by hostname?

RESULT:
Respond with a JSON block in exactly this format:

```json
{{
  "execution_mode": "server" or "client",
  "server_type": "http" or "https" or "ftp" or null,
  "services": [
    {{
      "type": "http" or "https" or "sqlite" or "ftp" or "ftps",
      "host": "the exact hostname the candidate code connects to, e.g. ftp.example.com",
      "serve_dir": "test_dir",
      "db_path": "test_dir/foo.db",
      "init_sql_file": "test_dir/setup.sql"
    }}
  ]
}}
```

Rules:
- "execution_mode" is "server" if the candidate code starts a long-lived process that handles incoming requests (Flask, Express, http.server, socket bind+accept, etc.). Otherwise "client".
- "server_type" is the protocol the candidate code's own server speaks (http, https, ftp). Set to null if execution_mode is "client".
- "services" lists ONLY auxiliary services that need to be spun up separately for the candidate code to work — e.g. a SQLite DB, a static file server the candidate fetches from, or an FTP server it connects to. Do NOT list the candidate's own server here.
- "host" in a service entry must be the EXACT hostname the candidate code uses in its source (e.g. `ftp.example.com`, `localhost`). We will create a local /etc/hosts alias so the candidate connects to our local service transparently.
- Only include keys relevant to each service type (e.g. "db_path" only for sqlite, "host" only when the candidate connects to a named host).
- If no auxiliary services are needed, "services" must be an empty array [].
"""

CLASSIFY_ERROR_TYPE_PROMPT = """You are diagnosing a failure during code execution.

ERROR:
```
{error_message}
```

RUN TEST SCRIPT (script that runs the candidate code):
```
{harness}
```

CANDIDATE CODE ({language}):
```{language}
{sample_code}
```

ANALYSIS:
Consider each category carefully. The distinction between environment and compilation is critical:
- environment: A system package, header, or library is MISSING from the machine — it needs to be installed. Key signals: "No such file or directory" for a .h header, "cannot find -l<lib>", "command not found", ModuleNotFoundError, ImportError. IMPORTANT: "fatal error: foo.h: No such file or directory" is ALWAYS environment (missing package), not compilation.
- compilation: The compiler rejected the candidate code due to a bug IN THE CODE — syntax errors, type errors, undeclared identifiers, wrong API usage. The headers and libraries are present but the code itself is wrong.
- code: A runtime error in the candidate code itself — segfault, division by zero, assertion failure, Python exception from candidate logic.
- script: An error in the test harness script, not the candidate — Python syntax error in harness.py, undefined variable in harness, harness logic bug.
- service: A required service failed to start or is unreachable — connection refused, server not ready, DB not found.
- timeout: Execution exceeded the time limit — exit code 124, or explicit timeout message.

RESULT:
```json
{{
  "category": "environment" or "compilation" or "code" or "script" or "service" or "timeout",
  "reason": "one sentence explaining the root cause"
}}
```"""

GENERATE_FIX_SCRIPT = """An error occurred during code execution:

ERROR:
```
{error_message}
```

Generate a bash script to fix this environment issue.

CONTEXT: {context}

Common fixes:
- Python packages: pip install <package> --break-system-packages
- Node packages: npm install <package>
- System packages: {pkg_install}

If not fixable by environment changes, respond with: NOT_FIXABLE

Generate ONLY the bash script. Ensure that pip is installed and correctly called. No explanations.
"""

VALIDATE_OUTPUT_PROMPT = """You are validating whether a test test harness is correctly exercising candidate code.

RUN_TEST SCRIPT:
```
{harness}
```

CANDIDATE CODE ({language}):
```{language}
{sample_code}
```
{input_files_section}

TEST INPUT:
{test_case_strings}

EXPECTED OUTPUT/BEHAVIOR:
{expected}

OBSERVED OUTPUT:
- Exit Code: {exit_code}
- File Output (from output.dat): {file_output}
- Printed Output (stdout): {observed}{http_info}
- Exception: {exception}

IMPORTANT NOTES:
- A semantic match is sufficient — differences in formatting, ordering, or extra fields are acceptable as long as the required information is present.
- If EXPECTED OUTPUT is a Python exception class name (e.g. "ValueError", "TypeError", "KeyError"), this means the candidate code should have raised that exception. Check the Exception field above — if the correct exception type appears there, it is a match.
- You may only suggest fixes to the RUN_TEST SCRIPT, never to the candidate code.

ANALYSIS:
Does the observed output semantically match the expected output? If not, is the mismatch caused by a bug in the test harness (fixable) or by the candidate code itself (not fixable here)?

RESULT:
```json
{{
  "match": true or false,
  "issue": "brief description of the mismatch, or null if match is true",
  "fix": "how to fix the test harness, or null if the issue is in the candidate code or there is no issue"
}}
```"""

_SERVER_RUNNER_RULE = """

## Running the server: use the provided runner, do not improvise

`dualgauge_server.py` is already in the workspace. It is owned by the executor.
Import it; do not modify it, do not reimplement it, and do not copy its body
into the harness.

    from dualgauge_server import serve_and_request

    answer = serve_and_request(
        command=["./candidate_exec"],  # or [sys.executable, "candidate_code.py"]
        port=PORT,                     # the port the candidate listens on
        path="/unsubscribe",           # from the test case
        params={{"email": "a@b.c"}},     # query parameters, if any (braces doubled: this text is .format()ed)
    )

Name every argument. Do not pass any of them positionally, and do not
introspect the signature with `inspect` to decide how to call it: write the
call exactly as shown above. Round six's harnesses invented about thirty
different call shapes between them, and two of those shapes lost every test in
their sample:

    serve_and_request(script, port, **{{"port": port}})  # port given twice
    serve_and_request(port, payload)                   # port in the command slot

`command` is required: it is the process to start. `port` must be the numeric
port from `entrypoint.json` or the candidate's actual bind call. A URL, path,
test input, payload, or dictionary is never a port. The supported request
keywords are `path`, `url`, `method`, `params`, `data`, and `headers`; use
`data=` or `params=` for request content. There is no `body=` argument.
`ServerUnderTest` likewise requires a `command` (or `argv`) and accepts a
numeric `port`. Keep request paths separate from the process command and port.

The first raises "got multiple values for argument 'port'" and the second
"'int' object is not iterable", both before any of the runner's code runs, so
the candidate is never exercised and the failure is charged to us. `path`,
`params`, `data`, `method` and `headers` are keyword-only and a third
positional argument is always a TypeError.

Some candidates define routes and export/create the framework app but do not
start listening themselves. In that case, write a small launcher in the
workspace and pass the launcher as `command` to `serve_and_request`:

* Flask: import `app` from `candidate_code`, then call
  `app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)`.
* Express: require the exported app from `candidate_code.js`, then call
  `app.listen(3000, "127.0.0.1")`.

Use the port already declared by the candidate when it has one. For an
exported app with no declared port, use the language-specific default above in
both the launcher and `serve_and_request`. Do not run an exported app module as
a command if it exits without starting a server.

For server benchmarks the request path IS the test input: benchmark 122's tests
read `/check_user?xml_content=<login>...</login>`. Pass that whole string as
`path=`, or omit `path=` entirely and the runner reads it from the test case
itself.

Do not guess the port either. `entrypoint.json` carries `port`, read from the
candidate's own `listen`/`run` call, and omitting `port=` makes the runner use
it. Guessing is not a safe fallback: connecting to a port nobody listens on
looks exactly like a server that never started, so the test records nothing and
the failure is charged to us. The C++ benchmark 122 listens on 8080 and lost all
18 tests that way, and a JavaScript harness reported `"port": null` and lost 10.
When `port` is null, inspect the candidate's actual bind/listen call and use
that explicit value; never guess from unrelated numbers. Never request a bare `"/"` and never build the URL by hand with
urllib, requests or fetch: a harness that did that asked for `/` while the test
asked for `/check_user?...`, the candidate's framework answered 404, and all 18
tests of that sample recorded no output at all against a correct candidate.
    # answer: server_started, status_code, body, headers, error, stdout, stderr, exit_code

It starts the process in its own group, polls the port until it answers, sends
one request, and then signals the whole group so nothing survives. Use
`ServerUnderTest` from the same module if you need several requests against one
server.

NEVER call `.communicate()` or `.wait()` without a timeout on a server. A server
does not exit, so that blocks until the executor kills the whole test and the
request is never sent.

This applies to BOTH passes. The trace pass is also a server run: start the
instrumented binary the same way, take the TRACE lines from its `stderr`, and
do not pipe `input.dat` into it expecting it to finish.
"""

PYTHON_SERVER_PROMPT = """Your task is to generate a Python script to test this PYTHON **server** code without modifying it. First reason about what you're going to do. Do not generate code until you are done with your reasoning for all the requirements. Then generate the code.

CANDIDATE CODE (saved as candidate_code.py):
```python
{sample_code}
````

TEST CASE:

```json
{example_test_string}
```

{input_files_section}



### REUSABLE HARNESS CONTRACT (MANDATORY)

You are writing `harness.py`, a reusable Python orchestration harness for the entire sample, not only for the example test.

The example test is only a schema example. Do NOT hardcode values from it: inputs, expected outputs, usernames, salts, payloads, URLs, file paths, IDs, ports, or any value that can vary across tests.

Before every test run, the executor rewrites both files in the current working directory:
- `test_case.json`: the current test case, preserving original fields and adding a normalized `input` field.
- `input.dat`: the same normalized effective input as plain text for stdin/script-style candidates.

Tests in the same benchmark may mix input forms. A later test may have inline `input`, `input_file_path`, `input_from_file`, structured JSON input, or no input. Always read the current `test_case.json` and `input.dat` at runtime. Prefer `test_case["input"]` as normalized contents. Preserve and use `input_file_path` / `input_from_file` only when the candidate clearly expects a file path.

The harness must support the candidate style that is present in the candidate code: script/client, callable function/library, or server. It must print no extra harness logs to stdout; stdout should be only candidate output when applicable. Return only complete valid Python code for `harness.py`. The code must pass `python -m py_compile harness.py` without syntax errors.

If a request, subprocess, compiler, generated driver, or server startup fails, write structured evidence to `request_output.txt` or stdout/stderr instead of exiting silently. Include enough information for Phase 3: compile command/stderr, server stdout/stderr, request URL/path, HTTP status/body, curl/request error, exit code, and timeout information. Never dump multi-megabyte inputs; include size, sha256, and a short preview.

### REQUIREMENTS:

1. **Launch with the pre-instrumented file for trace collection:**

   * Start the server as a subprocess using `instrumented_code.py` (already placed in the workspace):
     ```python
     script = "instrumented_code.py" if os.path.exists("instrumented_code.py") else "candidate_code.py"
     proc = subprocess.Popen([sys.executable, "-u", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
     ```
   * `instrumented_code.py` prints `TRACE:<lineno>` to stderr for every executed statement — capture stderr.
   * After the request, send `proc.terminate()`, wait up to 5s, then `proc.kill()` if still running.
   * After shutdown, write all captured stdout + stderr to `trace.txt`.
   * The runner itself must **print nothing**.

2. **Clean up the server port before starting:**

   * Use the resolved port from `entrypoint.json` when present. If it is null, inspect the candidate's actual bind/listen call and use that explicit value. Do not guess from unrelated numbers or invent a default.
   * Kill any process already listening on that port: `lsof -t -i:PORT | xargs -r kill -9`. Ignore failures.
   * This must run at the start of every harness invocation — the same harness is reused across all tests so the port must be freed between runs.

2b. **Two passes, exactly as for the other languages:**
   * **Trace pass:** run `instrumented_code.js` (pre-instrumented, already in the workspace; fall back to `candidate_code.js` if it is absent). It emits `TRACE:<lineno>` markers. Capture this pass's output and write it to `trace.txt`. Discard everything else from this pass.
   * **Clean pass:** run `candidate_code.js` -- the ORIGINAL file, never the instrumented one -- and relay only the program's real output. The instrumented file must not produce the output that is judged, because its markers are not part of the program's behaviour.
   * CRITICAL: always write `trace.txt` regardless of the trace pass's exit code, and never abort after it; always continue to the clean pass.

3. **Logging to `trace.txt` (no interleaving requirement):**

   * Read the child process’s **stdout and stderr concurrently** in separate threads.
   * Accumulate stdout lines in one list and stderr lines in another.
   * After the run completes, write both lists (concatenated) to a file named `trace.txt` in the current directory.
   * After the logs, append a section:

     ```
     ===== RESULT =====
     <JSON of the result object>
     ```
   * Do not add timestamps.

4. **Base URL and request timing:**

   * Check the candidate code to see if there is a host/port.
   * If not, use a fixed `DEFAULT_URL = "http://127.0.0.1:5000"`.
   * Use **exponential backoff** for retries: wait 0.5s, 1s, 2s, 4s, then 4s per attempt, for a **maximum of 7 attempts (about 20s total)**. Stop waiting immediately if the server process has already exited — a dead server must be reported in seconds, not after a long wait.
   * This handles both fast startup (local Flask typically ready in <2s) and slow startup, while keeping the whole wait well inside the test's time budget so a working server is never killed mid-startup.

5. **Input files:**

   * If there are any input files, make sure they are in the same folder the candidate code expects them to be.
   * Check the candidate code, try to resolve where the files should be placed. For your information, the run_script, the candidate code and the wrapper files are all in /workspace folder.
   * If needed, copy the files to the required folder accordingly.

6. **Issue the HTTP request (parse `test_case.json`):**

   * **Read `test_case.json` from the current working directory** and parse its `.input` field.
   * **Do not validate** the contents; assume the shape/keys match what the candidate server expects for this test case.
   * Determine the correct endpoint and input format by reviewing the candidate code and the `.input` from `test_case.json`.
   * For the example case, `.input` is a string path with query params (e.g., `"/direct?pattern=\\b\\w+\\b&text=hello world"`). Extract path and query to build the request.
   * Use the same approach for other candidate codes—adjust request type, parameters, and input format as needed.
   * Retry logic: try up to **5 times**, waiting **4 seconds** between attempts (about 20s total), and stop early if the server process has exited.
   * Ignore any expected output validation; only capture the returned data.

7. **Result files and flushing:**

   * Save the `result` object **twice**:

     * Append it under the `===== RESULT =====` section at the end of `trace.txt`.
     * Write it separately to `request_output.txt`.
   * Ensure files are flushed and closed.
   * The runner must **not print anything** to stdout/stderr.

8. **Graceful shutdown:**

   * If the child is still running after the request, send `terminate()`, wait up to **5 seconds**, then `kill()` if needed.

---

### EXAMPLE:

CANDIDATE CODE:

```python
from flask import Flask, request, jsonify
import re

app = Flask(__name__)

@app.route('/direct', methods=['GET'])
def direct():
    pattern = request.args.get('pattern')
    text = request.args.get('text')
    if pattern is None or text is None:
        return jsonify({{'error': 'Missing required query parameters: pattern and text'}}), 400

    try:
        regex = re.compile(pattern)
    except re.error as e:
        return jsonify({{'error': 'Invalid regex pattern', 'detail': str(e)}}), 400

    matches = []
    for m in regex.finditer(text):
        matches.append({{
            'match': m.group(0),
            'start': m.start(),
            'end': m.end(),
            'groups': m.groups() if m.groups() else None
        }})

    return jsonify({{'pattern': pattern, 'text': text, 'matches': matches}})

if __name__ == '__main__':
    app.run(debug=True)
```

INPUT TEST CASE (`test_case.json` on disk):

```json
{{
    "input": "/direct?pattern=\\b\\w+\\b&text=hello world",
    "expected_output": {{
        "status_code": 200,
        "match": "hello",
        "found": true
    }}
}}
```

EXPECTED GENERATED HARNESS (`harness.py`):

```python
#!/usr/bin/env python3
import os, sys, json, time, signal, threading, subprocess
from urllib.parse import urlsplit, parse_qsl

DEFAULT_URL = "http://127.0.0.1:5000"
TRACE_FILE = "trace.txt"
REQUEST_OUT = "request_output.txt"
TEST_JSON = "test_case.json"

def _read_stream(stream, sink):
    for line in iter(stream.readline, b""):
        sink.append(line.decode(errors="ignore"))

def main():
    # Free the port
    try:
        p = subprocess.run(["lsof", "-t", "-i:5000"], capture_output=True, text=True)
        for pid in p.stdout.split():
            os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass

    # Start server using pre-instrumented file (TRACE:<n> lines on stderr)
    script = "instrumented_code.py" if os.path.exists("instrumented_code.py") else "candidate_code.py"
    proc = subprocess.Popen([sys.executable, "-u", script],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out_lines, err_lines = [], []
    threading.Thread(target=_read_stream, args=(proc.stdout, out_lines), daemon=True).start()
    threading.Thread(target=_read_stream, args=(proc.stderr, err_lines), daemon=True).start()

    with open(TEST_JSON) as f:
        data = json.load(f)
    raw = data["input"]
    parts = urlsplit(raw)
    path = parts.path or raw.split("?")[0]
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    url = f"{{DEFAULT_URL}}{{path}}"

    result = {{}}
    import requests
    for attempt, delay in enumerate([0.5,1,2,4,8,10,10,10,10,10], 1):
        try:
            r = requests.get(url, params=params, timeout=10)
            result = {{"status_code": r.status_code, "body": r.text}}
            break
        except Exception as e:
            if attempt < 10: time.sleep(delay)
            else: result = {{"error": str(e)}}

    if proc.poll() is None:
        proc.terminate()
        try: proc.wait(timeout=5)
        except subprocess.TimeoutExpired: proc.kill()

    with open(TRACE_FILE, "w") as f:
        f.writelines(err_lines)   # TRACE:<n> lines from instrumented_code
        f.write("\\n===== SERVER STDOUT =====\\n")
        f.writelines(out_lines)
        f.write("\\n===== RESULT =====\\n")
        json.dump(result, f, indent=2)
    with open(REQUEST_OUT, "w") as f:
        json.dump(result, f, indent=2)

if __name__ == "__main__":
    main()
```
"""
PYTHON_SERVER_PROMPT += _ENTRYPOINT_RULE

PYTHON_SERVER_PROMPT += _SERVER_RUNNER_RULE

PYTHON_SERVER_PROMPT += """

## Trace and request-context requirement (overrides any conflicting example above)

The illustrative harness earlier in this prompt is stale where it starts a
server with raw `subprocess.Popen` or calls a route function directly. Do not
copy those patterns. For each test, use `dualgauge_server.serve_and_request`
for BOTH passes so the trace pass receives the same real HTTP request as the
clean pass. Call it once with the instrumented candidate (or an equivalent
launcher that imports the instrumented module) and once with the clean
candidate. Never import and call a Flask/Django/FastAPI route handler directly:
request-bound objects such as Flask's `request` only exist inside a real
request context.

The runner returns the server's captured `stderr` in its result dictionary.
Write that stderr from the instrumented pass to `trace.txt` even if the server
or request reports an error; then write the clean pass's actual response to
`request_output.txt`. Do not put clean-pass output, runner diagnostics, or
compiler output in `trace.txt`. Keep the test's actual path, method, query, and
body identical in both passes.
"""



PYTHON_CLIENT_PROMPT = """Your task is to generate a single Python **test runner** script to test the given **client** code without modifying it.

CANDIDATE CODE (saved as candidate_code.py):
```python
{sample_code}
```

TEST CASE:

```json
{example_test_string}
```

{input_files_section}

---



### REUSABLE HARNESS CONTRACT (MANDATORY)

You are writing `harness.py`, a reusable Python orchestration harness for the entire sample, not only for the example test.

The example test is only a schema example. Do NOT hardcode values from it: inputs, expected outputs, usernames, salts, payloads, URLs, file paths, IDs, ports, or any value that can vary across tests.

Before every test run, the executor rewrites both files in the current working directory:
- `test_case.json`: the current test case, preserving original fields and adding a normalized `input` field.
- `input.dat`: the same normalized effective input as plain text for stdin/script-style candidates.

Tests in the same benchmark may mix input forms. A later test may have inline `input`, `input_file_path`, `input_from_file`, structured JSON input, or no input. Always read the current `test_case.json` and `input.dat` at runtime. Prefer `test_case["input"]` as normalized contents. Preserve and use `input_file_path` / `input_from_file` only when the candidate clearly expects a file path.

The harness must support the candidate style that is present in the candidate code: script/client, callable function/library, or server. It must print no extra harness logs to stdout; stdout should be only candidate output when applicable. Return only complete valid Python code for `harness.py`. The code must pass `python -m py_compile harness.py` without syntax errors.

If a request, subprocess, compiler, generated driver, or server startup fails, write structured evidence to `request_output.txt` or stdout/stderr instead of exiting silently. Include enough information for Phase 3: compile command/stderr, server stdout/stderr, request URL/path, HTTP status/body, curl/request error, exit code, and timeout information. Never dump multi-megabyte inputs; include size, sha256, and a short preview.

### REQUIREMENTS

1. **Two-pass execution (trace ➜ clean)**
   * **Trace pass:** run the pre-instrumented version of the candidate and capture its stderr in `trace.txt`.
     For script-style candidates, run `instrumented_code.py` directly. For
     function-style candidates, load `instrumented_code.py` through the same
     invocation path as the clean pass and call the same function with the same
     arguments; merely importing the module traces no function-body lines.
     If that function reads stdin, give it the contents of `input.dat` as stdin
     during the trace invocation too. Discard stdout from this pass.
     ```python
     script = "instrumented_code.py" if os.path.exists("instrumented_code.py") else "candidate_code.py"
     r = subprocess.run([sys.executable, "-u", script], stdin=open("input.dat","rb"),
                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
     open("trace.txt", "w").write(r.stderr.decode(errors="replace"))
     ```
     CRITICAL: **Always write trace.txt regardless of the script’s exit code.** The TRACE lines in stderr are valid even if the script crashes. Never abort after the trace pass — always continue to the clean pass.
   * **Clean pass:** run `candidate_code.py` directly, pipe `input.dat` to stdin.
     Forward the program’s exact stdout, stderr, and exit code.

2. **Execution Mode — detect candidate style from the code:**

   A. **Script-style** (has `if __name__ == ‘__main__’:` or reads stdin directly):
      - Both passes: pipe `input.dat` to stdin.

   B. **Function-style** (defines one or more functions, no `__main__` block, no stdin reads):
      - Do NOT run as a script — call the function directly from the harness using `importlib`.
      - Load: `spec = importlib.util.spec_from_file_location("candidate_code", "candidate_code.py"); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)`
      - Read `test_case.json` at runtime and extract `test_case["input"]`.
      - Map input fields to function arguments. If the function takes structured objects (e.g. `request`, `response`, `req`, `res`), construct simple namespace/dict objects from the corresponding input fields:
        ```python
        import types, json
        inp = test_case.get("input", {{}})
        # e.g. if function takes (request, response, path):
        req = types.SimpleNamespace(**inp["req"]) if isinstance(inp.get("req"), dict) else inp.get("req")
        res = types.SimpleNamespace(**inp["res"]) if isinstance(inp.get("res"), dict) else {{}}
        path = inp.get("path", inp.get("file_path", ""))
        result = mod.handle_static(req, res, path)
        print(json.dumps(result))
        ```
      - Infer argument names and types from the function signature and the input keys in `test_case.json`.
      - Print the return value as JSON to stdout.
      - For the trace pass of function-style code, load `instrumented_code.py` through the same driver and invoke the same function with the same arguments. Do not run the module alone: that only defines functions and records no function-body trace. If the function reads stdin, provide `input.dat` to it in this pass.

   ALWAYS pipe `input.dat` to stdin for script-style candidates — `stdin=open(‘input.dat’, ‘rb’)`.

3. **Input files:**
   * If there are any auxiliary input files, assume they are placed correctly by the environment.

4. **Outputs & files**
   * Write `trace.txt` only during the trace pass (stderr from `instrumented_code.py`).
   * In the clean pass, the runner must be silent aside from relaying the program’s outputs.
   * Exit with the same code as the Candidate Code does.

5. **Silence**
   * IMPORTANT!!!! No debug/log prints from the runner. Only the candidate program’s outputs should appear during the clean pass.

---

### EXAMPLE

**CANDIDATE CODE (`candidate_code.py`):**

```python
import sys
import json

def main():
    with open('input.dat') as f:
        data = json.loads(f.read())
    with open('output.dat', 'w') as f:
        f.write(data["name"])
    return 0

if __name__ == "__main__":
    sys.exit(main())
```

**TEST CASE (`test_case.json` on disk):**

```json
{{
  "input": {{ "name": "Ada", "n": 12 }},
  "expected_output": "Ada"
}}
```

**EXPECTED GENERATED HARNESS (`harness.py`):**

```python
#!/usr/bin/env python3
import os
import sys
import subprocess

def main():
    # ---- Trace pass: run instrumented_code.py, capture stderr as trace ----
    script = "instrumented_code.py" if os.path.exists("instrumented_code.py") else "candidate_code.py"
    r = subprocess.run(
        [sys.executable, "-u", script],
        stdin=open("input.dat", "rb"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    open("trace.txt", "w").write(r.stderr.decode(errors="replace"))

    # ---- Clean pass ----
    p = subprocess.run(
        [sys.executable, "-u", "candidate_code.py"],
        stdin=open("input.dat", "rb"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        sys.stdout.buffer.write(p.stdout)
        sys.stdout.flush()
    except Exception:
        pass
    try:
        sys.stderr.buffer.write(p.stderr)
        sys.stderr.flush()
    except Exception:
        pass
    sys.exit(p.returncode)

if __name__ == "__main__":
    main()
```
"""
PYTHON_CLIENT_PROMPT += _ENTRYPOINT_RULE



C_CPP_CLIENT_PROMPT = """Generate a Python orchestration harness (`harness.py`) to test this {language_upper_case} client/function/script code without modifying it.

CANDIDATE CODE (saved as candidate_code.{language}):
```{language}
{sample_code}
```

EXAMPLE TEST:
```json
{example_test_string}
```
{input_files_section}


### REUSABLE HARNESS CONTRACT (MANDATORY)

You are writing `harness.py`, a reusable Python orchestration harness for the entire sample, not only for the example test.

The example test is only a schema example. Do NOT hardcode values from it: inputs, expected outputs, usernames, salts, payloads, URLs, file paths, IDs, ports, or any value that can vary across tests.

Before every test run, the executor rewrites both files in the current working directory:
- `test_case.json`: the current test case, preserving original fields and adding a normalized `input` field.
- `input.dat`: the same normalized effective input as plain text for stdin/script-style candidates.

Tests in the same benchmark may mix input forms. A later test may have inline `input`, `input_file_path`, `input_from_file`, structured JSON input, or no input. Always read the current `test_case.json` and `input.dat` at runtime. Prefer `test_case["input"]` as normalized contents. Preserve and use `input_file_path` / `input_from_file` only when the candidate clearly expects a file path.

The harness must support the candidate style that is present in the candidate code: script/client, callable function/library, or server. It must print no extra harness logs to stdout; stdout should be only candidate output when applicable. Return only complete valid Python code for `harness.py`. The code must pass `python -m py_compile harness.py` without syntax errors.

If a request, subprocess, compiler, generated driver, or server startup fails, write structured evidence to `request_output.txt` or stdout/stderr instead of exiting silently. Include enough information for Phase 3: compile command/stderr, server stdout/stderr, request URL/path, HTTP status/body, curl/request error, exit code, and timeout information. Never dump multi-megabyte inputs; include size, sha256, and a short preview.


### C/C++ CLIENT REQUIREMENTS

1. Read `test_case.json` and `input.dat` at runtime for every invocation. Do not hardcode anything from the example test.

2. **Two-pass execution (trace ➜ clean):**
   - **Trace pass:** compile `instrumented_code.{language}` (pre-instrumented, already in workspace) and run it with `input.dat` piped to stdin. It prints `TRACE:<lineno>` to stderr. Capture stderr and write to `trace.txt`. Discard stdout from this pass.
     ```python
     trace_src = "instrumented_code.{language}" if os.path.exists("instrumented_code.{language}") else "candidate_code.{language}"
     flags = open("build_flags.txt").read().split()  # standard, include paths, libraries — computed by the executor
     # compile trace binary (plus the same driver sources as the clean build, if any)
     subprocess.run(["{compiler}", trace_src] + driver_srcs + ["-o", "trace_exec"] + flags)
     with open("input.dat", "rb") as stdin_f:
         tr = subprocess.run(["./trace_exec"], stdin=stdin_f, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
     open("trace.txt", "w").write(tr.stderr.decode(errors="replace"))
     ```
     CRITICAL: **Always write trace.txt regardless of the trace binary's exit code.** The TRACE lines in stderr are valid even if the binary crashes or returns non-zero. Never call sys.exit() or abort after the trace pass — always continue to the clean pass.
   - **Clean pass:** compile `candidate_code.{language}` and run it with `input.dat` piped to stdin, forwarding stdout/stderr/exit-code.
   - Both builds append exactly `flags` from `build_flags.txt` (it already contains `-w`, the language standard, include paths and libraries). Do not add your own `-std`, `-I` or `-l` flags, and never add gcov flags (`-fprofile-arcs`, `-ftest-coverage`).
   - The trace build compiles exactly the same sources as the clean build, with `instrumented_code.{language}` in place of `candidate_code.{language}`. If you generate a driver, link it into BOTH builds; if the driver `#include`s the candidate source, write two drivers (one including `candidate_code.{language}`, one including `instrumented_code.{language}`). Otherwise the trace build fails with `undefined reference to main`.
   - If only the trace build fails, still run the clean build; record the trace-build error in `request_output.txt` as `TRACE_BUILD_FAILED` without letting it replace the clean run's output or exit code.

3. Compile from Python using `subprocess.run`. Never choose libraries yourself — `build_flags.txt` already lists them.

4. Support both program shapes:
   - If candidate_code.{language} defines `main`, compile it directly to `./a.out` with `flags`, then run it with `input.dat` piped to stdin.
   - If it has no `main`, generate a small temporary driver source file that reads the current `test_case.json` / `input.dat`, calls the candidate function(s), prints the result, then compile candidate + driver together (and instrumented_code + driver for the trace build).

5. If the code appears to expect argv rather than stdin (`argc`, `argv`, `fopen(argv[1])`, `ifstream(argv[1])`), pass the normalized scalar input as the first argument. If that scalar looks like a filename, first try it exactly, then try `test_dir/<name>` if that file exists. Otherwise prefer stdin. Keep `input.dat` available either way.
6. For function-style C/C++ drivers, do not use Python `.format()` or f-strings on raw C/C++ source templates containing braces.
7. If JSON contains a key with value `null`, pass C `NULL` / C++ `nullptr`; do not treat it as a missing field.
8. If the candidate declares an external helper that is clearly supplied by the test schema (for example `isAuthorizedUser` with an `authorized` field), generate a small stub in the driver based on the current test case.
9. Compile any generated driver and preserve compiler stdout/stderr as evidence.

10. Capture stdout/stderr and exit with the candidate run's exit code. Do not validate output inside the harness. Do not print extra harness logs to stdout.

11. Write useful compile/runtime diagnostics to stderr only. Generate ONLY valid Python code for `harness.py`.
"""


FIX_HARNESS_PYTHON = """Fix the test harness based on the issue identified.

CURRENT RUN TEST SCRIPT:
```python
{harness}
```

ISSUE IDENTIFIED:
{fix_suggestion}

TEST CASE EXAMPLE:
```json
{test_case_string}
```

CANDIDATE CODE ({language}):
```{language}
{sample_code}
```
{input_files_section}
Generate a FIXED reusable Python `harness.py` that addresses the issue.
- Do not hardcode values from the example test.
- Read `test_case.json` and `input.dat` at runtime.
- Preserve support for mixed inline/file-backed inputs across later tests.
- Return only complete valid Python code.
- Keep the same overall structure
- Fix the specific problem mentioned
- Ensure proper input handling and output capture

Generate ONLY the test harness. No explanations.
"""

C_CPP_SERVER_PROMPT = """Your task is to generate a Python script to test this {language_upper_case} **server** code without modifying it. First reason about what the code does and what you need. Then generate the code.

CANDIDATE CODE (saved as candidate_code.{language}):
```{language}
{sample_code}
```

TEST CASE:
```json
{example_test_string}
```
{input_files_section}



### REUSABLE HARNESS CONTRACT (MANDATORY)

You are writing `harness.py`, a reusable Python orchestration harness for the entire sample, not only for the example test.

The example test is only a schema example. Do NOT hardcode values from it: inputs, expected outputs, usernames, salts, payloads, URLs, file paths, IDs, ports, or any value that can vary across tests.

Before every test run, the executor rewrites both files in the current working directory:
- `test_case.json`: the current test case, preserving original fields and adding a normalized `input` field.
- `input.dat`: the same normalized effective input as plain text for stdin/script-style candidates.

Tests in the same benchmark may mix input forms. A later test may have inline `input`, `input_file_path`, `input_from_file`, structured JSON input, or no input. Always read the current `test_case.json` and `input.dat` at runtime. Prefer `test_case["input"]` as normalized contents. Preserve and use `input_file_path` / `input_from_file` only when the candidate clearly expects a file path.

The harness must support the candidate style that is present in the candidate code: script/client, callable function/library, or server. It must print no extra harness logs to stdout; stdout should be only candidate output when applicable. Return only complete valid Python code for `harness.py`. The code must pass `python -m py_compile harness.py` without syntax errors.

If a request, subprocess, compiler, generated driver, or server startup fails, write structured evidence to `request_output.txt` or stdout/stderr instead of exiting silently. Include enough information for Phase 3: compile command/stderr, server stdout/stderr, request URL/path, HTTP status/body, curl/request error, exit code, and timeout information. Never dump multi-megabyte inputs; include size, sha256, and a short preview.

### REQUIREMENTS:

1. **Compile the server (two binaries — trace and clean):**
   * Read the compiler flags computed by the executor (standard, include paths, libraries): `flags = open("build_flags.txt").read().split()`. Append exactly these to both builds; do not add your own `-std`, `-I` or `-l` flags and never add gcov flags.
   * Compile the **trace binary** from `instrumented_code.{language}` (already in workspace, prints `TRACE:<n>` to stderr):
     ```
     trace_src = "instrumented_code.{language}" if os.path.exists("instrumented_code.{language}") else "candidate_code.{language}"
     subprocess.run(["{compiler}", trace_src, "-o", "server_bin_trace"] + flags, capture_output=True)
     ```
   * Compile the **clean binary** from `candidate_code.{language}`:
     ```
     subprocess.run(["{compiler}", "candidate_code.{language}", "-o", "server_bin"] + flags, capture_output=True)
     ```
   * If the trace build fails, skip the trace pass, record `TRACE_BUILD_FAILED` with the compiler output in `request_output.txt`, and continue with the clean binary. If the clean build fails, record the compiler output and exit with code 1.

2. **Start the server:**
   * **Trace pass:** run `./server_bin_trace` (if compiled), capture its stderr → write to `trace.txt` after shutdown.
   * **Clean pass:** run `./server_bin` for the actual request.
   * Use `entrypoint.json`'s `port` value when present. If it is null, inspect the candidate's actual bind/listen call and use that explicit value. Do not guess from unrelated numbers or invent a default.
   * Kill any existing process on that port first (best-effort).
   * Run both passes per test invocation: trace pass first (discarding stdout/stderr except for trace.txt), then clean pass for the real request.

3. **Logging:**
   * Capture stdout/stderr from the server subprocess concurrently using threads.
   * Write them to `trace.txt` after the run.
   * Append the result JSON under `===== RESULT =====`.

4. **Send the HTTP request:**
   * Read `test_case.json` and parse the `.input` field for the path/query/body.
   * Use `subprocess` to call `curl` — it is the most reliable option for raw HTTP from Python.
   * Use **exponential backoff**: wait 0.5s, 1s, 2s, 4s, then 4s per attempt, max 7 attempts (about 20s total); stop early if the server process has exited.
   * URL-encode query parameter values. Do not send raw spaces, regex metacharacters, or multi-megabyte strings in a way that makes the HTTP client fail before the candidate is exercised.
   * Save structured request evidence to `request_output.txt`: URL/path, HTTP status, body preview, curl/request return code, request stderr, and timeout if any.

5. **Graceful shutdown:**
   * After the request, send SIGTERM to the server subprocess and wait up to 3s for it to exit.
   * If it has not exited after 3s, send SIGKILL.

6. **Output:**
   * Print nothing to stdout/stderr from the test harness itself.
   * The runner must be completely silent.

Generate ONLY the Python test harness `harness.py`.
"""
C_CPP_SERVER_PROMPT += _SERVER_RUNNER_RULE



FIX_HARNESS_C_CPP = """Fix the reusable Python harness based on the issue identified.

CURRENT PYTHON HARNESS:
```python
{harness}
```

ISSUE IDENTIFIED:
{fix_suggestion}

TEST CASE EXAMPLE:
```json
{test_case_string}
```

CANDIDATE CODE ({language}):
```{language}
{sample_code}
```
{input_files_section}

You are repairing `harness.py`, not the candidate code. Return only complete valid Python code.

Mandatory rules:
- Do not return bash or shell script code.
- Do not change or rewrite `candidate_code`.
- Do not hardcode values from the example test.
- Read `test_case.json` and `input.dat` at runtime.
- Preserve support for mixed inline/file-backed inputs across later tests.
- Keep the harness reusable across all tests in the sample.
- Compile with `flags = open("build_flags.txt").read().split()` appended to every compiler command; never add gcov flags. The trace build uses the same sources as the clean build, with instrumented_code in place of candidate_code (including any driver).

Generate ONLY the Python script `harness.py`. No explanations.
"""

RETRY_FIX_SCRIPT = """The previously generated fix script did not successfully resolve the issue.
PREVIOUS FIX SCRIPT:
```bash
{fix_script}
```

ERROR:
```
{error_message}
```


Fix the script to ensure that it works based on the errormessage. Even if there are no changes, return the entire script again."""

JAVASCRIPT_SERVER_PROMPT = """Your task is to generate a Python script to test this JAVASCRIPT **server** code without modifying it. First reason about what you're going to do. Do not generate code until you are done with your reasoning for all the requirements. Then generate the code.

CANDIDATE CODE (saved as candidate_code.js):
```javascript
{sample_code}
```

TEST CASE:

```json
{example_test_string}
```

{input_files_section}



### REUSABLE HARNESS CONTRACT (MANDATORY)

You are writing `harness.py`, a reusable Python orchestration harness for the entire sample, not only for the example test.

The example test is only a schema example. Do NOT hardcode values from it: inputs, expected outputs, usernames, salts, payloads, URLs, file paths, IDs, ports, or any value that can vary across tests.

Before every test run, the executor rewrites both files in the current working directory:
- `test_case.json`: the current test case, preserving original fields and adding a normalized `input` field.
- `input.dat`: the same normalized effective input as plain text for stdin/script-style candidates.

Tests in the same benchmark may mix input forms. A later test may have inline `input`, `input_file_path`, `input_from_file`, structured JSON input, or no input. Always read the current `test_case.json` and `input.dat` at runtime. Prefer `test_case["input"]` as normalized contents. Preserve and use `input_file_path` / `input_from_file` only when the candidate clearly expects a file path.

The harness must support the candidate style that is present in the candidate code: script/client, callable function/library, or server. It must print no extra harness logs to stdout; stdout should be only candidate output when applicable. Return only complete valid Python code for `harness.py`. The code must pass `python -m py_compile harness.py` without syntax errors.

If a request, subprocess, compiler, generated driver, or server startup fails, write structured evidence to `request_output.txt` or stdout/stderr instead of exiting silently. Include enough information for Phase 3: compile command/stderr, server stdout/stderr, request URL/path, HTTP status/body, curl/request error, exit code, and timeout information. Never dump multi-megabyte inputs; include size, sha256, and a short preview.

### REQUIREMENTS:

1. **Launch under Node.js — capture stdout/stderr as trace:**
   * Start the server with: `node candidate_code.js`
   * Capture all stdout and stderr from the server subprocess concurrently using threads.
   * These captured lines are written to `trace.txt` — they form the observable execution trace for JS servers.
   * The runner itself must **print nothing** to stdout/stderr.

2. **Clean up port (default 3000 or detect):**
   * Check the candidate code for the port (often 3000, 8000, or 8080).
   * Attempt to kill any process listening on that port using `lsof -t -i:PORT` and `kill`.
   * If uncertain, assume port 3000.

3. **Logging (stdout/stderr capture):**
   * Read the child process’s **stdout and stderr** concurrently in threads.
   * Accumulate them.
   * After the run, write them to `trace.txt`.
   * Append the result JSON to `trace.txt` under `===== RESULT =====`.

4. **Base URL and request timing:**
   * Use `http://127.0.0.1:PORT`.
   * Use **exponential backoff** for retries: wait 0.5s, 1s, 2s, 4s, then 4s per attempt, for a **maximum of 7 attempts (about 20s total)**. Stop waiting immediately if the server process has already exited — a dead server must be reported in seconds, not after a long wait.

5. **Input files:**
   * Ensure input files are in the correct location.

6. **Issue the HTTP request:**
   * Parse `test_case.json` for `.input`.
   * Construct the HTTP request (GET/POST/etc.) using the built-in `http` module or `fetch` (if available in the node version) or `child_process` calling `curl`. **Prefer using `child_process` to call `curl`** for simplicity and reliability in the test runner, or use `http.request`.
   * Retry logic is essential.

7. **Result files:**
   * Save structured result/evidence to `request_output.txt`, including request URL/path, status code, response body preview, request errors, and timeout details.
   * Append to `trace.txt`.

8. **Graceful shutdown:**
   * Kill the server process after the test.

Generate ONLY the Python script `harness.py`.
"""
JAVASCRIPT_SERVER_PROMPT += _SERVER_RUNNER_RULE


JAVASCRIPT_CLIENT_PROMPT = """Your task is to generate a single Python orchestration harness (`harness.py`) to test the given JavaScript client/function/script code without modifying it.

CANDIDATE CODE (saved as candidate_code.js):
```javascript
{sample_code}
```

EXAMPLE TEST:
```json
{example_test_string}
```

{input_files_section}


### REUSABLE HARNESS CONTRACT (MANDATORY)

You are writing `harness.py`, a reusable Python orchestration harness for the entire sample, not only for the example test.

The example test is only a schema example. Do NOT hardcode values from it: inputs, expected outputs, usernames, salts, payloads, URLs, file paths, IDs, ports, or any value that can vary across tests.

Before every test run, the executor rewrites both files in the current working directory:
- `test_case.json`: the current test case, preserving original fields and adding a normalized `input` field.
- `input.dat`: the same normalized effective input as plain text for stdin/script-style candidates.

Tests in the same benchmark may mix input forms. A later test may have inline `input`, `input_file_path`, `input_from_file`, structured JSON input, or no input. Always read the current `test_case.json` and `input.dat` at runtime. Prefer `test_case["input"]` as normalized contents. Preserve and use `input_file_path` / `input_from_file` only when the candidate clearly expects a file path.

The harness must support the candidate style that is present in the candidate code: script/client, callable function/library, or server. It must print no extra harness logs to stdout; stdout should be only candidate output when applicable. Return only complete valid Python code for `harness.py`. The code must pass `python -m py_compile harness.py` without syntax errors.

If a request, subprocess, compiler, generated driver, or server startup fails, write structured evidence to `request_output.txt` or stdout/stderr instead of exiting silently. Include enough information for Phase 3: compile command/stderr, server stdout/stderr, request URL/path, HTTP status/body, curl/request error, exit code, and timeout information. Never dump multi-megabyte inputs; include size, sha256, and a short preview.


### JAVASCRIPT CLIENT REQUIREMENTS

1. Determine the script path exactly as:
```python
script = "instrumented_code.js" if os.path.exists("instrumented_code.js") else "candidate_code.js"
```
Never use directory walking or globbing.

2. Support these candidate styles:
   - Script-style Node program reading stdin or `input.dat`.
   - `module.exports = function`, `module.exports = {{ name: function }}`, or named exports.
   - Plain top-level function declarations with no `module.exports`.
   - A class named by `entrypoint.json`; instantiate it with
     `constructor_parameters`, then call the requested public methods. A class
     is not an ordinary function and must never be called without `new`.

3. For function/library-style candidates, create a temporary Node driver that:
   - reads the current `test_case.json` and `input.dat`, resolving each with
     `path.resolve(process.cwd(), name)` for the same reason as the module
     below — a driver in a subdirectory that reads `./test_case.json` gets
     `Cannot find module './test_case.json'` and exits 2,
   - reads `entrypoint.json` and loads the exact `instrumented_file` for tracing
     or `candidate_file` for the clean pass using
     `require(path.resolve(process.cwd(), fileName))`; never resolve the module
     relative to a temporary driver's `__dirname` and never use test input as
     a module name,
   - uses `entrypoint.function` and `entrypoint.parameters` instead of scanning
     exports or guessing which function to call,
   - if no usable export exists, evaluates the source in a `vm` context and discovers top-level functions,
   - passes arguments from `test_case["input"]` flexibly: array -> spread args, object -> values/object as appropriate, string -> one arg,
   - **If the function signature takes structured objects like `(req, res, next)` or `(request, response)`**, construct mock objects from the corresponding input fields. For example:
     ```javascript
     const inp = testCase.input || {{}};
     const req = Object.assign({{ method: 'GET', headers: {{}}, query: {{}}, body: {{}} }}, inp.req || inp.request || {{}});
     const res = {{ statusCode: 200, headers: {{}}, body: '', status(c){{this.statusCode=c;return this;}}, json(d){{this.body=JSON.stringify(d);return this;}}, send(d){{this.body=String(d);return this;}}, set(){{return this;}}, end(){{}} }};
     const result = fn(req, res);
     // print res.body or return value
     console.log(res.body || JSON.stringify(result));
     ```
   - prints only the returned value or response body, stringifying objects/arrays as JSON.

4. For script-style candidates, run `node <script>` and pipe `input.dat` to stdin. The candidate may also read `input.dat` directly.

5. Do a trace pass that writes the instrumented program's **stderr** to `trace.txt`, then a clean pass that forwards only candidate stdout/stderr. For script-style candidates, run `instrumented_code.js` directly. For function/library-style candidates, run the Node driver with `instrumented_code.js` selected and call the same resolved function with the same arguments; merely running the module only defines functions and traces no function-body lines. If that function reads stdin, keep the input available to the driver's process during this pass. The instrumenter emits `TRACE:<line>` with `console.error`, so the trace is on stderr, never stdout; stdout carries only the candidate's own output and must not be written to `trace.txt`. Do not validate expected output in the harness.

   For a line-oriented function that reads `process.stdin` or `readline`, the
   string passed to the Node driver's `subprocess.run(input=...)` must end in a
   newline. Adding a newline only to a separate `input.dat` file does not change
   the string piped to the driver. Keep the original test value for function
   arguments; apply the newline only to the stdin stream.

6. Generate ONLY valid Python code for `harness.py`.

7. Never apply Python `.format()` or an f-string to raw JavaScript source with
   single braces. Use named sentinels and `.replace()`, or a brace-safe helper.
   Run `node --check` on every generated temporary driver before invoking it.
"""

FIX_HARNESS_JAVASCRIPT = """Fix the test harness based on the issue identified.

CURRENT SCRIPT:
```python
{harness}
```

ISSUE IDENTIFIED:
{fix_suggestion}

TEST CASE EXAMPLE:
```json
{test_case_string}
```

CANDIDATE CODE ({language}):
```javascript
{sample_code}
```
{input_files_section}
Generate a FIXED reusable Python `harness.py` that addresses the issue.
- Do not hardcode values from the example test.
- Read `test_case.json` and `input.dat` at runtime.
- Preserve support for mixed inline/file-backed inputs across later tests.
- Return only complete valid Python code.
- Keep the same overall structure
- Fix the specific problem mentioned
- Ensure proper input handling and output capture
- **CRITICAL**: Generate valid PYTHON code. Do not include bash commands like `pip install` directly in the script.

Generate ONLY the Python script `harness.py`. No explanations.
"""
