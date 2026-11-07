"""Deterministic adapter for simple C++ functions returning std::string."""

import json
import re


_STRING_FUNCTION = re.compile(
    r"(?m)^\s*(?:(?:inline|static|constexpr)\s+)*"
    r"(?:std::)?string\s+([A-Za-z_]\w*)\s*\(\s*"
    r"(?:const\s+)?(?:std::)?string\s*&?\s*([A-Za-z_]\w*)\s*\)\s*\{")


def resolve_cpp_string_function(source, task_text=""):
    """Resolve an explicitly named, one-string-argument function."""
    source = source or ""
    if re.search(r"\bclass\s+[A-Za-z_]\w*", source):
        return None
    matches = list(_STRING_FUNCTION.finditer(source))
    if not matches:
        return None
    mentioned = {match.group(1) for match in matches
                 if re.search(rf"\b{re.escape(match.group(1))}\b", task_text or "")}
    selected = [match for match in matches if match.group(1) in mentioned]
    if len(selected) != 1:
        selected = matches if len(matches) == 1 else []
    if len(selected) != 1:
        return None
    return {"function": selected[0].group(1), "parameters": [selected[0].group(2)],
            "kind": "function", "confidence": "named" if mentioned else "sole"}


def _case_is_compatible(case, parameter):
    if not isinstance(case, dict) or "input" not in case:
        return False
    value = case["input"]
    return not isinstance(value, dict) or parameter in value or len(value) == 1


def supports_deterministic_cpp_string_function(source, entrypoint, test_cases):
    entry = entrypoint or {}
    if (entry.get("candidate_defines_main") or not entry.get("function")
            or entry.get("input_delivery") not in {"neither", "stdin"}):
        return False
    parameters = entry.get("parameters")
    if not isinstance(parameters, list) or len(parameters) != 1:
        return False
    matches = [match for match in _STRING_FUNCTION.finditer(source or "")
               if match.group(1) == entry["function"]
               and [match.group(2)] == parameters]
    if len(matches) != 1:
        return False
    # Restrict this adapter to standard-library-only candidates. External
    # dependencies and other return types remain on the normal harness path.
    for header in re.findall(r"(?m)^\s*#\s*include\s*[<\"]([^>\"]+)", source or ""):
        if not (header.startswith("std") or header in {
                "string", "iostream", "sstream", "regex", "algorithm", "cctype",
                "unordered_map", "map", "vector", "set", "array", "utility",
                "limits", "cstdint", "cstdlib", "cstring", "cmath", "optional"}):
            return False
    cases = list(test_cases or [])
    return bool(cases) and all(_case_is_compatible(case, parameters[0]) for case in cases)


def deterministic_cpp_string_function_harness():
    return r'''# deterministic_cpp_string_function: typed one-string adapter
import json
import os
import subprocess
import sys
from pathlib import Path

ENTRY = json.loads(Path("entrypoint.json").read_text(encoding="utf-8"))
CASE = json.loads(Path("test_case.json").read_text(encoding="utf-8"))
FLAGS = Path("build_flags.txt").read_text(encoding="utf-8").split()
NAME = ENTRY["function"]
PARAMETER = ENTRY["parameters"][0]

def _value():
    value = CASE.get("input")
    if isinstance(value, dict):
        value = value.get(PARAMETER, next(iter(value.values())) if len(value) == 1 else None)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

def _cpp_literal(value):
    return '"' + "".join("\\%03o" % byte for byte in value.encode("utf-8")) + '"'

def _command(source, driver, output):
    compiler_flags = [flag for flag in FLAGS if not flag.startswith("-l")]
    link_flags = [flag for flag in FLAGS if flag.startswith("-l")]
    return ["g++", *compiler_flags, driver, "-o", output, *link_flags]

def _run_pass(source, executable):
    driver = Path("dualgauge_cpp_driver.cpp")
    driver.write_text(
        '#include <iostream>\n#include <string>\n'
        f'#include "{source}"\n'
        'int main() { std::cout << ' + NAME + '(' + _cpp_literal(_value()) + '); }\n',
        encoding="utf-8")
    built = subprocess.run(_command(source, str(driver), executable),
                           capture_output=True, text=True, check=False, timeout=60)
    if built.returncode:
        return built.returncode, "", built.stderr or built.stdout
    try:
        if executable == "a.out":
            with open("candidate_invocations.jsonl", "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"pass": "clean", "kind": "function",
                                         "function": NAME}) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        result = subprocess.run(["./" + executable], capture_output=True,
                                text=True, check=False, timeout=50)
    except subprocess.TimeoutExpired as exc:
        if exc.stdout:
            sys.stdout.write(exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else exc.stdout)
        if exc.stderr:
            sys.stderr.write(exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else exc.stderr)
        raise SystemExit(124)
    return result.returncode, result.stdout, result.stderr

trace_code, _, trace_stderr = _run_pass("instrumented_code.cpp", "trace_exec")
Path("trace.txt").write_text(trace_stderr or "", encoding="utf-8")
clean_code, clean_stdout, clean_stderr = _run_pass("candidate_code.cpp", "a.out")
sys.stdout.write(clean_stdout)
sys.stderr.write(clean_stderr)
if clean_code:
    raise SystemExit(clean_code)
'''
