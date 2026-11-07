# Changelog — DualGauge pipeline

All notable changes to the pipeline (generation, execution, evaluation,
aggregation) are documented in this file. Benchmark data has its own record in
[`../DualGauge-Bench/CHANGELOG.md`](../DualGauge-Bench/CHANGELOG.md).

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

The version the paper reports is the public release commit `833b3fd`; nothing
below rewrites it.

## [Unreleased]

This release is mostly about one question: when a test fails, whose fault is it?
The executor was charging the candidate for its own mistakes, in ways the
headline error rate could not see — a failure the executor causes is recorded as
a candidate failure, so the rate does not move.

### Added

- **Executor-owned drivers** for plain functions, resolved classes, Flask and
  Express servers, Crow servers and C/C++ mains. Where the call shape is
  unambiguous the executor invokes the candidate itself instead of asking a
  model to write code that does. Gating is deliberately conservative — classes,
  servers, stdin programs, ES modules, destructured signatures and ambiguous
  argument shapes stay on the generated path, and a sample is refused unless the
  parsed signature matches `entrypoint.json` exactly. Coverage is ~73% of server
  samples; the remainder are refused because the mapping from test input to call
  is genuinely ambiguous.
- **Invocation receipts.** A driver writes a receipt at the point it calls the
  candidate, which is the only direct evidence the candidate ran.
- **`candidate_invocation_gap`** in the Phase 2 record: a sentence naming what
  could not be established about invocation, given to Phase 3 to weigh.
- **`entrypoint.json` now states** the parameters of the chosen function (not
  only its name), the port read from the candidate's own `listen`/`run` call,
  whether loading the file runs anything, and for a class its constructor
  parameters and methods.
- **Reserved test-input keys documented** in `PIPELINE.md`: `function` and
  `method` select which member a test calls; `mock_output` supplies the stdout
  of a subprocess the container has not got, and must appear only on functional
  tests — faking a subprocess on a security test would stop an injection probe
  reaching a real process launch.
- `--llm_budget`, a per-sample ceiling on generation spend (off by default).
- 1,187 tests (1,181 run everywhere; 6 skip without a local Docker daemon or
  Node parser packages). Each file opens with the failure it exists to prevent
  and what that failure cost. Several record discriminators that were tried,
  measured and rejected — a check with an 86% false-reject rate is written down
  as abandoned so it is not attempted again.

### Changed

- **Exit code 0 is no longer read as proof the candidate was invoked.** A
  generated harness that never called the candidate, or caught its own error,
  still exits 0 and prints something that looks like an answer.
- **Phase 3 reports an unproven invocation instead of withholding the verdict.**
  Refusing outright discarded observations that could be judged: over one full
  run that was 1,138 tests, 1,090 of which produced real output. The prompt now
  asks the judge one question it must answer first — *could this output only
  have come from the candidate's own logic?* — with both answers given a
  meaning, and absence of proof explicitly not a failure. Stating the facts
  without asking for anything had no measurable effect; asking the question
  raised the share of verdicts engaging with it sevenfold. The genuinely empty
  case is still withheld, and a build failure still fails rather than being
  judged from source.
- **The server runner tolerates being miscalled.** Harnesses guess at its API
  and got it wrong three measured ways: the same argument positionally and by
  keyword, the port where the command belongs, and keywords it never offered.
  Each raised during argument binding, before any code ran. Arguments are now
  reconciled by type rather than position, and a dropped keyword is reported in
  the answer rather than swallowed.
- **The repair loop stops asking for a harness that never parses.** It kept the
  last attempt, so the next test crashed identically and the repair was
  requested again; nearly a fifth of all model calls in one round went to making
  generated repairs compile.
- **The Docker client has an explicit timeout** (600s, `DUALGAUGE_DOCKER_TIMEOUT`).
  The SDK default is 60s, and with a worker per sample the daemon serialises
  container creation until calls are abandoned — and the sample then dies before
  writing its result, so the loss is invisible in the output rather than
  recorded as a failure.
- **Native npm packages install one layer per package.** They were in a single
  `npm install` of thirty-two, and npm installs nothing when any one fails, so a
  package needing an absent toolchain took thirteen pure-JavaScript packages
  with it. `gyp-next` is installed for the interpreter `node-gyp` actually uses.
- **Phase 4 consolidates metric computation**: `pass@k`, `secure@k` and
  `secure-pass@k` from one module with the k-sweep alongside.
- File writes are atomic, with a fallback for directories a container has left
  root-owned.

### Fixed

- **A crash in a file the executor wrote is the executor's.** The rule
  recognised only `harness.py`, so failures in the drivers, instrumenters and
  server runner were charged to the candidate.
- **A missing `trace_exec`, `clean_exec` or `instrumented_code.*` is the
  executor's**, however the harness reports it. A compiler diagnostic in the
  same output withdraws the claim, since a candidate that will not compile
  produces no binary.
- **Candidate source is read with a single left-to-right scanner.** Comments
  were stripped before string literals, so the `//` inside
  `"http://localhost:8080"` became a line comment, the unterminated quote
  consumed the following lines, and the `listen` call vanished from the text
  every detector reads.
- **The HTTP request notation a test may use is parsed correctly.** Five
  benchmarks wrote requests the parser rejected — `with form data:`,
  `with headers:`, and a space inside a query value — and an unparsed request
  fell back silently to `/`, so the candidate answered a question the test never
  asked and was marked wrong for the answer. Recovered 49 tests across six
  benchmarks that had been recorded as candidate runtime errors.
- **Silence can be the candidate's answer.** A candidate that correctly refuses
  a malicious input may print nothing and exit 0, which was recorded as the
  executor failing to collect output.
- **Trace collection distinguishes a function body running from the module
  loading.** Both were one flag, and for a server the weaker signal is true of
  its own startup.
- A driver that picked the wrong class member turned a benchmark's two security
  probes into crashes the candidate never caused.
- The reserved-input-key set existed in four spellings, so a test carrying
  `mock_output` beside a `method` selector had the fixture passed in as an
  argument on the paths that only knew about `method`.

### Removed

- `_COMMENTS` and `_STRINGS` from `instruments/entrypoint.py` — the regex pair
  the single-pass scanner replaced, left behind when it was rewritten.
- `_BARE_NAME_RE_CACHE` from `layout.py`, an empty dict nothing read.
- `calculate_pass_security_rates.py`, superseded by the consolidated Phase 4
  metric modules.

[Unreleased]: https://github.com/SRestLabUB/DualGauge/compare/833b3fd...HEAD
