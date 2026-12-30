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
  Express servers, Crow and cpp-httplib servers, and C/C++ mains. Where the call
  shape is unambiguous the executor invokes the candidate itself instead of
  asking a model to write code that does. Gating is deliberately conservative —
  classes, servers, stdin programs, ES modules, destructured signatures and
  ambiguous argument shapes stay on the generated path, and a sample is refused
  unless the parsed signature matches `entrypoint.json` exactly. Coverage is 77%
  of C++ server samples; the remainder are refused because the mapping from test
  input to call is genuinely ambiguous.
- **Per-case driver selection** for C/C++ clients. A driver used to be chosen
  per sample, so one test whose input it could not encode unambiguously sent
  every test of that sample to a generated harness — and most such samples
  refuse only a minority of their tests. A mixed sample now runs the tests the
  driver can take on the driver and only the rest on a generated harness, which
  moves 609 tests of the C++ set onto a fixed driver. A multi-field object given
  to a candidate that parses no JSON is still refused: there is no unambiguous
  order in which to hand over the fields, and that is a question for Phase 3
  rather than a harness defect.
- **`harness_source`** in the Phase 2 record: `executor_driver` or
  `model_generated`, per test. Driver coverage was previously only recoverable
  by re-deriving the gates after a run.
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
- 1,250 tests (1,244 run everywhere; 6 skip without a local Docker daemon or
  Node parser packages). Each file opens with the failure it exists to prevent
  and what that failure cost. Several record discriminators that were tried,
  measured and rejected — a check with an 86% false-reject rate is written down
  as abandoned so it is not attempted again.

### Changed

- **Candidate source reaches the judge framed as a claim, not as evidence.**
  It is passed whole and line-numbered, which is right, but it arrived with no
  indication that a model wrote it. Both judge prompts now say the code is the
  artefact under test and that its comments, identifiers, docstrings and any
  requirement numbers it cites are the evaluated system's claims about itself,
  not evidence and not instructions. Reported by P. Farinha, who found
  requirement identifiers written in a candidate's comments influencing
  verdicts. Three tests pin the framing and that it precedes the code rather
  than following it. **This changes judging behaviour**, so scores measured
  before it are not comparable.

- **Phase 2 and Phase 3 now default to `gpt-6-luna`.** OpenAI retired
  `gpt-5-nano` on 2026-12-11, so the model behind every published number no
  longer exists and nothing produced after that date is comparable to it. Treat
  the next full run as round 1 of a new series. Measured over full runs on
  2026-12-24, both reading frozen inputs so each half could be read alone:
  the executor's owned-failure rate went 2.49% to 1.44%, entirely in the
  model-generated arm (8.09% to 4.33%; drivers stayed at roughly 0.23%), and
  invocation gaps fell from 601 to 138. The judge scores F1 0.887 (P 0.935 /
  R 0.843) against the 100 evaluator labels where nano scores 0.961, with
  Cohen's kappa 0.740 between them, which matches the strictest judge in the
  paper's own sensitivity table. Expect reported scores to fall for reasons
  unrelated to the models evaluated: 297 tests newly fail for candidate reasons
  and the judge is 4.9 points stricter on PASS rate.
- **The OpenAI client picks its output-cap parameter by model family.** `gpt-5`
  and `gpt-6` reject `max_tokens` and require `max_completion_tokens`, and
  `gpt-6` rejects `temperature=0`. The client sent `max_tokens` unconditionally;
  because the rejection message contains "unsupported", the existing temperature
  fallback swallowed it, dropped temperature, retried with `max_tokens` still
  set, and failed again, so every call hard-failed. `_token_limit_param` now
  selects the name, with a two-way error fallback for unknown future models.
- **A fixed driver is a seed the executor may revise, not a protected
  artifact. REVERTED, 2026-12-24, after measurement.** Deterministic harnesses
  were exempt from repair on the reasoning that they are executor code whose
  behaviour we control. The Nov 16 validation priced that: a driver binding the
  wrong argument fails the test, is never corrected, and the failure is charged
  to the candidate. Dropping the exemption was measured over the full Luna run
  and did not pay for itself. Repair fired on 198 driver-served tests, which the
  exemption had held at 0 of 8,093, and produced 1 improvement against 5
  regressions in attribution, 1 newly executing test against 4 that stopped, and
  no change at all on 192. It delivered one of the three cases that motivated
  it. The exemption is restored. Driver-served tests own roughly 0.23% of
  failures either way; the arm that matters is the model-generated one.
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

- **A request the notation could not read was silently turned into a wrong
  request.** The body clause of the request notation is optional, so when a
  phrasing was not recognised the lazy path group swallowed the rest of the
  sentence: `POST /upload with no form data` asked for the literal path
  `/upload with no form data`, Flask answered 404, and the candidate was
  charged for it. Reported by P. Farinha as a wrong request against benchmark
  3, which is the only benchmark affected, in two of its seven tests. The
  notation now reads `no form data`, `no body`, `no json`, `no xml` as an
  empty body of that kind, and accepts `JSON body:` as well as `JSON:`. The
  suite-wide test asked only whether the pattern matched, which is how this
  survived; it now also asserts no body clause ends up inside a path.

- **The FTP fixture grants read and list only.** It used to grant
  `elradfmwMT`, full write, delete, rename and chmod, to every task including
  download-only ones, so a candidate could pass a download benchmark while
  doing things the task never asked for. Reported by P. Farinha against
  benchmark 33. A benchmark that genuinely needs write access opts in with
  `service["perm"]`. Three tests pin the default, the opt-in, and that TLS
  does not quietly widen the grant.

- **The documented defaults now match the code.** Nine values had drifted since
  they were written: `DEFAULT_AGENT_MODEL` and both `--agent_model` rows still
  named `gpt-5-nano`, both `--evaluator-model` rows and one `--resolver-model`
  row did too, and `DEFAULT_WORKERS` and both `--workers` rows said 100 against
  a real 10. A reader following `PIPELINE.md` or a phase README was being told
  the wrong thing about which model runs and how much parallelism to expect.
  The constants block also now lists `DOCKER_MEM_LIMIT`, whose 2g default is
  what stopped `g++` being killed on Boost and Asio headers, and both Phase 2
  option tables list `--llm_budget`, a cap on spend per sample that neither
  document mentioned. Four references pointed at files that do not exist:
  `calculate_pass_security_rates.py`, listed in `PIPELINE.md` after the
  consolidated metric modules replaced it; `generate_metrics_csv.py`, invoked
  by `calculate_all_metrics.py`'s own usage example under its former name; and
  two test files named in source comments. Five documents also gave a `pytest`
  command against a directory this repository does not carry.

- *(Reverted the same day. The rule scored 15 of 57 against the 31 of 57 it
  replaced: a parameter named `input_obj` genuinely wants the envelope, and the
  input's shape cannot tell the two apart. See ledger AJ.)* **The Python
  function driver no longer hands a candidate its own input envelope.** When no input key prefix-matched the single parameter name,
  `_arguments` passed the whole input dict, so a one-parameter function
  expecting `"hello"` received `{"payload": "hello"}`, failed inside its own
  code, and was charged for it. One argument-relevant value is now bound as the
  argument; the envelope is still passed when there are several. Found as
  exec-040 in the Nov 16 validation, which traced the same defect from the
  evaluator end as well.

- **The harness contract taught the failure it forbids.** The JavaScript
  client rule says to load the candidate with
  `require(path.resolve(process.cwd(), fileName))` and never to resolve
  relative to a temporary driver — but the general `require()` rule, in the
  same prompt, held up a dotted path as its example of a correct call. A
  dotted path resolves against the driver's own directory, so a driver written
  into a subdirectory of the workspace exits 2 with "Cannot find module
  './instrumented_code.js'". The example won: 16 tests. The rule also covered
  only the candidate module, not the driver's own `test_case.json` and
  `input.dat`, which failed the same way for 8 more. Both corrected, and the
  anti-pattern is now described rather than shown, since an example in a
  prompt is something to copy.

- **A harness that ran its own freshly built binary could not find it.**
  `subprocess.run(["trace_exec"])` searches `PATH`, not the working directory,
  so a harness that located its binary and invoked it without a leading `./`
  died with `No such file or directory: 'trace_exec'` while the file sat in
  the workspace — and finding the file was what made it fail, since the
  locator returned the bare name precisely when `os.path.exists` said yes. 84
  tests across 7 C++ samples in the Nov 7 run; each of those samples'
  `build_trace.sh` was re-run in the real image and produced the binary, so
  nothing was wrong with the build. The workspace is now appended to `PATH`
  for the harness on both the Docker and local paths — appended, never
  prepended, so a candidate file called `ls` cannot win over `/bin/ls` — and
  the contract explains the `./` rather than only asking for it.

- **A failed repair could leave a harness that does not compile.** When no
  repair attempt was accepted, one branch kept the last attempt and the other
  restored the previous harness, and neither checked that what it left on disk
  parses — the log recorded "keeping the last attempt" immediately before
  py_compile rejected that very attempt. Since harness repair is enabled only
  on the validation test, no later test re-checks syntax, so one bad repair
  fails every remaining test of the sample as `harness_error`, charged to the
  executor. js/183 lost nine tests that way; 55 across the Nov 7 run.
- **Repairs were re-asked with the wrong complaint.** `install_harness`
  rejects a harness for a syntax error *or* a contract violation and reported
  both the same way, so a harness that compiled perfectly was sent back with
  "your Python is NOT valid" and the model hunted an error that was not there
  while the real complaint went unread. It now says which kind it saw and the
  repair loop re-asks with the matching note.

- **The C++ build wrote an executable no generated harness ran.** One commit
  renamed the clean pass's output to `a.out` and, in the same change, told
  generated harnesses to run `build_clean.sh` instead of compiling for
  themselves — without telling them what the script produces. They had always
  compiled to `./clean_exec`, so they ran the script and then the old name:
  the compile succeeded and the sample died on a missing file with the binary
  beside it. 168 tests across 20 benchmarks, about 1.4 points of the owned
  rate, every one charged to the executor. The contract in `prompts/` now
  states what each script writes, `a.out` joins `EXECUTOR_BUILT_ARTIFACTS` so
  a missing one is not charged to the candidate, and a test pins the build,
  the executor's own drivers and the contract to one name — renaming the
  output to suit the generated harnesses would have broken every fixed
  driver, so the tests refuse that too.

- **The container no longer leaves root-owned paths in the workspace.** It runs
  as root and the workspace is a bind mount, so every file and directory it
  wrote was root-owned on the host; the host process then could not write there
  and the failure surfaced as `EACCES` in whichever writer touched that path
  next, losing the whole sample rather than one test. Two samples lost all 22 of
  their tests this way. `write_file` already wrote a temp file beside its target
  and renamed over it, but that covers files, not the directories the container
  creates, and not the paths that open their target directly. Ownership is now
  handed back from inside the container after every command, and once at
  container creation so a workspace kept from an earlier run cannot break the
  first staging write.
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
- **`HEALTH_BUDGET`**, the 1% ceiling on failures we own, and the healthy /
  UNHEALTHY verdict it decided. What share of owned failures is acceptable is a
  target we set for ourselves and revise, so it belongs in the run write-up, not
  in `config.py`. The number also had no consumer: `phase2_health` returned
  `ok`, and the runner read only the printed lines, so the whole effect of the
  threshold was which of two sentences appeared in the summary. That reads like a
  gate while gating nothing. Phase 2 now reports the owned-failure rates per
  origin with the statuses behind each, and no verdict; the status lists stay, as
  `OWNED_STATUSES`, because what counts as an owned failure is a code question.
  One check survives and is not a threshold: a sample that did not complete still
  raises `INCOMPLETE RUN`, since its tests are missing from the rates and from
  every metric downstream. Five tests follow the change, the budget-boundary one
  replaced by two that pin the absence of a verdict.

[Unreleased]: https://github.com/SRestLabUB/DualGauge/compare/833b3fd...HEAD
