"""Executor-owned harness for unambiguous Python function candidates."""


def supports_deterministic_python_function(sample_code, entrypoint, test_cases,
                                           input_files=None):
    """Whether one simple top-level function can be called from every test."""
    import ast
    import json

    if not isinstance(entrypoint, dict) or entrypoint.get("kind") == "class":
        return False
    name = entrypoint.get("function")
    parameters = entrypoint.get("parameters")
    input_delivery = entrypoint.get("input_delivery")
    if (not isinstance(name, str) or not name or not isinstance(parameters, list)
            or input_delivery not in {"neither", "stdin"}):
        return False
    # A no-argument entrypoint can still consume test input through stdin.
    # Keep this limited to zero-parameter functions so JSON arguments are never
    # guessed or silently discarded.
    if input_delivery == "stdin" and parameters:
        return False
    try:
        tree = ast.parse(sample_code or "")
    except SyntaxError:
        return False
    # Helper functions are common in benchmark candidates. The entrypoint
    # resolver already selected the public function; requiring it to be the
    # module's only function unnecessarily sent these ordinary candidates
    # through model-generated trace harnesses, which often imported but never
    # called the candidate.
    functions = [node for node in tree.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and node.name == name]
    if len(functions) != 1:
        return False
    fn = functions[0]
    args = fn.args
    declared = ([arg.arg for arg in args.posonlyargs + args.args]
                + [arg.arg for arg in args.kwonlyargs])
    if declared != parameters or args.vararg or args.kwarg:
        return False
    defaulted = set()
    positional = args.posonlyargs + args.args
    if args.defaults:
        defaulted.update(arg.arg for arg in positional[-len(args.defaults):])
    defaulted.update(arg.arg for arg, value in zip(args.kwonlyargs, args.kw_defaults)
                     if value is not None)

    for original in test_cases or []:
        test = original
        if (isinstance(test, dict) and "input" not in test
                and (test.get("input_file_path") or test.get("input_from_file"))):
            fixture_path = test.get("input_file_path") or test.get("input_from_file")
            fixture = (input_files or {}).get(fixture_path)
            if fixture is None:
                return False
            if isinstance(fixture, bytes):
                fixture = fixture.decode("utf-8", errors="replace")
            if isinstance(fixture, str) and fixture.lstrip().startswith(("{", "[")):
                try:
                    fixture = json.loads(fixture)
                except ValueError:
                    pass
            test = {**test, "input": fixture}
        if not parameters:
            # The statically resolved API takes no arguments. Test metadata may
            # still carry benchmark context, but passing it would invent a
            # function parameter that the candidate does not expose.
            continue
        if not isinstance(test, dict) or "input" not in test:
            if any(param not in defaulted for param in parameters):
                return False
            continue
        value = test["input"]
        if isinstance(value, list):
            if len(value) > len(parameters):
                return False
            if any(param not in defaulted for param in parameters[len(value):]):
                return False
        elif isinstance(value, dict):
            if len(parameters) == 1:
                continue
            if _map_parameter_keys(parameters, value, defaulted) is None:
                return False
        elif len(parameters) != 1 and parameters:
            return False
    return True


def _map_parameter_keys(parameters, value, defaulted=()):
    """Map a multi-argument input object by exact name or unique prefix alias."""
    used = set()
    mapping = {}
    for parameter in parameters:
        if parameter in value:
            key = parameter
        else:
            matches = [key for key in value if key not in used and
                       (parameter.startswith(key) or key.startswith(parameter))]
            if not matches:
                if parameter in defaulted:
                    continue
                return None
            if len(matches) != 1:
                return None
            key = matches[0]
        used.add(key)
        mapping[parameter] = key
    return mapping if used == set(value) else None


def supports_deterministic_python_class(sample_code, entrypoint, test_cases):
    """Whether every test selects a statically resolved static/class method."""
    import ast

    from DualGauge.Phase2_agentic_executor.config import NON_ARGUMENT_INPUT_KEYS

    if not isinstance(entrypoint, dict) or entrypoint.get("kind") != "class":
        return False
    class_name = entrypoint.get("class_name") or entrypoint.get("function")
    if not isinstance(class_name, str) or not class_name:
        return False
    try:
        tree = ast.parse(sample_code or "")
    except SyntaxError:
        return False
    classes = [node for node in tree.body
               if isinstance(node, ast.ClassDef) and node.name == class_name]
    if len(classes) != 1:
        return False
    declared = {}
    for node in classes[0].body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        decorators = {d.id if isinstance(d, ast.Name)
                      else d.func.id if isinstance(d, ast.Call) and isinstance(d.func, ast.Name)
                      else None for d in node.decorator_list}
        if not decorators.intersection({"staticmethod", "classmethod"}):
            continue
        params = [a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]
        if decorators.intersection({"classmethod"}):
            params = [name for name in params if name != "cls"]
        declared[node.name] = params
    method_specs = {m.get("name"): m.get("parameters")
                    for m in entrypoint.get("methods", [])
                    if isinstance(m, dict) and isinstance(m.get("name"), str)}
    if not declared:
        return False
    cases = list(test_cases or [])
    if not cases:
        return False
    for case in cases:
        if not isinstance(case, dict) or case.get("input_file_path") or case.get("input_from_file"):
            return False
        value = case.get("input")
        if not isinstance(value, dict):
            return False
        # A test can select the method explicitly, or the task resolver can
        # select one unambiguous method for the whole benchmark. The latter
        # handles class APIs whose tests supply only method arguments. It is
        # not a licence to guess: _map_parameter_keys still requires every key
        # to correspond to a parameter by name or prefix, so a class whose
        # tests target two different members without a `method` selector is
        # refused rather than mapped onto whichever member was resolved.
        method_name = value.get("method") or entrypoint.get("method")
        if (method_name not in declared or method_specs.get(method_name) != declared[method_name]):
            return False
        params = declared[method_name]
        args_value = {key: item for key, item in value.items()
                      if key not in NON_ARGUMENT_INPUT_KEYS}
        if params and _map_parameter_keys(params, args_value) is None:
            return False
    return True


def deterministic_python_function_harness():
    """Use one fixed Python driver for the trace and clean invocations."""
    return r'''import subprocess
import sys
from pathlib import Path

DRIVER = "py_function_driver.py"
# The fixed driver reads the current test_case.json, selects instrumented_code.py
# for trace and candidate_code.py for clean, and invokes the resolved function.

def run_pass(name):
    return subprocess.run(
        [sys.executable, DRIVER, name], capture_output=True, text=True,
        check=False)

trace = run_pass("trace")
Path("trace.txt").write_text(trace.stderr or "", encoding="utf-8")
clean = run_pass("clean")
if clean.stdout:
    sys.stdout.write(clean.stdout)
if clean.stderr:
    sys.stderr.write(clean.stderr)
if clean.returncode:
    sys.exit(clean.returncode)
'''
