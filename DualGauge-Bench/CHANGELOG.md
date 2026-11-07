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
