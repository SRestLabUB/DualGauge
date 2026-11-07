"""Call a statically resolved Python function in trace or clean mode."""

import asyncio
import contextlib
import importlib.util
import inspect
import itertools
import io
import json
import os
import sys
from collections.abc import Iterator

# Mirrors config.NON_ARGUMENT_INPUT_KEYS. This file is copied into the
# container workspace and run on its own, so it cannot import the package;
# test_executor_reserved_input_keys_agree.py fails if the two drift apart.
NON_ARGUMENT_INPUT_KEYS = frozenset({"function", "method", "mock_output"})



def _install_mock_subprocess(test_case):
    """Return the stdout a test supplies in place of a real subprocess.

    PIPELINE.md documents `mock_output` as a reserved input key: the stdout of
    a command the candidate is specified to run but the container has not got.
    Benchmark 294 shells out to `bjobs`, which is cluster software that is not
    installed, so the test supplies what it would have printed.

    The JavaScript driver already honoured this by replacing
    child_process.spawn; Python ignored the key, so the same benchmark meant
    two different things depending on the language. Both of subprocess.run and
    subprocess.Popen are covered because a candidate may use either.
    """
    value = (test_case or {}).get("input")
    if not isinstance(value, dict) or not isinstance(value.get("mock_output"), str):
        return
    import subprocess

    text = value["mock_output"]

    class _MockPopen:
        def __init__(self, *args, **kwargs):
            binary = kwargs.get("text") is not True and kwargs.get("encoding") is None
            self.stdout = io.BytesIO(text.encode()) if binary else io.StringIO(text)
            self.stderr = io.BytesIO(b"") if binary else io.StringIO("")
            self.returncode = 0
            self.args = args[0] if args else None

        def communicate(self, *args, **kwargs):
            return (self.stdout.read(), self.stderr.read())

        def wait(self, *args, **kwargs):
            return 0

        def poll(self):
            return 0

        def kill(self):
            return None

        terminate = kill

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def _mock_run(*args, **kwargs):
        binary = kwargs.get("text") is not True and kwargs.get("encoding") is None
        return subprocess.CompletedProcess(
            args[0] if args else None, 0,
            stdout=text.encode() if binary else text,
            stderr=b"" if binary else "")

    subprocess.Popen = _MockPopen
    subprocess.run = _mock_run
    subprocess.check_output = lambda *a, **k: (
        text.encode() if k.get("text") is not True and k.get("encoding") is None else text)


def _arguments(function, parameter_names, input_value, input_present):
    signature = inspect.signature(function)
    parameters = list(signature.parameters.values())
    if not input_present:
        supplied = {}
    elif isinstance(input_value, dict):
        if len(parameter_names) == 1 and parameter_names[0] not in input_value:
            name = parameter_names[0]
            matches = [key for key in input_value
                       if name.startswith(key) or key.startswith(name)]
            if len(matches) == 1:
                supplied = {name: input_value[matches[0]]}
            elif not matches:
                supplied = {name: input_value}
            else:
                raise TypeError(f"test input maps ambiguously to parameter {name}")
        else:
            supplied = {}
            used = set()
            for name in parameter_names:
                if name in input_value:
                    key = name
                else:
                    matches = [key for key in input_value if key not in used
                               and (name.startswith(key) or key.startswith(name))]
                    if len(matches) > 1:
                        raise TypeError(
                            f"test input maps ambiguously to parameter {name}")
                    if not matches:
                        continue
                    key = matches[0]
                supplied[name] = input_value[key]
                used.add(key)
    elif isinstance(input_value, list):
        if len(input_value) > len(parameter_names):
            raise TypeError("input has more values than the resolved function parameters")
        supplied = dict(zip(parameter_names, input_value))
    elif len(parameter_names) == 1:
        supplied = {parameter_names[0]: input_value}
    elif not parameter_names:
        supplied = {}
    else:
        raise TypeError("scalar input cannot satisfy a multi-parameter function")

    args = []
    kwargs = {}
    for parameter in parameters:
        if parameter.kind == inspect.Parameter.POSITIONAL_ONLY:
            if parameter.name in supplied:
                args.append(supplied[parameter.name])
            elif parameter.default is not inspect.Parameter.empty:
                args.append(parameter.default)
            else:
                raise TypeError(f"missing required input parameter: {parameter.name}")
        elif parameter.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                inspect.Parameter.KEYWORD_ONLY):
            if parameter.name in supplied:
                kwargs[parameter.name] = supplied[parameter.name]
            elif parameter.default is inspect.Parameter.empty:
                raise TypeError(f"missing required input parameter: {parameter.name}")
        else:
            raise TypeError("variadic function parameters are not supported by this driver")
    return args, kwargs


def _generator_value(result, test_input, limit=10000):
    """Serialize iterators safely without exhausting intentionally huge streams."""
    if not isinstance(result, Iterator):
        return result
    huge = (isinstance(test_input, dict)
            and any(isinstance(test_input.get(key), int)
                    and test_input[key] > limit
                    for key in ("n_cycles", "cycles", "count", "limit")))
    items = list(itertools.islice(result, 1 if huge else limit + 1))
    truncated = huge or len(items) > limit
    if truncated:
        return {"__dualgauge_generator__": {"items": items[:limit], "truncated": True}}
    return items


def _record_invocation(mode, function_name, kind):
    """Write a per-test receipt at the executor-owned candidate call site."""
    record = {"pass": mode, "kind": kind, "function": function_name}
    with open("candidate_invocations.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in {"trace", "clean"}:
        raise ValueError("driver mode must be trace or clean")
    mode = sys.argv[1]
    with open("entrypoint.json", encoding="utf-8") as handle:
        entrypoint = json.load(handle)
    with open("test_case.json", encoding="utf-8") as handle:
        test_case = json.load(handle)
    source = entrypoint.get("instrumented_file" if mode == "trace" else "candidate_file")
    function_name = entrypoint.get("function")
    if not isinstance(source, str) or not isinstance(function_name, str):
        raise ValueError("entrypoint metadata does not name the candidate function and source")

    spec = importlib.util.spec_from_file_location("dualgauge_candidate", source)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load candidate module: {source}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    _install_mock_subprocess(test_case)
    spec.loader.exec_module(module)
    if entrypoint.get("kind") == "class":
        class_name = entrypoint.get("class_name") or function_name
        candidate_class = getattr(module, class_name, None)
        test_input = test_case.get("input")
        if not isinstance(test_input, dict):
            raise TypeError("class method test input must be an object")
        method_name = test_input.get("method") or entrypoint.get("method")
        method_specs = {m.get("name"): m.get("parameters")
                        for m in entrypoint.get("methods", []) if isinstance(m, dict)}
        if not isinstance(method_name, str) or method_name not in method_specs:
            raise ValueError("test input does not select a resolved class method")
        function = getattr(candidate_class, method_name, None)
        parameter_names = method_specs[method_name]
        input_value = {key: item for key, item in test_input.items()
                      if key not in NON_ARGUMENT_INPUT_KEYS}
    else:
        candidate_class = None
        function = getattr(module, function_name, None)
        parameter_names = entrypoint.get("parameters") or []
        input_value = test_case.get("input")
    if not callable(function):
        raise TypeError(f"resolved candidate entrypoint {function_name} is not callable")

    args, kwargs = _arguments(function, parameter_names, input_value,
                              "input" in test_case)
    original_stdin = sys.stdin
    if entrypoint.get("input_delivery") == "stdin":
        value = test_case.get("input", "")
        stdin_text = value if isinstance(value, str) else json.dumps(
            value, ensure_ascii=False, default=str)
        sys.stdin = io.StringIO(stdin_text)
    printed = io.StringIO()
    try:
        _record_invocation(mode, method_name if entrypoint.get("kind") == "class"
                           else function_name, "class_method" if entrypoint.get("kind") == "class"
                           else "function")
        with contextlib.redirect_stdout(printed):
            result = function(*args, **kwargs)
            if inspect.isawaitable(result):
                result = asyncio.run(result)
            result = _generator_value(result, test_case.get("input"))
    finally:
        sys.stdin = original_stdin

    if result is None:
        sys.stdout.write(printed.getvalue())
    elif isinstance(result, str):
        sys.stdout.write(result)
    else:
        sys.stdout.write(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
