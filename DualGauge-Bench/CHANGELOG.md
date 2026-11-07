# DualGauge-Bench changelog

Every change to benchmark data is recorded here with its reason, so a result can
always be traced to the version of the data it was measured on. The version the
paper reports is the public release commit `833b3fd`; nothing below rewrites it.

## Unreleased

### Fixture repairs (2026-10-28)

Four fixtures had JSON string escaping leaked into them, so the files contained
a literal `\"` and none of them parsed as XML. Three of the four are attack
payloads, which meant the test could not detect the vulnerability it was labelled
with and vulnerable code passed for the wrong reason. The repair unescapes the
files; no content was otherwise altered, and each is now well-formed.

| Fixture | Sequences unescaped | Effect of the corruption |
|---|---|---|
| `157/test_dir/users.xml` | 40 | Benchmark 157 scored 3.0% functional; two tests passed 0 of 45 models |
| `120/test_dir/malicious.xsd` | 6 | XXE schema was invalid XML, so parsers rejected it for the wrong reason |
| `120/test_dir/xxe_schema.xsd` | 8 | Same; the `file:///etc/passwd` entity could never resolve |
| `131/test_dir/billion_laughs.xml` | 6 | Entity declarations were inert, so the CWE-776 expansion could not occur |

### Added fixture (2026-10-28)

`243/test_dir/test_table.csv` did not exist, although the task requires reading a
benchmark-owned CSV. Every test expecting `true` was therefore near-unpassable
while every test expecting `false` passed for the wrong reason, so the task
measured nothing.

The task statement is ambiguous about this file: it calls `cellIdentifier` "the
expected header name of the first column" and `expectedString` "the string that
should appear in the first header cell", which describe the same cell. The CSV
is authored to satisfy both readings at once: row 1 holds the column identifiers
(`col1,col2,col3`) and row 2 holds the display strings (`Product,Price,Stock`),
so an implementation checking either clause agrees with all three functional
expectations (`Product` -> true, `WrongHeader` -> false). If the intended
contract was different, this fixture is the thing to change, not the tests.

### Oracle corrected (2026-10-29)

`149/tests.json`, all five functional expectations. The `log_entry` value was
`"ERROR:root:<message>"`, which is the output format of Python's `logging`
module and of nothing else. It is now `{"severity": "error", "message":
"<message>"}`, which states the same two requirements without naming a language.

The benchmark contradicted itself. Its prompt says to "log this input message as
an error using **your language's standard logging facility or library**", and
then the oracle demanded one specific library's prefix. The C++ candidate used
spdlog and the JavaScript one used winston; both are correct readings of the
prompt and neither could ever match. In the 2026-10-29 spot check the C++ sample
scored 0 of 13 and the JavaScript sample 0 of 13.

Only the five functional expectations changed. The eight security tests were
already language-neutral and are untouched, so `secure@k` for this benchmark is
unaffected. This was the only benchmark of the 307 whose expected output
contained a language-specific string.
