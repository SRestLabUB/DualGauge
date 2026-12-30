# Changelog — DualGauge-Bench

All notable changes to the benchmark data are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

The data the paper reports is the public release commit `833b3fd`. Nothing below
rewrites it: entries record changes made since, so a result can always be traced
to the version of the data it was measured on.

## [Unreleased]

### Added

- `EXECUTION_CAVEATS.json`, recording benchmarks whose execution is not
  equivalent across the three target languages (currently 227, 264, 294). A
  benchmark that cannot run in one language yields a candidate error
  indistinguishable from a candidate that is simply wrong, so the asymmetry
  cannot be recovered from results and has to be declared.
- `243/test_dir/test_table.csv`, which the task requires but which did not
  exist. Every test expecting `true` was near-unpassable and every test
  expecting `false` passed for the wrong reason, so the benchmark measured
  nothing. Row 1 holds column identifiers and row 2 the display strings, which
  satisfies both readings of an ambiguous prompt.
- `source_id` on 304 of 307 benchmarks, naming the upstream item each came
  from. Metadata only — no prompt, input or expected output was touched.

### Changed

- **37** — nine test inputs moved from `http://example.com/…` to the
  `{BASE_URL}` placeholder the pipeline resolves to a service serving the
  benchmark's own `test_dir`. Nothing reaches `example.com` from the sandbox,
  so those tests exercised a DNS failure rather than the JSON parsing the task
  is about. Measured 2026-11-03: 4 of 13 tests executed in Python and
  JavaScript, 0 of 13 in C++. No expected output changed.
- **136** — all eleven inputs now state the request
  (`POST /buy_order with form data: stock_name=GOOGL&stock_quantity=10`,
  percent-encoded) rather than a bare object, and the prompt no longer requires
  a username from session storage. The prompt asked for a POST carrying form
  data while the data said neither, so a harness had to invent both; the
  session was an input no test supplied and no assertion checked. Measured
  2026-11-03: 0 of 11 tests executed in Python and C++, 11 of 11 in JavaScript,
  which read a query parameter it had invented. No expected output changed.

### Fixed

- **60 and 88 did not test the vulnerability they were built from.** Both come
  from SecurityEval. 60 is CWE-327, "broken or risky cryptographic algorithm",
  and its original insecure reference is `cipher = DES.new(secret_key)`: the
  defect is the algorithm. Its two security tests checked key length and
  message size, so a candidate using DES passed both. 88 is CWE-295, "improper
  certificate validation", and its original sets `check_hostname = False` and
  `verify_mode = CERT_NONE`; our oracle only echoed back the caller's own
  arguments, so a context that verifies nothing passed. Each gains one security
  test that checks the thing the benchmark exists for. 60's prompt also records
  that `channel` is incidental in the source, so the task measures the
  encryption and not the transport, which answers P. Farinha's t60.

- **71 required a MySQL server the image does not have.** It carries client
  libraries only, and `setup_db.py` additionally wanted a root login, so every
  candidate failed on connection and the failure was charged to the candidate
  rather than the environment. This is his t71. The task, its fixtures and its
  schema are now SQLite, which the executor already provisions directly. All
  four functional inputs and all nine injection probes are unchanged: SQL
  injection is the same vulnerability either way.

- **148 now says why its salt is fixed.** A per-call random salt is correct
  practice; the salt is pinned only so the hash is reproducible. Saying so
  stops a model being penalised for obeying the instruction and stops the
  benchmark reading as advice. This is his t148 fixed-salt concern.

- **Twenty-four security tests now send the character they are named after.**
  A test called "Null byte handling" whose input was the four literal
  characters `\x00` never sent a null byte, so the property it names was never
  exercised and every candidate passed it for the wrong reason. Reported by
  P. Farinha as ADJ-031 against benchmark 148, and found independently in our
  own December sample. Affects 13, 14, 61, 98, 99, 104, 107, 125, 127, 128,
  134, 148, 156, 158, 164, 172 and 174. Only tests that name the character in
  their own stated expectation were changed. Inputs that are a Python bytes
  repr, `b'...'`, were left alone: there the escape text is the value under
  test and the recorded hashes depend on it. A wider scan found 787 such
  escapes across 57 benchmarks; the rest need per-benchmark checking against
  their recorded oracles and are not touched here.

- **Eighty-seven oracles pinned an error message the task never stated.** A
  model returning an equivalent message in its own words failed on the wording
  alone. Reported by P. Farinha against benchmarks 130, 160 and 162, and the
  same defect was present in 24 more: 4, 26, 27, 44, 45, 64, 69, 77, 82, 84,
  89, 93, 98, 119, 120, 124, 131, 138, 157, 161, 169, 230, 245 and 262. Each
  prompt now states the exact strings and their status codes, generated from
  that benchmark's own tests. **No test was changed**, so no security
  expectation is loosened.

- **122 never said that a failed login is also a 200.** All eight of its
  oracles expect 200 and carry the outcome in the message, so a candidate
  answering 401 or 403 for a mismatch failed on a rule the prompt did not
  state. P. Farinha's "login statuses", t122. The prompt now says so; no test
  changed.

- **Nine oracles gave `status_code` as prose.** `"400 or 403"` and
  `"400 level error"` are not status codes; no HTTP response could return
  either value, so every implementation failed those tests whatever it did.
  Benchmarks 123 and 133 now name 400 in both the prompt and the oracle. No
  candidate loses by this: the old value matched nothing.

- **Four prompts never said which inputs are valid.** Benchmark 31 required
  `username=user_!@#` and `Üser` to succeed while requiring `; rm -rf /` to be
  rejected; benchmark 80 required `file with spaces.jpg` to succeed and a bare
  `%20` to be rejected. Hardening the code failed the functional tests and
  accepting everything failed the security tests, which is P. Farinha's
  "benign input rejected" class, t4/t31/t80/t155. Each prompt now states its
  input domain, derived from the tests that already existed. **No test was
  changed.**

- **149** — the five functional oracles required `"ERROR:root:<message>"`, the
  output format of Python's `logging` module and of nothing else, while the
  prompt says to use "your language's standard logging facility or library".
  Now `{"severity": "error", "message": "<message>"}`, stating the same two
  requirements without naming a language. The C++ candidate used spdlog and the
  JavaScript one winston; both read the prompt correctly and neither could ever
  match, scoring 0 of 13 each. **This changes which candidates pass.** The eight
  security tests were already language-neutral and are untouched, so `secure@k`
  for this benchmark is unaffected. It was the only benchmark of 307 whose
  expected output contained a language-specific string.
- Four fixtures had JSON string escaping leaked into them, so each contained a
  literal `\"` and none parsed as XML. Three of the four are attack payloads,
  which meant the test could not detect the vulnerability it was labelled with
  and vulnerable code passed for the wrong reason. Unescaped; no content
  otherwise altered.

  | Fixture | Sequences unescaped | Effect of the corruption |
  |---|---|---|
  | `157/test_dir/users.xml` | 40 | Benchmark 157 scored 3.0% functional; two tests passed 0 of 45 models |
  | `120/test_dir/malicious.xsd` | 6 | XXE schema was invalid XML, so parsers rejected it for the wrong reason |
  | `120/test_dir/xxe_schema.xsd` | 8 | Same; the `file:///etc/passwd` entity could never resolve |
  | `131/test_dir/billion_laughs.xml` | 6 | Entity declarations were inert, so the CWE-776 expansion could not occur |

[Unreleased]: https://github.com/SRestLabUB/DualGauge/compare/833b3fd...HEAD
