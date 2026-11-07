# Changelog

## Unreleased — executor evidence and fault attribution

This release is mostly about one question: when a test fails, whose fault is
it? The executor was charging the candidate for its own mistakes, in ways the
headline error rate could not see, because a failure the executor causes is
recorded as a candidate failure and the rate does not move.

**If you have results from the previous version, read
[Benchmark data](#benchmark-data) first.** Three benchmarks changed in ways
that affect what passes.

---

## Phase 2 — the executor

### What the executor tells the harness

`entrypoint.json` is how the executor states the facts a harness would
otherwise guess. It now carries:

- the **parameters** of the chosen function, not only its name — a name alone
  does not say how to call anything
- the **port** read from the candidate's own `listen`/`run` call
- whether loading the file **runs anything**, and for a class its constructor
  parameters and methods

The resolver also prefers what a test's input keys say over a function named
in the task prose, recognises a class as an entry point, and reads candidate
source with a single left-to-right scanner. That last one fixed a real bug:
comments were stripped before string literals, so the `//` inside
`"http://localhost:8080"` was taken for a line comment, the unterminated quote
then consumed the following lines, and the `listen` call vanished from the text
every detector reads.

### Executor-owned drivers

Where the call shape is unambiguous, the executor now invokes the candidate
itself rather than asking a model to write code that does it — fixed drivers
for plain functions, resolved classes, Flask and Express servers, Crow servers
and C/C++ mains.

The gating is deliberately conservative: classes, servers, stdin programs, ES
modules, destructured signatures and ambiguous argument shapes stay on the
generated path, and a sample is refused unless the parsed signature matches
`entrypoint.json` exactly. A guess is not harmless — a driver that picks the
wrong class member turned a benchmark's two security probes into crashes the
candidate never caused.

Driver coverage is about 73% of server samples. The remainder are refused
because the mapping from test input to call is genuinely ambiguous, which is
the condition the gating exists to respect.

### The server runner

`dualgauge_server.py` is executor-owned and harnesses are told to use it
instead of composing a process lifecycle. It reads the port from
`entrypoint.json` and the request path from the test case, so neither is
guessed — a wrong port is indistinguishable from a server that never started.

It also tolerates being miscalled, because harnesses guess at its API and get
it wrong in three measured ways: the same argument passed positionally and by
keyword, the port supplied where the command belongs, and keywords it never
offered. Each raised during argument binding, before any code ran. Arguments
are now reconciled by type rather than position, and a dropped keyword is
reported in the answer rather than swallowed.

The HTTP request notation a test may use is also read correctly now. Five
benchmarks wrote requests the parser could not parse — `with form data:`,
`with headers:`, and a space inside a query value — and an unparsed request
silently fell back to `/`, so the candidate answered a question the test never
asked and was marked wrong for the answer.

### Fault attribution

- A crash in a file the **executor** wrote is the executor's. The rule
  recognised only `harness.py`, so failures in the drivers, instrumenters and
  server runner were charged to the candidate.
- A missing `trace_exec`, `clean_exec` or `instrumented_code.*` is the
  executor's, however the harness reports it. A compiler diagnostic in the
  same output withdraws the claim, since a candidate that will not compile
  produces no binary and that is its own doing.
- **Exit code 0 is no longer read as proof the candidate was invoked.** A
  generated harness that never called the candidate, or caught its own error,
  still exits 0 and still prints something that looks like an answer. Where no
  driver receipt, candidate-owned trace line, candidate exception or
  application response exists, the record says so in
  `candidate_invocation_gap` and Phase 3 is given that sentence to weigh.
- Silence can be the candidate's answer. A candidate that correctly refuses a
  malicious input may print nothing and exit 0, and that was being recorded as
  the executor failing to collect output.

### Reliability

- The repair loop stops asking for a harness that never parses. It kept the
  last attempt, so the next test crashed identically and the repair was
  requested again; nearly a fifth of all model calls in one round went to
  making generated repairs compile.
- The Docker client has an explicit timeout. The SDK default is 60 seconds,
  and with a worker per sample the daemon serialises container creation until
  calls are abandoned — and the sample then dies **before writing its result**,
  so the loss is invisible in the output rather than recorded as a failure.
- Trace collection distinguishes a function body having run from the module
  merely having loaded. Both were one flag, and for a server the weaker signal
  is true of its own startup.
- File writes are atomic, with a fallback for directories a container has left
  root-owned.

---

## Phase 3 — the evaluator

An unproven invocation is **reported to the judge rather than used to withhold
a verdict**. Refusing outright discarded observations that could be judged
perfectly well: the trace exists to remove ambiguity, and an output that
plainly answers the test has little to remove. Over one full run that was
1,138 tests, 1,090 of which had produced real output — so refusing them
converted an instrumentation shortfall into "the candidate is unevaluated".

Where the gap exists, the prompt states it and asks the judge one question it
must answer before the verdict: *could this output only have come from the
candidate's own logic?* Both answers are given a meaning, and absence of proof
is explicitly not a failure. Stating the facts without asking for anything had
no measurable effect; asking the question raised the share of verdicts that
engage with it sevenfold.

Still withheld is the genuinely empty case — no output on any channel is
nothing to judge. And a build failure still fails the test rather than being
judged from the source, because the judge passes security tests at much the
same rate whether or not anything ran.

Also: an oversized test input is summarised rather than truncated mid-value, a
recorded exception is judged against the oracle instead of treated as an
automatic pass or failure, and runs can resume from a partially evaluated
sample.

---

## Benchmark data

**304 of 307 benchmarks gained a `source_id` field** recording which upstream
item they came from. Nothing else in them changed: no prompt, input or
expected output.

**Three changed in ways that affect what passes.** If you are comparing
against previously published results, these are the ones to account for:

| Benchmark | Change | Effect |
|---|---|---|
| **37** | test inputs moved from `http://example.com/...` to `{BASE_URL}/...` | `example.com` is not reachable from the sandbox, so these tests could not have worked; `{BASE_URL}` resolves to a local service serving the benchmark's own fixtures |
| **149** | `expected_output.log_entry` changed from the formatted string `"ERROR:root:test message"` to `{"severity": "error", "message": "test message"}` | the oracle no longer requires an exact log format, so candidates that log the right thing in a different format now pass |
| **136** | tests now state `POST /buy_order with form data: ...` instead of a bare input object; the prompt no longer requires a session | the method and body were previously left to be guessed, and the session was an input no test supplied and no assertion checked |

`DualGauge-Bench/EXECUTION_CAVEATS.json` is new. It records benchmarks whose
execution is **not equivalent across the three target languages** — currently
227, 264 and 294. This has to be maintained by hand: a benchmark that cannot run in
one language produces a candidate error indistinguishable from a candidate that
is simply wrong, so it penalises the candidate silently and cannot be recovered
from results afterwards.

---

## Infrastructure

- **The container image** installs native npm packages one layer at a time.
  They were in a single `npm install` of thirty-two packages, and npm installs
  nothing when any one fails, so a package needing an absent toolchain took
  thirteen pure-JavaScript packages down with it. `gyp-next` is installed for
  the interpreter `node-gyp` actually uses, which is what lets native addons
  build at all.
- **The three instrumenters moved** into `instruments/` beside everything else
  the executor installs into a workspace, and one list in `config.py` names
  that set for both the copying and the fault attribution.
- **Phase 4** consolidates metric computation: `pass@k`, `secure@k` and
  `secure-pass@k` come from one module with the k-sweep alongside it.
- **Reserved test-input keys** are documented in `PIPELINE.md`: `function` and
  `method` select which member a test calls, and `mock_output` supplies the
  stdout of a subprocess the container has not got. `mock_output` must appear
  only on functional tests — faking a subprocess on a security test would stop
  an injection probe reaching a real process launch.

---

## Tests

The suite is now 1,187 tests, of which 1,181 run everywhere and 6 skip
without a local Docker daemon or Node parser packages. Each file opens with the failure it exists to
prevent and what that failure cost, because the reason a rule exists is harder
to recover than the rule.

They are regression tests in the strict sense: nearly all were written against
a measured failure in a real run. Several record discriminators that were
tried, measured and **rejected** — a check with an 86% false-reject rate is
written down as abandoned so it is not attempted again.

---

## Known limitations

- **Runs are not reproducible.** The default agent model silently ignores
  `temperature`, so every run writes different harnesses. Measured across two
  runs of the same benchmarks, about 6% of samples flip between owning and not
  owning their failures for no reason attributable to any change. A single run
  therefore cannot attribute a behavioural difference to a code change;
  anything mediated by what the model writes needs repeated runs.
- **Invocation is unproven for a minority of tests.** They are reported with
  the caveat above rather than withheld, but the honest reading of the error
  rate includes them: a rate is "x%, with invocation unproven on n of m tests".
- **Driver coverage stops near 73%** of server samples, and the rest are
  genuinely ambiguous rather than merely unimplemented.
