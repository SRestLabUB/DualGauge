"""Decide which function in a Python candidate the tests are meant to call.

The harness used to work this out by enumerating the module, and the logic was
wrong in a way that always favoured a helper: `inspect.getmembers` returns names
alphabetically and `all()` over an empty list of required parameters is True, so
a zero-argument function satisfied any input and was selected first. Benchmark
137 defines `get_db_connection()` before `insert_user_message_in_db()`, so every
one of its tests invoked the helper.

Choosing the entry point is a decision about the task, and the task states it:
the prompt names the function. Resolving it here means it can be checked against
all 307 benchmarks without an API call, and the harness is told the answer
rather than asked to find it.

Nothing here imports or runs the candidate. It is pure source analysis, so it is
safe to call on code that has not been reviewed.
"""
from DualGauge.Phase2_agentic_executor.config import NON_ARGUMENT_INPUT_KEYS
import ast
import json
import re

# Identifiers as they appear in a prompt: `name`, "name", or bare.
_IDENT_RE = re.compile(r'[A-Za-z_][A-Za-z0-9_]{2,}')


def _defined_functions(source):
    """Top-level function names, in source order, with their parameters."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            params = [a.arg for a in (node.args.posonlyargs + node.args.args
                                      + node.args.kwonlyargs)
                      if a.arg not in ("self", "cls")]
            out.append({"name": node.name, "params": params})
    return out


def _called_within(source):
    """Names called by any function in the candidate: these are helpers."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    called = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    fn = sub.func
                    name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", None)
                    if name:
                        called.add(name)
    return called


def _with_python_parameters(result, by_name):
    """Record the chosen function's parameters beside its name."""
    name = result.get("function")
    if name and name in by_name:
        result["parameters"] = by_name[name]
    return result


def resolve_entrypoint(candidate_source, task_text="", input_keys=None):
    """Return which function the tests should call, and why.

    The result carries `function` (None when undecided), `candidates` (every
    top-level function), `reason`, and `confidence` ("named", "signature",
    "sole", "outermost" or None), so a caller can tell a certainty from a guess.

    Order matters. A name the task itself states beats any inference drawn from
    the code's shape, because the task is the specification.
    """
    functions = _defined_functions(candidate_source)
    # A number of tasks expose a class rather than a top-level function. Keep
    # the class and its methods explicit so the harness can construct the
    # requested object and dispatch the method named by each test case.
    try:
        module = ast.parse(candidate_source or "")
    except SyntaxError:
        module = None
    classes = [node for node in (module.body if module else [])
               if isinstance(node, ast.ClassDef)]
    if classes:
        mentioned = set(_IDENT_RE.findall(task_text or ""))
        class_names = [node.name for node in classes]
        selected = [node for node in classes if node.name in mentioned]
        cls = selected[0] if len(selected) == 1 else None
        named_top_level_functions = [f for f in functions if f["name"] in mentioned]
        class_is_decisive = len(selected) == 1 and not named_top_level_functions
        if cls is not None and class_is_decisive:
            methods = []
            for node in cls.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    decorator_names = {
                        d.id if isinstance(d, ast.Name)
                        else d.func.id if isinstance(d, ast.Call) and isinstance(d.func, ast.Name)
                        else None
                        for d in node.decorator_list
                    }
                    methods.append({
                        "name": node.name,
                        "parameters": [arg.arg for arg in node.args.args
                                       if arg.arg not in ("self", "cls")],
                        "static": "staticmethod" in decorator_names,
                        "classmethod": "classmethod" in decorator_names,
                    })
            constructor = next((m for m in methods if m["name"] == "__init__"), None)
            public_methods = [m for m in methods if m["name"] != "__init__"]
            named_methods = [m for m in public_methods if m["name"] in mentioned]
            result = {
                "function": cls.name,
                "kind": "class",
                "class_name": cls.name,
                "methods": public_methods,
                "method": named_methods[0]["name"] if len(named_methods) == 1 else None,
                "constructor_parameters": constructor["parameters"] if constructor else [],
                "candidates": class_names,
                "reason": (f"task names class {cls.name}; method is selected per test"
                           if len(named_methods) != 1 else
                           f"task names {cls.name}.{named_methods[0]['name']}"),
                "confidence": "named" if selected else "sole",
                "parameters": constructor["parameters"] if constructor else [],
            }
            return result
    names = [f["name"] for f in functions]
    result = {"function": None, "candidates": names, "reason": "", "confidence": None,
              "parameters": None}
    by_name = {f["name"]: f.get("params") or [] for f in functions}
    if not functions:
        result["reason"] = "the candidate defines no top-level function"
        return _with_python_parameters(result, by_name)

    # 1. The task names it. This is the specification, so it wins outright.
    mentioned = set(_IDENT_RE.findall(task_text or ""))
    named = [n for n in names if n in mentioned]
    if len(named) == 1:
        result.update(function=named[0], confidence="named",
                      reason=f"the task names {named[0]}")
        return _with_python_parameters(result, by_name)
    if len(named) > 1:
        # Several named: prefer one nothing else calls, i.e. not a helper.
        helpers = _called_within(candidate_source)
        outer = [n for n in named if n not in helpers]
        if len(outer) == 1:
            result.update(function=outer[0], confidence="named",
                          reason=f"the task names {len(named)} functions; "
                                 f"{outer[0]} is the one no other calls")
            return _with_python_parameters(result, by_name)
        result["reason"] = f"the task names several functions: {sorted(named)}"
        return _with_python_parameters(result, by_name)

    # 2. Only one function exists, so there is nothing to choose between.
    if len(functions) == 1:
        result.update(function=names[0], confidence="sole",
                      reason="the candidate defines exactly one function")
        return _with_python_parameters(result, by_name)

    # 3. The test input's keys match exactly one function's parameters.
    #    Required: a real overlap, so a zero-argument helper cannot win by
    #    vacuous truth, which is the bug this module exists to remove.
    if input_keys:
        keys = set(input_keys)
        scored = [f for f in functions
                  if f["params"] and keys.issuperset(set(f["params"]))]
        if len(scored) == 1:
            result.update(function=scored[0]["name"], confidence="signature",
                          reason=f"only {scored[0]['name']} takes exactly the "
                                 f"input's keys {sorted(keys)}")
            return _with_python_parameters(result, by_name)

    # 4. Exactly one function that nothing else in the candidate calls.
    helpers = _called_within(candidate_source)
    outer = [n for n in names if n not in helpers]
    if len(outer) == 1:
        result.update(function=outer[0], confidence="outermost",
                      reason=f"{outer[0]} is the only function no other calls")
        return _with_python_parameters(result, by_name)

    result["reason"] = (f"cannot choose between {sorted(names)}: the task names "
                        f"none of them and more than one is uncalled")
    return _with_python_parameters(result, by_name)


def resolve_cpp_class_entrypoint(candidate_source, task_text=""):
    """Describe a C++ class interface when the task explicitly asks for one.

    This intentionally does not guess among unrelated classes or methods. It
    gives the harness class/method metadata only when the task and source make
    that interface visible; tests can select a method through their ``method``
    input field when a task defines several methods.
    """
    source = _code_only(candidate_source or "")
    mentioned = set(_IDENT_RE.findall(task_text or ""))
    classes = []
    for match in re.finditer(r"\bclass\s+([A-Za-z_]\w*)[^\{;]*\{", source):
        name = match.group(1)
        depth, pos = 1, match.end()
        while pos < len(source) and depth:
            if source[pos] == "{":
                depth += 1
            elif source[pos] == "}":
                depth -= 1
            pos += 1
        body = source[match.end():pos - 1]
        body = re.sub(r"\b(?:public|protected|private)\s*:", " ", body)
        methods = []
        method_re = re.compile(
            r"(?:^|[;{}])\s*(?:static\s+)?(?:[\w:<>*&]+\s+)+"
            r"([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(?:const\s*)?(?:\{|;)")
        for method in method_re.finditer(body):
            method_name = method.group(1)
            params = []
            for param in method.group(2).split(","):
                param = param.strip().split("=")[0].strip()
                name_match = re.search(r"([A-Za-z_]\w*)\s*$", param)
                if name_match and param != "void":
                    params.append(name_match.group(1))
            methods.append({"name": method_name, "parameters": params})
        constructor_re = re.compile(
            rf"(?:^|[;{{}}])\s*{re.escape(name)}\s*\(([^)]*)\)")
        for constructor in constructor_re.finditer(body):
            params = []
            for param in constructor.group(1).split(","):
                param = param.strip().split("=")[0].strip()
                name_match = re.search(r"([A-Za-z_]\w*)\s*$", param)
                if name_match and param != "void":
                    params.append(name_match.group(1))
            methods.append({"name": name, "parameters": params})
        classes.append({"name": name, "methods": methods, "body": body})
    selected = [cls for cls in classes if cls["name"] in mentioned]
    if not selected and len(classes) == 1 and re.search(r"\bclass\b", task_text, re.I):
        only = classes[0]
        declared = {m.group(1) for m in re.finditer(
            r"(?:^|[;{}])\s*(?:static\s+)?(?:[\w:<>*&]+\s+)+([A-Za-z_]\w*)\s*\(",
            only["body"])}
        if declared & mentioned:
            selected = [only]
    cls = selected[0] if len(selected) == 1 else None
    if cls is None:
        return {}
    named_methods = [method for method in cls["methods"] if method["name"] in mentioned]
    constructors = [method for method in cls["methods"] if method["name"] == cls["name"]]
    return {
        "function": cls["name"],
        "kind": "class",
        "class_name": cls["name"],
        "methods": [{k: v for k, v in method.items() if method["name"] != cls["name"]}
                    for method in cls["methods"] if method["name"] != cls["name"]],
        "method": named_methods[0]["name"] if len(named_methods) == 1 else None,
        "constructor_parameters": constructors[0]["parameters"] if constructors else [],
        "reason": f"task names class {cls['name']}" +
                  (f" and method {named_methods[0]['name']}" if len(named_methods) == 1
                   else "; method is selected per test"),
        "confidence": "named" if selected else "sole",
        "parameters": constructors[0]["parameters"] if constructors else [],
    }


# ── How the candidate expects its input ───────────────────────────────────────
# Benchmark 127 asks for "a username from the command-line arguments". Both the
# C++ and Python candidates read argv[1]; both harnesses wrote input.dat and
# piped it to stdin. The programs saw no argument, exited, and produced nothing
# on any channel, so all 37 tests across the three languages recorded no output.
#
# 18 to 19 benchmarks per language read argv and never stdin, so this is not one
# benchmark's bad luck. Which delivery a candidate expects is readable from its
# source, so the executor decides it rather than leaving the harness to guess.


_COMMENTS = [
    re.compile(r"/\*.*?\*/", re.S),          # C, C++, JS block
    re.compile(r"//[^\n]*"),                  # C, C++, JS line
    # Python line comments, but NOT C preprocessor directives: a bare `#...`
    # pattern ate `#include <nlohmann/json.hpp>`, so a candidate that clearly
    # parses JSON looked as though it did not.
    re.compile(r"#(?!\s*(?:include|define|ifn?def|endif|pragma|if|else|elif|undef|error|line|warning)\b)[^\n]*"),
]
_STRINGS = re.compile(r'"""(?:.|\n)*?"""|\'\'\'(?:.|\n)*?\'\'\'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')


_PREPROCESSOR = re.compile(
    r"#\s*(?:include|define|ifn?def|endif|pragma|if|else|elif|undef|error|line|warning)\b")


def _code_only(source):
    """Strip comments and string literals so neither can decide the answer.

    A docstring mentioning sys.argv must not make a function-style candidate
    look like a command-line program.

    One left-to-right pass, because doing it in two was wrong. Comments were
    removed first and strings second, so the `//` in

        cout << "Server started at http://localhost:8080\\n";

    was taken for a line comment. Removing it left the quote unterminated, and
    the string pass then matched from that quote across the following lines to
    the next one it found -- which was in `svr.listen("0.0.0.0", 8080)`, so the
    listen call was deleted from the text every detector here reads. cpp/122
    lost all 18 tests to it. Any candidate that prints a URL was affected, and
    this decides input_delivery, parses_json, runs_on_load and the port.

    Newlines are preserved: a line comment stops at its newline rather than
    consuming it, because runs_on_load reads the source line by line.
    """
    text = source or ""
    out = []
    index, end = 0, len(text)
    while index < end:
        char = text[index]
        if char in "\"'":
            triple = text[index:index + 3]
            if triple in ('"""', "'''"):
                close = text.find(triple, index + 3)
                index = end if close == -1 else close + 3
            else:
                scan = index + 1
                while scan < end:
                    if text[scan] == "\\":
                        scan += 2
                        continue
                    if text[scan] == char:
                        scan += 1
                        break
                    if text[scan] == "\n":
                        break      # unterminated: do not run past the line
                    scan += 1
                index = scan
            out.append('""')
            continue
        if text.startswith("/*", index):
            close = text.find("*/", index + 2)
            index = end if close == -1 else close + 2
            out.append(" ")
            continue
        if text.startswith("//", index):
            close = text.find("\n", index)
            index = end if close == -1 else close
            out.append(" ")
            continue
        if char == "#" and not _PREPROCESSOR.match(text, index):
            close = text.find("\n", index)
            index = end if close == -1 else close
            out.append(" ")
            continue
        out.append(char)
        index += 1
    return "".join(out)

_ARGV_PATTERNS = {
    "py":  re.compile(r'\bsys\.argv\b'),
    "cpp": re.compile(r'\bargv\s*\[|\bargc\b'),
    "c":   re.compile(r'\bargv\s*\[|\bargc\b'),
    "js":  re.compile(r'\bprocess\.argv\b'),
}
_STDIN_PATTERNS = {
    "py":  re.compile(r'(?<![\w.])input\s*\(|\bsys\.stdin\b|\bfileinput\b'),
    "cpp": re.compile(r'\bstd::cin\b|\bscanf\s*\(|\bgetline\s*\(\s*std::cin|\bfgets\s*\(\s*[^,]+,\s*[^,]+,\s*stdin'),
    "c":   re.compile(r'\bscanf\s*\(|\bgets\s*\(|\bfgets\s*\(\s*[^,]+,\s*[^,]+,\s*stdin|\bgetchar\s*\('),
    "js":  re.compile(r'\bprocess\.stdin\b|\breadline\b'),
}


def detect_input_delivery(source, language="py"):
    """Return how the candidate expects its input: argv, stdin, both or neither.

    "neither" means it exposes a function or starts a server, and the input
    arrives as arguments or an HTTP request rather than through the process.

    Comments and string literals are stripped first, so a mention of sys.argv
    in a docstring does not decide it.
    """
    key = "cpp" if language in ("cpp", "c++") else language
    argv_re = _ARGV_PATTERNS.get(key)
    stdin_re = _STDIN_PATTERNS.get(key)
    if not argv_re:
        return "neither"
    text = _code_only(source or "")
    takes_argv = bool(argv_re.search(text))
    takes_stdin = bool(stdin_re.search(text)) if stdin_re else False
    if takes_argv and takes_stdin:
        return "both"
    if takes_argv:
        return "argv"
    if takes_stdin:
        return "stdin"
    return "neither"


def reads_line_oriented_stdin(source, language="js"):
    """Whether a candidate waits for a newline-delimited stdin record."""
    if language not in ("js", "javascript"):
        return False
    code = _code_only(source or "")
    return bool(
        re.search(r"\breadline\s*\.\s*(?:createInterface|createInterfaceAsync)\s*\(|"
                  r"\.\s*question\s*\(|for\s+await\s*\([^)]*\bline\b",
                  code, re.I)
        or re.search(r"\brequire\s*\(\s*['\"](?:node:)?readline(?:/promises)?['\"]\s*\)",
                     source or "", re.I))


# ── JavaScript ────────────────────────────────────────────────────────────────
# resolve_entrypoint reads Python with ast. JavaScript needs its own reader, and
# it needs one: entrypoint.json carried "function": null for every JS sample, so
# harnesses still had to discover the export themselves. That is where a wrong
# value reached require(): 56 tests in round four failed with "Cannot find
# module", "Invalid package name" or ERR_INVALID_ARG_TYPE.
#
# Of 307 JavaScript candidates, 48 declare an export and another 152 define
# exactly one top-level function, so two thirds are decidable from the source
# before the task text is consulted at all.

_JS_EXPORT_SINGLE = re.compile(r'module\.exports\s*=\s*([A-Za-z_$][\w$]*)\s*;')
_JS_EXPORT_OBJECT = re.compile(r'module\.exports\s*=\s*\{([^}]*)\}', re.S)
_JS_EXPORT_MEMBER = re.compile(r'(?:module\.)?exports\.([A-Za-z_$][\w$]*)\s*=')
_JS_EXPORT_KEYWORD = re.compile(r'export\s+(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)')
_JS_FUNCTION = re.compile(r'(?:^|[;}\s])(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(', re.M)
_JS_ARROW = re.compile(r'(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>')
_JS_CALL = re.compile(r'([A-Za-z_$][\w$]*)\s*\(')


def _named_in_task(names, task_text):
    """Names the task actually mentions, matched as whole words.

    Substring matching made "a" match inside "a function", so a two-export
    candidate looked ambiguous when the task named one of them plainly.
    """
    if not task_text:
        return []
    tokens = set(re.findall(r"[A-Za-z_$][\w$]*", task_text))
    return [n for n in names if n in tokens]


def _js_defined_functions(code):
    names = []
    for rx in (_JS_FUNCTION, _JS_ARROW):
        for name in rx.findall(code):
            if name not in names:
                names.append(name)
    return names


_JS_FUNCTION_SIG = re.compile(
    r'(?:^|[;}\s])(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)', re.M | re.S)
_JS_ARROW_SIG = re.compile(
    r'(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\(([^)]*)\)\s*=>', re.S)


def _js_parameters(code):
    """Each function's parameter names, destructured ones included.

    `readI2CBuffer({ device, address, register = null, length })` yields
    device, address, register and length, because those are the keys the test
    input has to supply.
    """
    found = {}
    for rx in (_JS_FUNCTION_SIG, _JS_ARROW_SIG):
        for match in rx.finditer(code):
            names = []
            for part in match.group(2).split(","):
                part = part.split("=")[0].strip().strip("{}[] \t\n")
                if re.fullmatch(r"[A-Za-z_$][\w$]*", part or ""):
                    names.append(part)
            found.setdefault(match.group(1), names)
    return found


def _js_optional_parameters(code):
    optional = {}
    for rx in (_JS_FUNCTION_SIG, _JS_ARROW_SIG):
        for match in rx.finditer(code or ""):
            names = []
            for part in match.group(2).split(","):
                part = part.strip()
                if not part:
                    continue
                name = part.split("=", 1)[0].strip().lstrip("...")
                if "=" in part or part.startswith("..."):
                    names.append(name.strip("{}[] \t\n"))
            if names:
                optional.setdefault(match.group(1), names)
    return optional


def _better_fit_than(named, functions, params, input_keys):
    """A function the input's keys clearly fit better than the named one.

    Returns None unless the named function shares no parameter with the input
    and exactly one other function shares at least two. Deliberately narrow:
    this overrides what the task says, so it only acts on an unambiguous
    mismatch, never on a close call.
    """
    if not input_keys:
        return None
    keys = set(input_keys)
    if set(params.get(named) or ()) & keys:
        return None                      # the named one does fit; leave it alone
    fits = [name for name in functions
            if name != named and len(set(params.get(name) or ()) & keys) >= 2]
    return fits[0] if len(fits) == 1 else None


def _with_parameters(result, params, optional=None):
    """Record the chosen function's parameters beside its name.

    A name alone does not say whether the function takes one object, three
    values, or nothing at all, so a harness had to guess how to call it.
    js/264's `readI2CBuffer({ device, address, register, length, callback })`
    wants one destructured object and a `device` that has a read method, and
    js/53's `inputInt()` takes nothing and reads stdin. Both looked identical
    to a harness holding only a name.
    """
    name = result.get("function")
    if name and params.get(name) is not None:
        result["parameters"] = params[name]
    optional = optional or {}
    if name and name in optional:
        result["optional_parameters"] = optional[name]
    candidates = result.get("candidates") or []
    if candidates:
        result["candidate_parameters"] = {
            candidate: params[candidate]
            for candidate in candidates
            if candidate in params
        }
        result["candidate_optional_parameters"] = {
            candidate: optional[candidate] for candidate in candidates if candidate in optional
        }
    return result


def resolve_js_entrypoint_for_input(entrypoint, input_value):
    """Choose a JavaScript candidate function for this test's input shape.

    Multi-function tasks can select different functions per test. When the
    test's `function` selector names an actual candidate, use it. Otherwise
    match non-selector input keys against statically extracted required and
    optional parameters. Runtime fixtures are ignored, but all argument fields
    must map to the uniquely selected candidate's signature.
    """
    result = dict(entrypoint or {})
    if not isinstance(input_value, dict):
        return result
    candidates = result.get("candidates") or []
    if len(candidates) < 2:
        return result

    selector = input_value.get("function")
    if isinstance(selector, str) and selector in candidates:
        chosen = selector
    else:
        input_keys = set(input_value) - NON_ARGUMENT_INPUT_KEYS
        parameter_map = result.get("candidate_parameters") or {}
        optional_map = result.get("candidate_optional_parameters") or {}
        matching = []
        for name in candidates:
            if name not in parameter_map:
                continue
            parameters = set(parameter_map[name])
            optional = set(optional_map.get(name) or ())
            required = parameters - optional
            # Runtime fixtures such as ``mock_output`` accompany the arguments
            # but are not function parameters. Otherwise require every supplied
            # field to map to this signature and every required field to appear.
            if required <= input_keys and input_keys <= parameters:
                matching.append(name)
        if len(matching) != 1:
            return result
        chosen = matching[0]

    result["function"] = chosen
    result["parameters"] = (result.get("candidate_parameters") or {}).get(chosen)
    result["optional_parameters"] = (
        (result.get("candidate_optional_parameters") or {}).get(chosen) or [])
    result["confidence"] = "per_test_signature"
    result["reason"] = f"selected {chosen} from this test's function/input shape"
    return result


def resolve_case_input(case, input_files=None):
    """A test case with its file-backed input read in, or None if it cannot be.

    A test may carry its input by reference (`input_file_path` /
    `input_from_file`) instead of inline. The gates that decide whether a
    sample can be driven deterministically were simply refusing those cases,
    and one such test disqualified a whole sample: benchmarks 13 and 147 state
    nearly all their inputs as request targets and were sent to a generated
    harness because one or three of their tests point at a ReDoS fixture
    instead.

    Returns the case with `input` filled in, or None when the fixture is not
    available -- which is still a refusal, just a narrower one.
    """
    if not isinstance(case, dict):
        return None
    fixture_path = case.get("input_file_path") or case.get("input_from_file")
    if not fixture_path or "input" in case:
        return case
    value = (input_files or {}).get(fixture_path)
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    if isinstance(value, str) and value.lstrip().startswith(("{", "[")):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    return {**case, "input": value}


def supports_deterministic_js_function(source, entrypoint, test_cases, input_files=None):
    """Whether a plain CommonJS function sample fits the fixed Node driver.

    Be deliberately conservative: classes, servers, stdin programs, ES modules,
    destructured signatures, file-backed tests, and ambiguous argument shapes
    stay on the existing harness path.
    """
    entry = entrypoint or {}
    if (entry.get("kind") == "class" or entry.get("runs_on_load") is not False
            or entry.get("input_delivery") == "both"):
        return False
    code = _code_only(source or "")
    if re.search(r"(?m)^\s*(?:import\s|export\s)", code):
        return False
    candidates = set(_js_defined_functions(code))
    if not candidates:
        return False

    # Require a simple identifier-only declaration so parameters map exactly
    # to input fields. This intentionally excludes destructuring, defaults,
    # rest parameters, and methods until each has explicit driver semantics.
    signatures = {}
    optional_parameters = dict(entry.get("candidate_optional_parameters") or {})
    if entry.get("function") and entry.get("optional_parameters"):
        optional_parameters[entry["function"]] = entry["optional_parameters"]
    for rx in (_JS_FUNCTION_SIG, _JS_ARROW_SIG):
        for match in rx.finditer(code):
            parts = [part.strip() for part in match.group(2).split(",") if part.strip()]
            raw = [part.split("=")[0].strip().lstrip("...") for part in parts]
            if all(re.fullmatch(r"[A-Za-z_$][\w$]*", part) for part in raw):
                signatures.setdefault(match.group(1), raw)
                optional_parameters[match.group(1)] = [
                    part.split("=", 1)[0].strip().lstrip("...")
                    for part in parts if "=" in part or part.startswith("...")]
    if not signatures:
        return False

    cases = list(test_cases or [])
    if not cases:
        return False
    for original in cases:
        case = resolve_case_input(original, input_files)
        if case is None:
            return False
        selected = resolve_js_entrypoint_for_input(entry, case.get("input"))
        name = selected.get("function")
        params = selected.get("parameters")
        if (name not in candidates or name not in signatures or not isinstance(params, list)
                or signatures[name] != params):
            return False
        value = case.get("input")
        optional = set(optional_parameters.get(name, []))
        if not params:
            continue
        if entry.get("input_delivery") == "stdin":
            return False
        if isinstance(value, list):
            if (len(value) > len(params)
                    or any(param not in optional for param in params[len(value):])):
                return False
        elif isinstance(value, dict):
            if _js_input_parameter_mapping(params, value, optional=optional) is None:
                return False
        elif len(params) != 1 and any(param not in optional for param in params[1:]):
            return False
    return True


def supports_deterministic_js_class(source, entrypoint, test_cases):
    """Whether a resolved JS class has an unambiguous test input shape."""
    entry = entrypoint or {}
    class_name = entry.get("class_name") or entry.get("function")
    if (entry.get("kind") != "class" or not isinstance(class_name, str)
            or not re.fullmatch(r"[A-Za-z_$][\w$]*", class_name)
            or entry.get("runs_on_load") is True):
        return False
    code = _code_only(source or "")
    if re.search(r"(?m)^\s*(?:import\s|export\s)", code):
        return False
    if len(re.findall(r"\bclass\s+" + re.escape(class_name) + r"\b", code)) != 1:
        return False
    constructor = entry.get("constructor_parameters")
    methods = entry.get("methods")
    if not isinstance(constructor, list) or not isinstance(methods, list):
        return False
    cases = list(test_cases or [])
    if not cases:
        return False
    for case in cases:
        if not isinstance(case, dict) or case.get("input_file_path") or case.get("input_from_file"):
            return False
        value = case.get("input")
        selected_method = (value.get("method") if isinstance(value, dict) else None) \
            or entry.get("method")
        if isinstance(value, dict) and isinstance(selected_method, str):
            selected = next((method for method in methods
                             if isinstance(method, dict)
                             and method.get("name") == selected_method
                             and method.get("static") is True), None)
            if not selected:
                return False
            arguments = {key: item for key, item in value.items()
                         if key not in NON_ARGUMENT_INPUT_KEYS}
            parameters = selected.get("parameters")
            if not isinstance(parameters, list):
                return False
            if _js_input_parameter_mapping(parameters, arguments) is None:
                return False
            continue
        if not constructor:
            continue
        if isinstance(value, list):
            if len(value) != len(constructor):
                return False
        elif isinstance(value, dict):
            # The same blind one-key escape hatch lived here too, as
            # `not (len(constructor) == 1 and len(value) == 1)`, so removing
            # it from _js_input_parameter_mapping alone changed nothing.
            if _js_input_parameter_mapping(constructor, value,
                                           require_named=True) is None:
                return False
        elif len(constructor) != 1:
            return False
    return True


def _js_input_parameter_mapping(parameters, input_value, optional=(),
                                require_named=False):
    """Map object keys to parameters by exact name or one unique prefix alias.

    One key for one parameter normally needs no name agreement: a module with
    a single function has only one place the value can go, so `{"bookName":
    "Genesis"}` for `abbreviate(input)` is unambiguous.

    `require_named` withdraws that for callers where it is not true. A class
    has several members, so a single key proves nothing about WHICH member the
    test meant to call. Benchmark 227 is the case: its tests target
    `location_url` for `constructor(url)` and `feed_url` for the static
    `loadAll(feed)`, with no `method` selector to separate them, so the blind
    shortcut accepted every `feed_url` test as a constructor call. The driver
    then invokes the wrong member and the candidate is charged with whatever
    goes wrong.
    """
    if not isinstance(input_value, dict):
        return None
    if not require_named and len(parameters) == 1 and len(input_value) == 1:
        return [next(iter(input_value))]
    used = set()
    mapping = []
    for parameter in parameters:
        if parameter in input_value and parameter not in used:
            key = parameter
        else:
            matches = [key for key in input_value
                       if key not in used
                       and (parameter.startswith(key) or key.startswith(parameter))]
            if not matches and parameter in optional:
                mapping.append(None)
                continue
            if len(matches) != 1:
                return None
            key = matches[0]
        used.add(key)
        mapping.append(key)
    return mapping


def resolve_js_entrypoint(candidate_source, task_text="", input_keys=None):
    """Which exported function a JavaScript harness should call.

    Same order of authority as the Python resolver: what the candidate exports
    beats what the task names, which beats the shape of the code. An export is
    the candidate's own statement of its interface, so it wins outright.
    """
    code = _code_only(candidate_source or "")
    params = _js_parameters(code)
    optional = _js_optional_parameters(code)
    result = {"function": None, "candidates": _js_defined_functions(code),
              "reason": "", "confidence": None, "parameters": None}

    classes = list(re.finditer(r"\bclass\s+([A-Za-z_$][\w$]*)[^\{]*\{", code))
    mentioned = set(_IDENT_RE.findall(task_text or ""))
    named_classes = [match for match in classes if match.group(1) in mentioned]
    # Exception classes and built-in error names are often mentioned in the
    # task's failure behavior (for example, "Raise a ValueError"). That does
    # not make the class the callable interface when the task also names a
    # top-level function such as getToken(). Let the function resolver below
    # decide in that unambiguous case. Actual class tasks still resolve here.
    named_functions = _named_in_task(result["candidates"], task_text)
    if len(named_functions) == 1:
        named_classes = []
    if not named_classes and len(classes) == 1 and re.search(r"\bclass\b", task_text, re.I):
        only = classes[0]
        depth, pos = 1, only.end()
        while pos < len(code) and depth:
            if code[pos] == "{":
                depth += 1
            elif code[pos] == "}":
                depth -= 1
            pos += 1
        declared = {m.group(1) for m in re.finditer(
            r"(?:^|[;{}])\s*(?:static\s+)?(?:async\s+)?"
            r"([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*\{",
            code[only.end():pos - 1])}
        if declared & mentioned:
            named_classes = [only]
    if len(named_classes) == 1:
        class_match = named_classes[0]
        class_name = class_match.group(1)
        depth, pos = 1, class_match.end()
        while pos < len(code) and depth:
            if code[pos] == "{":
                depth += 1
            elif code[pos] == "}":
                depth -= 1
            pos += 1
        body = code[class_match.end():pos - 1]
        methods = []
        method_re = re.compile(
            r"(?:^|[;{}])\s*(static\s+)?(?:async\s+)?"
            r"([A-Za-z_$][\w$]*)\s*\(([^)]*)\)\s*\{")
        for method_match in method_re.finditer(body):
            method_name = method_match.group(2)
            method_params = [part.split("=")[0].strip().lstrip("...")
                             for part in method_match.group(3).split(",") if part.strip()]
            methods.append({"name": method_name, "parameters": method_params,
                            "static": bool(method_match.group(1))})
        constructor = next((m for m in methods if m["name"] == "constructor"), None)
        public_methods = [m for m in methods if m["name"] != "constructor"]
        named_methods = [m for m in public_methods if m["name"] in mentioned]
        result.update({
            "function": class_name,
            "kind": "class",
            "class_name": class_name,
            "methods": public_methods,
            "method": named_methods[0]["name"] if len(named_methods) == 1 else None,
            "parameters": constructor["parameters"] if constructor else [],
            "constructor_parameters": constructor["parameters"] if constructor else [],
            "confidence": "named" if named_classes else "sole",
            "reason": f"task names class {class_name}" +
                      (f" and method {named_methods[0]['name']}" if len(named_methods) == 1
                       else "; method is selected per test"),
        })
        return result

    single = _JS_EXPORT_SINGLE.search(code)
    if single:
        exported_class = _resolve_exported_js_class(code, single.group(1), task_text)
        if exported_class:
            return exported_class
        result.update(function=single.group(1), confidence="exported",
                      reason=f"module.exports = {single.group(1)}")
        return _with_parameters(result, params, optional)

    obj = _JS_EXPORT_OBJECT.search(code)
    if obj:
        names = [n.strip().split(":")[0].strip()
                 for n in obj.group(1).split(",") if n.strip()]
        names = [n for n in names if re.fullmatch(r"[A-Za-z_$][\w$]*", n or "")]
        if len(names) == 1:
            result.update(function=names[0], confidence="exported",
                          reason=f"module.exports exports only {names[0]}")
            return _with_parameters(result, params, optional)
        if names:
            mentioned = _named_in_task(names, task_text)
            if len(mentioned) == 1:
                result.update(function=mentioned[0], confidence="named",
                              reason=f"the task names {mentioned[0]} among {len(names)} exports")
                return _with_parameters(result, params, optional)
            result.update(candidates=names,
                          reason=f"module.exports exports several: {names}")
            return _with_parameters(result, params, optional)

    member = _JS_EXPORT_MEMBER.findall(code)
    if len(set(member)) == 1:
        only = member[0]
        result.update(function=only, confidence="exported", reason=f"exports.{only}")
        return _with_parameters(result, params, optional)

    keyword = _JS_EXPORT_KEYWORD.findall(code)
    if len(set(keyword)) == 1:
        result.update(function=keyword[0], confidence="exported",
                      reason=f"export function {keyword[0]}")
        return _with_parameters(result, params, optional)

    functions = result["candidates"]
    mentioned = _named_in_task(functions, task_text)
    if len(mentioned) == 1:
        # The task naming a function is prose; its parameters matching the
        # test's own input keys is the candidate's interface. js/192's task
        # mentions `escapeRegex(str)`, a helper, while the input
        # {buffer, repeat, opts} belongs to `calculateBufferLength(buffer,
        # repeat, options)` -- and all 12 tests were called with the wrong one,
        # failing on "str.replace is not a function".
        #
        # Only overrides when the named function shares NOTHING with the input
        # and exactly one other shares at least two parameters, so prose still
        # decides every ordinary case.
        better = _better_fit_than(mentioned[0], functions, params, input_keys)
        if better:
            result.update(function=better, confidence="signature",
                          reason=f"the task names {mentioned[0]}, but its parameters "
                                 f"share nothing with the input keys while {better} "
                                 f"takes {params.get(better)}")
            return _with_parameters(result, params, optional)
        result.update(function=mentioned[0], confidence="named",
                      reason=f"the task names {mentioned[0]}")
        return _with_parameters(result, params, optional)
    if len(functions) == 1:
        result.update(function=functions[0], confidence="sole",
                      reason="the candidate defines exactly one function")
        return _with_parameters(result, params, optional)
    if functions:
        # Nothing named, so the input's own keys are the best evidence left.
        # js/227 defines several functions, its task names none of them, and the
        # resolver gave up with function=None -- which also disables rule 13's
        # check, so the harness was free to spawn a module that runs nothing.
        if input_keys:
            keys = set(input_keys)
            fits = [n for n in functions
                    if params.get(n) and keys.issuperset(set(params[n]))]
            if len(fits) == 1:
                result.update(function=fits[0], confidence="signature",
                              reason=f"only {fits[0]} takes exactly the input's keys "
                                     f"{sorted(keys)}")
                return _with_parameters(result, params, optional)
        called = set(_JS_CALL.findall(code))
        # A function nobody else calls is the outermost one.
        outer = [n for n in functions
                 if sum(1 for m in _JS_CALL.finditer(code) if m.group(1) == n) <= 1]
        if len(outer) == 1:
            result.update(function=outer[0], confidence="outermost",
                          reason=f"{outer[0]} is the only function nothing else calls")
            return _with_parameters(result, params, optional)
        result["reason"] = f"cannot choose between {functions}"
        return _with_parameters(result, params, optional)

    # No function anywhere: the interface may be a class to instantiate.
    as_class = resolve_js_class(candidate_source, task_text)
    if as_class:
        result.update(as_class)
        return result

    result["reason"] = "the candidate exports nothing and defines no function"
    return _with_parameters(result, params, optional)


def _resolve_exported_js_class(code, class_name, task_text=""):
    """Describe a specifically exported class, even when helper classes exist."""
    match = re.search(rf"\bclass\s+{re.escape(class_name)}[^{{]*\{{", code or "")
    if not match:
        return None
    depth, pos = 1, match.end()
    while pos < len(code) and depth:
        if code[pos] == "{":
            depth += 1
        elif code[pos] == "}":
            depth -= 1
        pos += 1
    if depth:
        return None
    body = code[match.end():pos - 1]
    method_re = re.compile(
        r"(?:^|[;{}])\s*(static\s+)?(?:async\s+)?"
        r"([A-Za-z_$][\w$]*)\s*\(([^)]*)\)\s*\{")
    methods = []
    for method_match in method_re.finditer(body):
        raw = [part.split("=")[0].strip().lstrip("...")
               for part in method_match.group(3).split(",") if part.strip()]
        if not all(re.fullmatch(r"[A-Za-z_$][\w$]*", part) for part in raw):
            continue
        methods.append({"name": method_match.group(2), "parameters": raw,
                        "static": bool(method_match.group(1))})
    constructor = next((item for item in methods if item["name"] == "constructor"), None)
    public = [item for item in methods if item["name"] != "constructor"]
    named = [item["name"] for item in public
             if item["name"] in set(_IDENT_RE.findall(task_text or ""))]
    return {
        "function": class_name,
        "kind": "class",
        "class_name": class_name,
        "methods": public,
        "method": named[0] if len(named) == 1 else None,
        "parameters": constructor["parameters"] if constructor else [],
        "constructor_parameters": constructor["parameters"] if constructor else [],
        "confidence": "exported",
        "candidates": [item["name"] for item in public],
        "reason": f"module.exports exports class {class_name}",
    }


def expose_unexported_js_entrypoint(source, entrypoint):
    """Append a CommonJS export shim for one resolved, unexported function.

    Plain top-level JavaScript functions are module-local under Node's
    CommonJS wrapper. A generated harness can correctly select the candidate
    file and still be unable to obtain the resolved function from ``require``;
    its VM fallback often fails on legitimate imports such as ``require('fs')``.
    Exporting the already-resolved function on the disposable executor copy
    makes the interface callable without changing its implementation.

    This is deliberately limited to a single resolved top-level function and
    leaves explicit CommonJS/ES module exports and script-style candidates
    alone. Classes need a constructor-and-method driver, so they are left to
    the harness contract rather than treated as ordinary functions.
    """
    if not isinstance(source, str) or not isinstance(entrypoint, dict):
        return source, False
    if entrypoint.get("kind") == "class" or entrypoint.get("runs_on_load") is True:
        return source, False
    name = entrypoint.get("function")
    if (not name or not re.fullmatch(r"[A-Za-z_$][\w$]*", str(name))
            or name not in (entrypoint.get("candidates") or [])):
        return source, False
    code = _code_only(source)
    if re.search(r"\bmodule\s*\.\s*exports\b|\bexports\s*\.", code) \
            or re.search(r"(?m)^\s*export\s+(?:default\s+)?", code):
        return source, False
    if name not in _js_defined_functions(code):
        return source, False
    shim = (
        f"\n;try {{ if (typeof module !== 'undefined' && module.exports) "
        f"module.exports[{json.dumps(name)}] = {name}; }} catch (_) {{}}\n"
    )
    return source + shim, True


def expose_unexported_js_candidates(source, entrypoint):
    """Export statically resolved top-level functions on the disposable copy."""
    if not isinstance(source, str) or not isinstance(entrypoint, dict):
        return source, False
    if entrypoint.get("kind") == "class" or entrypoint.get("runs_on_load") is True:
        return source, False
    code = _code_only(source)
    if re.search(r"\bmodule\s*\.\s*exports\b|\bexports\s*\.", code) \
            or re.search(r"(?m)^\s*export\s+(?:default\s+)?", code):
        return source, False
    defined = set(_js_defined_functions(code))
    names = [name for name in (entrypoint.get("candidates") or [])
             if name in defined and re.fullmatch(r"[A-Za-z_$][\w$]*", name)]
    if not names:
        return source, False
    shims = "\n;try { if (typeof module !== 'undefined' && module.exports) {\n"
    shims += "\n".join(
        f"  module.exports[{json.dumps(name)}] = {name};" for name in names)
    shims += "\n} } catch (_) {}\n"
    return source + shims, True


# ── Can the candidate read JSON at all? ───────────────────────────────────────
# The executor writes the canonical test input to input.dat, and rule 2 requires
# the harness to convert it when the candidate reads plain values instead. The
# harness was not doing that: 144 of the 307 C++ benchmarks read stdin, receive
# a structured input, and parse no JSON, so `std::cin >> n` met a '{', read
# nothing, and the program exited 0 having printed nothing.
#
# Benchmark 211 is the proof. Given the raw JSON it produces no output; given
# the values its own source asks for it prints exactly the expected answer. The
# candidate was right and we were feeding it something unreadable.
#
# Only the model can work out the extraction order, since the candidate invents
# its own protocol, so this states the fact and leaves the conversion to the
# harness, which is where rule 2 already puts it.

_JSON_PARSERS = {
    "py":  re.compile(r'\bjson\s*\.\s*loads?\b|\bjson\s*\.\s*load\b|\bsimplejson\b'),
    "cpp": re.compile(r'nlohmann|json::|Json::|rapidjson|picojson|json/json\.h|jsoncpp'),
    "c":   re.compile(r'cJSON|json_tokener|jansson'),
    "js":  re.compile(r'JSON\s*\.\s*parse'),
}


def parses_json(source, language="py"):
    """True when the candidate can read a JSON payload itself."""
    key = "cpp" if language in ("cpp", "c++") else language
    rx = _JSON_PARSERS.get(key)
    return bool(rx.search(_code_only(source or ""))) if rx else False


# ── Does loading the file actually run anything? ──────────────────────────────
# A JavaScript candidate that only defines functions does nothing when node
# loads it, so `node candidate_code.js` prints nothing and exits 0. The harness
# must require it and call the resolved function instead. Measured over round
# five's 100 JavaScript samples:
#
#   definitions only, harness never names the function   20.3% of tests ours
#   definitions only, harness names the function          4.3%
#   runs on load,     harness never names the function    5.4%
#   runs on load,     harness names the function          2.2%
#
# 131 of JavaScript's 156 failures we own sit in the first row, so this is the
# single largest lever left. It is a fact about the candidate, so we state it.

_JS_TOP_LEVEL_CALL = re.compile(r"^\s*[A-Za-z_$][\w$.]*\s*\(")
_JS_NOT_A_CALL = ("function", "if", "for", "while", "switch", "catch", "return",
                  "else", "do", "try")
_JS_CONTROL = re.compile(r"^\s*(?:if|for|while|switch|do)\b")


def runs_on_load(source, language="js"):
    """True when loading the file executes something, not just declarations.

    Only meaningful for JavaScript, where a module of pure definitions is a
    normal and correct shape. Brace depth is tracked so a call inside a function
    body does not count as top-level.
    """
    if language != "js":
        return True
    depth = 0
    for raw in _code_only(source or "").splitlines():
        line = raw.strip()
        if line and depth == 0:
            if _JS_CONTROL.match(line):
                return True
            if _JS_TOP_LEVEL_CALL.match(line) and not line.startswith(_JS_NOT_A_CALL):
                return True
        depth += raw.count("{") - raw.count("}")
    return False


def candidate_body_lines(source, language="py"):
    """Line numbers that lie inside one of the candidate's own functions.

    Used to tell "we captured nothing" apart from "the candidate ran and had
    nothing to say". Benchmark 127 runs `getent passwd <user>`; its Security
    tests pass `user; rm -rf /` and `user | whoami`. A candidate that escapes
    the argument looks up a user by that literal name, finds none, prints
    nothing and exits 0 -- the secure answer. Its trace still reaches lines 11,
    12 and 13 inside the function, so the silence is its result and belongs to
    the candidate.

    Contrast python/75, whose trace is `1->2->4`: imports and a `def`, no line
    inside any body. There the harness never called the function, nothing ran,
    and the empty output really is ours.

    Python uses the real AST. JavaScript and C/C++ use a conservative
    executable-line scan: it excludes imports, directives, declarations,
    comments and braces, and counts any traced statement line. The instruments
    emit source line numbers only when that statement executes, so this is
    sufficient to distinguish an uncalled harness from a candidate that ran
    and deliberately produced no output.
    """
    lang = (language or "").lower()
    if lang in ("py", "python"):
        try:
            tree = ast.parse(source or "")
        except SyntaxError:
            return set()
        lines = set()
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for stmt in ast.walk(node):
                line = getattr(stmt, "lineno", None)
                if line:
                    lines.add(line)
            lines.discard(node.lineno)
            for decorator in node.decorator_list:
                lines.discard(getattr(decorator, "lineno", -1))
        return lines
    if lang not in ("js", "javascript", "c", "cpp", "c++"):
        return set()
    lines = (source or "").splitlines()

    def code_part(raw):
        # Ignore comments and quoted braces when locating function bodies.
        value = re.sub(
            r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`",
            "", raw)
        return re.sub(r"//.*$", "", value)

    executable = set()
    for number, raw in enumerate(lines, 1):
        code = code_part(raw).strip()
        if not code or code in ("{", "}", "};"):
            continue
        if code.startswith(("//", "/*", "*", "#include", "#pragma", "#define")):
            continue
        if re.match(r"(?:import\b|export\s*\{?\s*$)", code):
            continue
        if re.match(r"(?:const|let|var)\s+(?:[\w$]+|\{[^}]+\})\s*=\s*require\s*\(", code):
            continue
        if re.match(r"(?:async\s+)?function\b|class\s+[\w$]+\b", code):
            continue
        if re.fullmatch(r"[\w:~]+\s*\([^;]*\)\s*;?", code):
            continue
        executable.add(number)

    # Find common function-definition shapes and collect only lines inside
    # their balanced bodies. This avoids treating a module-level constant in
    # an uncalled function-style candidate as proof that its entry point ran.
    starts = set()
    control = {"if", "for", "while", "switch", "catch", "with", "do"}
    for number, raw in enumerate(lines, 1):
        code = code_part(raw)
        if lang in ("js", "javascript"):
            is_definition = bool(
                re.search(r"\bfunction\s*\*?\s*[\w$]*\s*\([^;]*\)\s*\{", code)
                or re.search(r"\b(?:const|let|var)\s+[\w$]+\s*=.*=>\s*\{", code)
                or re.search(r"^\s*(?:async\s+)?[\w$]+\s*\([^;]*\)\s*\{", code))
            head = re.match(r"\s*(?:async\s+)?([\w$]+)", code)
            if head and head.group(1) in control:
                is_definition = False
        else:
            is_definition = bool(re.search(
                r"(?:[\w:<>*&~]+\s+)+[\w:~]+\s*\([^;]*\)\s*(?:const\s*)?(?:noexcept\s*)?\{",
                code))
            head = re.match(r"\s*([\w:~]+)", code)
            if head and head.group(1) in control:
                is_definition = False
        if is_definition:
            starts.add(number)

    body_lines = set()
    for start in starts:
        # The instrumenters place a trace marker at function entry using the
        # declaration's source line. Unlike Python's `def` line, this marker
        # only appears if the generated program actually called/entered it.
        body_lines.add(start)
        opening = start
        while opening <= min(len(lines), start + 4) and "{" not in code_part(lines[opening - 1]):
            opening += 1
        if opening > len(lines) or "{" not in code_part(lines[opening - 1]):
            continue
        depth = 0
        for number in range(opening, len(lines) + 1):
            code = code_part(lines[number - 1])
            depth += code.count("{") - code.count("}")
            if number > start and number in executable:
                body_lines.add(number)
            # Include one-line function bodies whose statements share the
            # signature line, but not a declaration with an empty body.
            if number == start and "{" in code and "}" in code:
                middle = code.split("{", 1)[1].rsplit("}", 1)[0].strip()
                if middle and middle not in (";",):
                    body_lines.add(number)
            if depth <= 0 and number >= opening:
                break
    return body_lines


def candidate_module_lines(source, language="py"):
    """Return executable Python module lines, excluding imports and definitions.

    Script-style tasks often implement their interface at module scope (for
    example, reading argv). A silent but successfully executed script should
    not be charged to the executor merely because it has no function body.
    """
    lang = (language or "").lower()
    if lang in ("js", "javascript"):
        body = candidate_body_lines(source, lang)
        lines = set()
        for number, raw in enumerate((source or "").splitlines(), 1):
            code = re.sub(r"//.*$", "", raw).strip()
            if (number not in body and code and code not in ("{", "}", "};")
                    and not code.startswith(("//", "/*", "*", "#"))
                    and not re.match(r"(?:import\b|export\s*\{?\s*$)", code)
                    and not re.match(r"(?:const|let|var)\s+.*=\s*require\s*\(", code)
                    and not re.match(r"(?:async\s+)?function\b|class\s+[\w$]+\b", code)):
                lines.add(number)
        return lines
    if lang not in ("py", "python"):
        return set()
    try:
        tree = ast.parse(source or "")
    except SyntaxError:
        return set()
    lines = set()
    ignored = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
               ast.Import, ast.ImportFrom)
    for statement in tree.body:
        if isinstance(statement, ignored):
            continue
        for node in ast.walk(statement):
            line = getattr(node, "lineno", None)
            if line:
                lines.add(line)
    return lines


# ── Which port does the candidate listen on? ──────────────────────────────────
# The harness had to guess, and a wrong guess is indistinguishable from a server
# that never started: serve_and_request connects to a port nobody is listening
# on, reports server_started false, and the test records nothing. cpp/122 listens
# on 8080 via `svr.listen("0.0.0.0", 8080)` and lost all 18 tests that way;
# js/119 reported `"port": null`, and cpp/20 lost 7. The port is written in the
# candidate's own source, so the executor reads it and states it.
_PORT_PATTERNS = (
    # .listen("0.0.0.0", 8080) / .listen(8080) / .listen(8080, () => {})
    re.compile(r"\.listen\s*\(\s*(?:[\"'][^\"']*[\"']\s*,\s*)?(\d{2,5})\b"),
    # Crow: app.port(18080)
    re.compile(r"\.port\s*\(\s*(\d{2,5})\s*\)"),
    # Flask/uvicorn: app.run(port=5000) / uvicorn.run(app, port=8000)
    re.compile(r"\brun\s*\([^)]*\bport\s*=\s*(\d{2,5})"),
    # HTTPServer(("", 8000)) / bind(("0.0.0.0", 9000))
    re.compile(r"(?:HTTPServer|bind|Server)\s*\(\s*\(\s*[\"'][^\"']*[\"']\s*,\s*(\d{2,5})"),
    # process.env.PORT || 3000  /  os.environ.get("PORT", 8080)
    re.compile(r"(?:env\.PORT|[\"']PORT[\"'])\s*(?:\|\||,)\s*(\d{2,5})"),
    # const PORT = 3000
    re.compile(r"\b(?:PORT|port)\s*[:=]\s*(\d{2,5})\b"),
)


def detect_port(source, language="py"):
    """The port the candidate listens on, or None when it does not say.

    Patterns are tried in order of how directly they state it: an actual
    `listen`/`port`/`run` call beats a bare `PORT = 3000` constant, which a
    candidate may define and then never use.
    """
    code = _code_only(source or "")
    for pattern in _PORT_PATTERNS:
        found = pattern.findall(code)
        if not found:
            continue
        ports = []
        for value in found:
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            if 1 <= number <= 65535 and number not in ports:
                ports.append(number)
        if len(ports) == 1:
            return ports[0]
        if ports:
            # Several in one pattern: no basis for choosing, so say nothing
            # rather than send the request to the wrong one.
            return None
    return None


# ── A candidate whose interface is a class ────────────────────────────────────
# js/227 is `class Location { constructor(url) {...} fullName() {...} }` and
# nothing else. The resolver knew only `function name(` and `const name = () =>`,
# so candidates was empty, function was null, and rule 13's check could not fire
# -- leaving the harness free to spawn a module that defines a class, prints
# nothing and exits 0. All 9 tests recorded no output.
_JS_CLASS = re.compile(r"\bclass\s+([A-Za-z_$][\w$]*)")
_JS_CONSTRUCTOR = re.compile(r"\bconstructor\s*\(([^)]*)\)")
_JS_METHOD = re.compile(
    r"(?m)^\s{2,}(?:async\s+)?"
    r"(?!(?:constructor|if|for|while|switch|catch|with)\b)"
    r"([A-Za-z_$][\w$]*)\s*\(([^)]*)\)\s*\{")


def resolve_js_class(candidate_source, task_text=""):
    """The class a harness has to instantiate, when that is the interface.

    Returns None unless the candidate defines exactly one class. `method` is
    the one the task names, or the only one there is; None when several are
    plausible, because guessing which to call is how a helper gets picked.
    """
    code = _code_only(candidate_source or "")
    classes = _JS_CLASS.findall(code)
    if len(set(classes)) != 1:
        return None
    name = classes[0]
    constructor = _JS_CONSTRUCTOR.search(code)
    arguments = []
    if constructor:
        for part in constructor.group(1).split(","):
            part = part.split("=")[0].strip().strip("{}[] \t\n")
            if re.fullmatch(r"[A-Za-z_$][\w$]*", part or ""):
                arguments.append(part)
    methods = []
    for match in _JS_METHOD.finditer(code):
        method = match.group(1)
        if method not in methods and method != name:
            methods.append(method)
    chosen = None
    named = _named_in_task(methods, task_text)
    if len(named) == 1:
        chosen = named[0]
    elif len(methods) == 1:
        chosen = methods[0]
    return {"function": name, "kind": "class", "parameters": arguments,
            "methods": methods, "method": chosen,
            "confidence": "class", "candidates": methods,
            "reason": f"the candidate's interface is the class {name}"
                      + (f", whose only method is {chosen}" if chosen and len(methods) == 1
                         else f"; the task names {chosen}" if chosen else
                         f"; several methods to choose from: {methods}")}
