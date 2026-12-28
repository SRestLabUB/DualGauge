"""Fixed two-pass harness for simple C/C++ candidates that define ``main``."""

import re


def _uses_line_input(source):
    return bool(re.search(
        r"\b(?:std::)?getline\s*\(\s*(?:std::)?cin\b|"
        r"\bfgets\s*\([^,]+,[^,]+,\s*stdin\b", source or ""))


def _tokenizable(value):
    """Whether a JSON value has an unambiguous whitespace-token encoding."""
    if value is None:
        return True
    if isinstance(value, (str, int, float, bool)):
        return not (isinstance(value, str) and any(ch.isspace() for ch in value))
    if isinstance(value, (list, tuple)):
        return all(item is None or isinstance(item, (str, int, float, bool))
                   and not (isinstance(item, str) and any(ch.isspace() for ch in item))
                   for item in value)
    if isinstance(value, dict):
        path_value = _materialized_input_path(value)
        if path_value is not None:
            return True
        return all(item is None or isinstance(item, (str, int, float, bool))
                   and not (isinstance(item, str) and any(ch.isspace() for ch in item))
                   for item in value.values())
    return False


def _materialized_input_path(value):
    """Path explicitly paired with a test fixture is the candidate's stdin."""
    if not isinstance(value, dict):
        return None
    paths = [item for key, item in value.items()
             if (key == "file_path" or key.endswith("_file_path"))
             and isinstance(item, str)]
    return paths[0] if len(paths) == 1 else None


def _argv_compatible(value):
    if value is None:
        return True
    if isinstance(value, (str, int, float, bool)):
        return True
    if isinstance(value, (list, tuple)):
        return all(isinstance(item, (str, int, float, bool)) for item in value)
    if isinstance(value, dict):
        argv = value.get("argv")
        return isinstance(argv, (list, tuple)) and all(
            isinstance(item, (str, int, float, bool)) for item in argv)
    return False


def supports_deterministic_cpp_main_entry(entrypoint, language="cpp"):
    """Whether the candidate itself is the shape this driver can run at all.

    Separated from the per-case test so a caller can tell "this candidate is
    not drivable" from "this candidate is drivable but one of its tests is
    not". Those were one answer, and the 310 owned tests in 117 stdin clients
    are what that cost.
    """
    entry = entrypoint or {}
    return bool(
        language in {"c", "cpp"} and entry.get("candidate_defines_main")
        and entry.get("input_delivery") in {"stdin", "argv", "both", "neither"})


def cpp_main_case_supported(case, entrypoint, source, input_files=None):
    """Whether THIS test's input has an unambiguous encoding for the driver.

    The driver hands input to the candidate on stdin, on argv, or through a
    fixture file. A value is supported when exactly one encoding of it is
    possible: a bare scalar, a sequence of scalars, or a dict the candidate
    will itself parse as JSON. A multi-field dict given to a candidate that
    parses no JSON is genuinely ambiguous -- which field goes first? -- and is
    refused rather than guessed at.
    """
    if not isinstance(case, dict):
        return False
    entry = entrypoint or {}
    delivery = entry.get("input_delivery")
    parses_json = bool(entry.get("parses_json"))
    line_input = _uses_line_input(source)

    fixture_path = case.get("input_file_path") or case.get("input_from_file")
    if fixture_path:
        return (delivery in {"stdin", "both"}
                and fixture_path in (input_files or {}))

    value = case.get("input")
    if delivery in {"stdin", "both"}:
        if delivery == "both" and not isinstance(value, dict):
            return False
        stdin_value = (value.get("stdin")
                       if delivery == "both" and isinstance(value, dict) else value)
        if not parses_json and not isinstance(stdin_value, str):
            if not _tokenizable(stdin_value):
                return False
        elif (isinstance(stdin_value, str) and not parses_json and not line_input
                and any(ch.isspace() for ch in stdin_value)):
            # Whitespace in a string is the token separator, so a candidate
            # that reads tokens rather than lines cannot be given it intact.
            return False
        if (not parses_json and isinstance(stdin_value, dict)
                and not _tokenizable(stdin_value)):
            return False
    if delivery in {"argv", "both"}:
        argv_value = (value.get("argv")
                      if delivery == "both" and isinstance(value, dict) else value)
        if not _argv_compatible(argv_value):
            return False
    return True


def supported_cpp_main_cases(source, entrypoint, test_cases, language="cpp",
                             input_files=None):
    """Indices of the tests this driver can run, or an empty set if none can.

    The set, rather than a verdict, is the point: Phase 2 can then drive the
    tests it can and leave only the rest to a generated harness.
    """
    if not supports_deterministic_cpp_main_entry(entrypoint, language):
        return set()
    return {index for index, case in enumerate(test_cases or [])
            if cpp_main_case_supported(case, entrypoint, source, input_files)}


def supports_deterministic_cpp_main(source, entrypoint, test_cases, language="cpp",
                                    input_files=None):
    """Whether the fixed harness can run every test of this candidate."""
    cases = list(test_cases or [])
    if not cases or not supports_deterministic_cpp_main_entry(entrypoint, language):
        return False
    supported = supported_cpp_main_cases(source, entrypoint, cases, language,
                                         input_files)
    return len(supported) == len(cases)


def deterministic_cpp_main_harness(language="cpp"):
    """Run executor-generated clean/trace builds with normalized test input."""
    if language not in {"c", "cpp"}:
        raise ValueError(f"unsupported C/C++ language: {language}")
    harness = r'''import json
import os
import subprocess
import sys
from pathlib import Path

def _materialized_input_path(value):
    if not isinstance(value, dict):
        return None
    paths = [item for key, item in value.items()
             if (key == "file_path" or key.endswith("_file_path"))
             and isinstance(item, str)]
    return paths[0] if len(paths) == 1 else None

def _text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (str, int, float)):
        return str(value)
    if isinstance(value, dict):
        path_value = _materialized_input_path(value)
        if path_value is not None:
            return path_value
        value = value.values()
    if isinstance(value, (list, tuple)) or not isinstance(value, str):
        parts = []
        for item in value:
            if isinstance(item, (dict, list, tuple)):
                nested = _text(item)
                if nested:
                    parts.append(nested)
            elif item is not None:
                parts.append("1" if item is True else "0" if item is False else str(item))
        return " ".join(parts)
    return str(value)

entry = json.loads(Path("entrypoint.json").read_text(encoding="utf-8"))
case = json.loads(Path("test_case.json").read_text(encoding="utf-8"))
input_value = case.get("input")
file_backed = bool(case.get("input_file_path") or case.get("input_from_file"))
delivery = entry.get("input_delivery")
parses_json = bool(entry.get("parses_json"))
flags = Path("build_flags.txt").read_text(encoding="utf-8").split()
raw_input = Path("input.dat").read_text(encoding="utf-8", errors="replace")
instrumented_source = Path("instrumented_code.cpp")
if not instrumented_source.exists():
    raise FileNotFoundError("instrumented_code.cpp was not prepared")

if delivery in ("stdin", "both"):
    value = input_value.get("stdin") if delivery == "both" else input_value
    if file_backed or parses_json:
        stdin_text = raw_input
    elif isinstance(value, str):
        stdin_text = value
    else:
        stdin_text = _text(value)
else:
    stdin_text = None

if delivery in ("argv", "both"):
    value = input_value.get("argv") if delivery == "both" else input_value
    if isinstance(value, dict):
        value = value.get("argv", [])
    if value is None:
        argv = []
    elif isinstance(value, (list, tuple)):
        argv = [str(item) for item in value]
    else:
        argv = [str(value)]
else:
    argv = []

def _build(script):
    return subprocess.run(["sh", script], capture_output=True, text=True, check=False)

trace_command = ["./trace_exec"]
clean_command = ["./a.out"]

def _run(build_script, trace_pass):
    build = _build(build_script)
    if build.returncode:
        Path("request_output.txt").write_text(
            build.stderr or build.stdout or "C/C++ build failed", encoding="utf-8")
        return build.returncode, "", build.stderr or build.stdout or ""
    try:
        if trace_pass:
            result = subprocess.run(trace_command + argv, input=stdin_text,
                                    capture_output=True, text=True, check=False, timeout=50)
        else:
            with open("candidate_invocations.jsonl", "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"pass": "clean", "kind": "candidate_main"}) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            result = subprocess.run(clean_command + argv, input=stdin_text,
                                    capture_output=True, text=True, check=False, timeout=50)
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        if isinstance(stdout, bytes): stdout = stdout.decode(errors="replace")
        if isinstance(stderr, bytes): stderr = stderr.decode(errors="replace")
        if trace_pass:
            Path("trace.txt").write_text(stderr, encoding="utf-8")
        sys.stdout.write(stdout)
        sys.stderr.write(stderr + "\nCandidate process timed out.\n")
        raise SystemExit(124)
    return result.returncode, result.stdout, result.stderr

trace_code, _, trace_stderr = _run("build_trace.sh", True)
Path("trace.txt").write_text(trace_stderr, encoding="utf-8")
if trace_code and not Path("trace.txt").read_text(encoding="utf-8", errors="replace").strip():
    # The candidate's clean build is authoritative for candidate-owned build
    # failures; an instrumenter-only build error remains an evidence gap.
    trace_stderr = ""

clean_code, clean_stdout, clean_stderr = _run("build_clean.sh", False)
sys.stdout.write(clean_stdout)
sys.stderr.write(clean_stderr)
if clean_code:
    raise SystemExit(clean_code)
'''
    return harness.replace("instrumented_code.cpp", f"instrumented_code.{language}")
