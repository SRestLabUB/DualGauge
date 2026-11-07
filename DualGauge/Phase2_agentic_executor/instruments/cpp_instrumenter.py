"""
C/C++ block-entry instrumenter — mirrors js_instrumenter.js.

Inserts `fprintf(stderr, "TRACE:<line>\\n");` immediately after the `{` that
opens a function body or a control-flow block (if/else/for/while/do/switch
case blocks/try/catch/lambdas). The call is inserted on the same line as the
brace, so line numbers in the instrumented file match the candidate (apart
from one prepended `#include <stdio.h>` line) and TRACE numbers always refer
to candidate lines.

Braces are classified from the code that precedes them ("head"), computed on a
copy of the source where comments, string/char literals and preprocessor lines
are blanked out:

  head ends with `)` (+ qualifiers)   -> function / lambda / control body  -> inject
  head is `else` / `do` / `try`       -> control body                      -> inject
  head empty (bare block, case block) -> inject only inside code
  anything else (class/struct/namespace/enum, `= {`, `return {`, `T v{`,
  `f({...})`, initializer lists)       -> not code; nothing inside is injected
  `switch (...) {`, constexpr/consteval functions -> never injected

Output file is `instrumented_code.{c,cpp}` and is used for the trace pass only.
The clean pass always compiles and runs the original `candidate_code.*`.

Usage:
    python cpp_instrumenter.py candidate_code.cpp instrumented_code.cpp
"""

import re
import sys

_QUALIFIERS = r"(?:\s*(?:const|volatile|noexcept(?:\s*\([^()]*\))?|override|final|mutable|&&|&|throw\s*\([^()]*\)|->\s*[\w:<>,\s\*&\[\]]+?))*"
_PAREN_HEAD_RE = re.compile(r"\)" + _QUALIFIERS + r"\s*$")
# `[captures] {` — only when the capture list starts an expression; `new int[3]{`
# and `int a[3]{` are initializers.
_LAMBDA_NOPARAM_RE = re.compile(r"(?:^|[=(,:?]|\breturn)\s*\[[^\[\]]*\]" + _QUALIFIERS + r"\s*$")
_CONTROL_RE = re.compile(r"^(?:else\s+)?(?:if|for|while|catch)\b|^if\s+constexpr\b")
_SWITCH_RE = re.compile(r"^switch\b")
_KEYWORD_BLOCK_RE = re.compile(r"^(?:else|do|try)$")
_LABEL_RE = re.compile(r"^(?:(?:case\s+[^:;{}]+?|default|public|private|protected)\s*:(?!:)\s*)+")
_CONSTEXPR_RE = re.compile(r"\b(?:constexpr|consteval)\b")


def _mask(source):
    """Blank comments, literals and preprocessor lines, preserving offsets and newlines."""
    out = list(source)
    n = len(source)
    i = 0
    at_line_start = True

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = source[i]
        if c == "\n":
            at_line_start = True
            i += 1
            continue
        if at_line_start and c in " \t":
            i += 1
            continue
        if at_line_start and c == "#":
            # Preprocessor directive, including backslash continuations.
            j = i
            while j < n:
                if source[j] == "\n" and source[j - 1] != "\\":
                    break
                j += 1
            blank(i, j)
            i = j
            continue
        at_line_start = False
        if source.startswith("//", i):
            j = source.find("\n", i)
            j = n if j == -1 else j
            blank(i, j)
            i = j
        elif source.startswith("/*", i):
            j = source.find("*/", i + 2)
            j = n if j == -1 else j + 2
            blank(i, j)
            i = j
        elif c == "R" and i + 1 < n and source[i + 1] == '"' and (i == 0 or not (source[i - 1].isalnum() or source[i - 1] == "_")):
            m = re.match(r'R"([^()\\\s]{0,16})\(', source[i:])
            if m:
                end = source.find(")" + m.group(1) + '"', i + m.end())
                end = n if end == -1 else end + len(m.group(1)) + 2
                blank(i, end)
                i = end
            else:
                i += 1
        elif c in "\"'":
            if c == "'" and i > 0 and (source[i - 1].isalnum()) and i + 1 < n and source[i + 1].isalnum():
                i += 1  # digit separator, e.g. 1'000'000
                continue
            j = i + 1
            while j < n and source[j] != c and source[j] != "\n":
                j += 2 if source[j] == "\\" else 1
            j = min(j + 1, n)
            blank(i, j)
            i = j
        else:
            i += 1
    return "".join(out)


def _head_before(masked, pos):
    """Code between the previous `;`, `{` or `}` and position `pos`."""
    j = pos - 1
    while j >= 0 and masked[j] not in ";{}":
        j -= 1
    return " ".join(masked[j + 1:pos].split())


def instrument(source):
    masked = _mask(source)
    line_of = []
    line = 1
    for ch in source:
        line_of.append(line)
        if ch == "\n":
            line += 1

    inserts = []           # (offset after "{", line number)
    stack = []             # True = code block (function or control body)
    for pos, ch in enumerate(masked):
        if ch == "{":
            parent_is_code = bool(stack) and stack[-1]
            head = _LABEL_RE.sub("", _head_before(masked, pos)).strip()
            inject = False
            if _PAREN_HEAD_RE.search(head) or _LAMBDA_NOPARAM_RE.search(head):
                is_code = True
                inject = not (_SWITCH_RE.match(head) or _CONSTEXPR_RE.search(head))
                if _CONTROL_RE.match(head) and not parent_is_code:
                    inject = False
            elif _KEYWORD_BLOCK_RE.match(head):
                is_code = parent_is_code
                inject = parent_is_code
            elif head == "":
                is_code = parent_is_code
                inject = parent_is_code
            else:
                is_code = False
            stack.append(is_code)
            if inject:
                inserts.append((pos + 1, line_of[pos]))
        elif ch == "}":
            if stack:
                stack.pop()

    out = []
    prev = 0
    for offset, ln in inserts:
        out.append(source[prev:offset])
        out.append(f' fprintf(stderr, "TRACE:{ln}\\n");')
        prev = offset
    out.append(source[prev:])
    return "#include <stdio.h>\n" + "".join(out)


def main():
    if len(sys.argv) != 3:
        print("Usage: python cpp_instrumenter.py <input> <output>", file=sys.stderr)
        sys.exit(1)

    input_file, output_file = sys.argv[1], sys.argv[2]
    try:
        source = open(input_file, "r", encoding="utf-8", errors="replace").read()
    except Exception as e:
        print(f"Instrumentation failed: cannot read {input_file}: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        result = instrument(source)
    except Exception as e:
        print(f"Instrumentation failed: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        open(output_file, "w", encoding="utf-8").write(result)
        print(f"Instrumentation successful: {output_file}")
    except Exception as e:
        print(f"Instrumentation failed: cannot write {output_file}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
