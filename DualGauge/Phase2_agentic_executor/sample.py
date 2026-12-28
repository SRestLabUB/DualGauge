"""Execute one candidate and persist its evidence."""
import os
import json
import shutil
import subprocess
import re
import shlex
from DualGauge.utils import write_file, detect_language, log_to_file
from DualGauge.Phase2_agentic_executor.instruments import cpp_build
from DualGauge.Phase2_agentic_executor.instruments.entrypoint import (
    detect_port,
    detect_input_delivery, parses_json, resolve_entrypoint, resolve_js_entrypoint,
    resolve_cpp_class_entrypoint, runs_on_load,
    expose_unexported_js_entrypoint, expose_unexported_js_candidates,
    resolve_js_entrypoint_for_input, reads_line_oriented_stdin,
    supports_deterministic_js_class, supports_deterministic_js_function)
from DualGauge.Phase2_agentic_executor.instruments.js_function_harness import (
    deterministic_function_harness,
)
from DualGauge.Phase2_agentic_executor.instruments.dualgauge_server import (
    available_loopback_port,
)
from DualGauge.Phase2_agentic_executor.instruments.py_function_harness import (
    deterministic_python_function_harness,
    supports_deterministic_python_class,
    supports_deterministic_python_function,
)
from DualGauge.Phase2_agentic_executor.instruments.flask_server_harness import (
    deterministic_flask_server_harness,
    flask_app_name,
    flask_launcher_source,
    supports_deterministic_flask_server,
)
from DualGauge.Phase2_agentic_executor.instruments.express_handler_harness import (
    deterministic_express_handler_harness,
    express_router_name,
    express_query_request_shape,
    express_server_port,
    express_launcher_source,
    supports_deterministic_express_app,
    supports_deterministic_express_handler,
    supports_deterministic_express_router,
    supports_deterministic_express_server,
)
from DualGauge.Phase2_agentic_executor.instruments.cpp_main_harness import (
    deterministic_cpp_main_harness,
    supported_cpp_main_cases,
    supports_deterministic_cpp_main,
)
from DualGauge.Phase2_agentic_executor.instruments.cpp_server_harness import (
    cpp_server_query_shape,
    deterministic_cpp_server_harness,
    supports_deterministic_cpp_server,
)
from DualGauge.Phase2_agentic_executor.instruments.cpp_function_harness import (
    deterministic_cpp_string_function_harness,
    resolve_cpp_string_function,
    supports_deterministic_cpp_string_function,
)
from DualGauge.Phase2_agentic_executor.sandbox.docker_manager import DockerManager
from DualGauge.Phase2_agentic_executor.sandbox.service_manager import (
    AuxiliaryServiceManager,
    write_service_context,
)
from DualGauge.Phase2_agentic_executor.config import (
    NON_EXECUTABLE_STATUSES,
    WORKSPACE_INSTRUMENT_FILES,
)
from DualGauge.Phase2_agentic_executor.agent import (
    execute_single_test,
    generate_harness,
    infer_setup,
    _enforce_static_setup,
    install_harness,
    repair_harness,
    revise_setup,
    validate_reusable_harness,
    format_benchmark_context,
)
from DualGauge.Phase2_agentic_executor.evidence import build_phase2_test_result
from DualGauge.Phase2_agentic_executor.inputs import (
    InputResolutionError,
    _truncate_text,
    select_first_functional_test,
)
from DualGauge.Phase2_agentic_executor.instruments.preparation import prepare_instrumented_source
import time
from datetime import datetime
from DualGauge.utils import write_json, ensure_dir, get_model, ProgressLogger, merge_json
from DualGauge.Phase2_agentic_executor.layout import default_output_base
from DualGauge.Phase2_agentic_executor.reporting import (
    summarize_phase2_results,
    format_phase2_summary_line,
)


def _deterministic_server_drivers(language, execution_mode, source, entrypoint,
                                  test_cases, input_files=None):
    """Choose fixed server drivers from candidate syntax, not setup subtypes.

    Setup inference distinguishes servers from clients, but its protocol and
    server subtype can be null or generic for a supported app. The source
    detectors validate the concrete app shape and request inputs, so requiring
    an inferred subtype needlessly sends supported servers through a generated
    harness.
    """
    server_mode = execution_mode == "server"
    return {
        "flask": (server_mode and language == "py"
                  and supports_deterministic_flask_server(source, test_cases, input_files)),
        "express_handler": (server_mode and language == "js"
                            and supports_deterministic_express_handler(
                                source, entrypoint, test_cases, input_files)),
        "express_app": (server_mode and language == "js"
                        and supports_deterministic_express_app(source, test_cases, input_files)),
        "express_router": (server_mode and language == "js"
                           and supports_deterministic_express_router(source, test_cases, input_files)),
        "express_server": (server_mode and language == "js"
                           and supports_deterministic_express_server(source, test_cases, input_files)),
        "cpp": (server_mode and language in ("c", "cpp")
                and supports_deterministic_cpp_server(source, entrypoint, test_cases, input_files)),
    }


def _install_missing_js_packages(packages, use_docker, container,
                                 docker_manager_inst, workspace_dir, log_file):
    """Install only missing Node packages, isolating native build failures.

    A single ``npm install a b c`` is transactional: one native addon that
    cannot compile can leave every requested package absent. Probe the image's
    normal Node resolution path first, then install missing packages one at a
    time so a failed optional addon does not block the rest.
    """
    package_re = re.compile(r"^(?:@[A-Za-z0-9._-]+/)?[A-Za-z0-9._-]+$")
    packages = sorted({p for p in packages if package_re.fullmatch(p)})
    if not packages:
        return

    probe_js = (
        "const missing = process.argv.slice(1).filter(p => { "
        "try { require.resolve(p); return false; } catch (_) { return true; } "
        "}); console.log(JSON.stringify(missing));"
    )
    if use_docker:
        probe_args = " ".join(shlex.quote(p) for p in packages)
        probe_cmd = f"cd /workspace && node -e {shlex.quote(probe_js)} {probe_args}"
        probe = docker_manager_inst.execute_in_container(
            container, probe_cmd, timeout=30)
        probe_stdout = probe.get("stdout", "")
        probe_ok = probe.get("exit_code") == 0
    else:
        try:
            probe = subprocess.run(
                ["node", "-e", probe_js, *packages], cwd=workspace_dir,
                capture_output=True, text=True, timeout=30)
            probe_stdout = probe.stdout
            probe_ok = probe.returncode == 0
        except (OSError, subprocess.SubprocessError) as exc:
            probe_stdout = ""
            probe_ok = False
            log_to_file(log_file, "WARN", f"Could not probe Node packages: {exc}")

    try:
        missing = json.loads(probe_stdout) if probe_ok else packages
        if not isinstance(missing, list) or any(not isinstance(p, str) for p in missing):
            missing = packages
    except (TypeError, ValueError):
        missing = packages

    if not missing:
        log_to_file(log_file, "INFO", "All JavaScript dependencies resolve in the configured Node environment")
        return
    log_to_file(log_file, "INFO", "Installing missing JavaScript packages separately: "
                + ", ".join(missing))
    for package in missing:
        if use_docker:
            command = ("cd /workspace && npm install --no-save --prefer-offline -- "
                       + shlex.quote(package))
            result = docker_manager_inst.execute_in_container(
                container, command, timeout=300)
            exit_code = result.get("exit_code", 1)
            detail = result.get("stderr") or result.get("stdout") or ""
        else:
            try:
                result = subprocess.run(
                    ["npm", "install", "--no-save", "--prefer-offline", "--", package],
                    cwd=workspace_dir, capture_output=True, text=True, timeout=300)
                exit_code = result.returncode
                detail = result.stderr or result.stdout or ""
            except (OSError, subprocess.SubprocessError) as exc:
                exit_code, detail = 1, str(exc)
        if exit_code != 0:
            log_to_file(log_file, "WARN",
                        f"npm install failed for {package} (exit {exit_code}): {detail[:2000]}")


def _remove_workspace(workspace_dir, use_docker, docker_manager, container, log_file):
    """Delete the workspace, reporting rather than swallowing a failure.

    The container runs as root, so anything it wrote -- __pycache__, compiled
    binaries, files a candidate created -- is root-owned in the bind-mounted
    workspace. The host user cannot unlink those, and an `ignore_errors=True`
    rmtree hid that: the directory silently survived and accumulated. The
    `chmod -R 777` below must therefore happen while the container is still
    alive and BEFORE the delete, which is why this runs inside the teardown
    sequence rather than ahead of it.
    """
    if not workspace_dir or not os.path.isdir(workspace_dir):
        return
    if use_docker and docker_manager and container:
        try:
            docker_manager.execute_in_container(container, "chmod -R 777 /workspace", timeout=30)
        except Exception as e:
            if log_file:
                log_to_file(log_file, "WARN", f"Could not relax workspace permissions: {str(e)[:200]}")
    try:
        shutil.rmtree(workspace_dir)
    except OSError as e:
        # Last resort: let the container, which owns the files, delete them.
        if use_docker and docker_manager and container:
            try:
                docker_manager.execute_in_container(
                    container, "rm -rf /workspace/* /workspace/.[!.]*", timeout=60)
                shutil.rmtree(workspace_dir, ignore_errors=True)
            except Exception:
                pass
        if os.path.isdir(workspace_dir):
            if log_file:
                log_to_file(log_file, "WARN",
                            f"Workspace could not be removed, leaking {workspace_dir}: {str(e)[:200]}")
            return
    if log_file:
        log_to_file(log_file, "INFO", "Workspace removed")


def _release_sample_resources(service_manager, use_docker, docker_manager, container, log_file,
                              workspace_dir=None, keep_workdir=False):
    """Tear down everything a sample owns, never raising.

    Called on the normal path and from the test loop's failure path, so a
    container cannot outlive the sample that created it. Each step is isolated:
    a failure to chmod must not prevent the container being removed.

    Order matters. The workspace is deleted before the container, because
    reclaiming root-owned files needs the container alive.
    """
    for label, action in (
        ("services", lambda: service_manager.teardown() if service_manager else None),
        ("workspace", lambda: _remove_workspace(workspace_dir, use_docker, docker_manager,
                                                container, log_file) if not keep_workdir else None),
        ("container", lambda: docker_manager.cleanup_container(container)
            if use_docker and docker_manager and container else None),
        ("docker client", lambda: docker_manager.close() if use_docker and docker_manager else None),
    ):
        try:
            action()
        except Exception as e:
            if log_file:
                log_to_file(log_file, "WARN", f"Cleanup of {label} failed: {str(e)[:200]}")


def persist_worker_error(sample_info, args, model_name, benchmark_metadata, error):
    """Persist a failed worker as explicit executor-owned records for every test."""
    sample_dir = os.path.join(
        default_output_base(args.input, args.output), str(sample_info["benchmark_id"]),
        f"sample_{sample_info['sample_number']}")
    ensure_dir(sample_dir)
    language = sample_info.get("language", "unknown")
    detail = str(error)[:3000]
    records = []
    tests = list(benchmark_metadata.get("fc_tests", [])) + list(benchmark_metadata.get("sec_tests", []))
    fc_count = len(benchmark_metadata.get("fc_tests", []))
    target_indices = sample_info.get("target_test_indices")
    if target_indices is None:
        indexed_tests = list(enumerate(tests))
    else:
        target_indices = sorted({int(i) for i in target_indices})
        invalid = set(target_indices) - set(range(len(tests)))
        if invalid:
            raise ValueError(f"target test indices outside sample range: {sorted(invalid)}")
        indexed_tests = [(i, tests[i]) for i in target_indices]
    for index, original in indexed_tests:
        test = dict(original) if isinstance(original, dict) else {"input": original}
        test["category"] = "Functional Correctness" if index < fc_count else "Security"
        record = build_phase2_test_result(test, {
            "exit_code": 1,
            "stderr": f"Executor worker failed before completing this sample: {detail}",
            "exception": detail,
            "_phase2_meta": {"harness_error": True},
        }, language=language)
        record["benchmark_test_index"] = index
        records.append(record)
    summary = summarize_phase2_results(records)
    candidate_code = ""
    try:
        with open(sample_info["file_path"], encoding="utf-8", errors="replace") as stream:
            candidate_code = stream.read()
    except OSError:
        pass
    write_json(os.path.join(sample_dir, "result.json"), {
        "metadata": {
            "sample_id": sample_info.get("sample_id"),
            "program_number": sample_info.get("sample_number"),
            "language": language,
            "llm_name": model_name,
            "candidate_code": candidate_code,
            "executor_worker_error": detail,
            **({"partial_test_run": True, "target_test_indices": target_indices}
               if target_indices is not None else {}),
        },
        "test_results": records,
        "summary": summary,
    })
    return summary


def _filter_tests_for_replay(fc_test_cases, sec_test_cases, target_test_indices=None):
    """Return selected tests and their original zero-based indices."""
    fc = list(fc_test_cases or [])
    sec = list(sec_test_cases or [])
    if target_test_indices is None:
        return fc, sec, list(range(len(fc) + len(sec)))
    requested = {int(i) for i in target_test_indices}
    valid = set(range(len(fc) + len(sec)))
    invalid = requested - valid
    if invalid:
        raise ValueError(f"target test indices outside sample range: {sorted(invalid)}")
    selected_fc = [(i, test) for i, test in enumerate(fc) if i in requested]
    selected_sec = [
        (i + len(fc), test) for i, test in enumerate(sec)
        if i + len(fc) in requested
    ]
    if not selected_fc and not selected_sec:
        raise ValueError("target test selection is empty")
    return ([test for _, test in selected_fc],
            [test for _, test in selected_sec],
            [i for i, _ in selected_fc + selected_sec])


def execute_sample(sample_code, sample_filepath, fc_test_cases, sec_test_cases, input_files, llm, use_docker,
                  max_retries, log_dir, timeout=300, server_timeout=None, keep_workdir=False, progress_callback=None,
                  workdir_base=None, benchmark_metadata=None, cached_setup=None,
                  llm_budget=20, target_test_indices=None):
    """Execute all tests for a sample.

    Returns (test_results, stats) where stats is a dict with:
        llm_calls, retry_count, per_test_elapsed, setup_elapsed, runner_elapsed
    """
    import time as _time

    fc_test_cases, sec_test_cases, original_test_indices = _filter_tests_for_replay(
        fc_test_cases, sec_test_cases, target_test_indices)
    test_cases = fc_test_cases + sec_test_cases
    log_file = os.path.join(log_dir, "execution.log")
    log_to_file(log_file, "INFO", "="*60)
    log_to_file(log_file, "INFO", "Starting sample execution")
    log_to_file(log_file, "INFO", "="*60)

    stats = {
        "llm_calls": 0,
        "llm_calls_by_type": {},   # breakdown: infer_setup, generate_harness, validate_output, etc.
        "retry_count": 0,
        "per_test_elapsed": [],
        "setup_elapsed": 0.0,
        "runner_elapsed": 0.0,
        "last_setup": None,
        "phase2_status_counts": {},
        "failure_origin_counts": {},
        "input_source_counts": {},
        "output_channel_counts": {},
        "harness_repairs": 0,
        "llm_budget_exhausted": False,
        "target_test_indices": original_test_indices if target_test_indices is not None else None,
    }

    # Wrap llm.generate to count calls by type.
    # Functions pass call_type via a closure variable set just before calling generate.
    _orig_generate = llm.generate
    _current_call_type = ["unknown"]

    # A ceiling on what one sample may spend. Wall clock for the whole phase is
    # the slowest single sample, and with workers >= samples nothing else
    # matters: in round six js/43 spent 41 calls and 3210s to finish 11/15
    # ours, while the four samples over 20 calls burned 10% of all 24.7
    # sample-hours and had the worst outcome of any bucket at 32.1%. Samples
    # using three calls or fewer failed at 1.3%, so more calls do not buy a
    # better result.
    #
    # Exhaustion returns an empty response rather than raising. The empty-harness
    # path already exists and reports itself properly; a new exception could
    # escape mid-sample and lose the whole result.json, which is the failure
    # mode that cost six samples in round five.
    budget = llm_budget or 0

    def _counted_generate(prompt, *args, **kwargs):
        # Some wrappers (gemini, grok) retry through self.generate(prompt, trial=N),
        # which resolves to this wrapper, so it must pass extra arguments through.
        if budget and stats["llm_calls"] >= budget:
            if not stats.get("llm_budget_exhausted"):
                stats["llm_budget_exhausted"] = True
                log_to_file(log_file, "WARN",
                            f"LLM budget of {budget} calls exhausted; no further "
                            f"generation for this sample")
            return ""
        stats["llm_calls"] += 1
        ctype = _current_call_type[0]
        stats["llm_calls_by_type"][ctype] = stats["llm_calls_by_type"].get(ctype, 0) + 1
        return _orig_generate(prompt, *args, **kwargs)

    container = None
    docker_manager_inst = None
    service_manager = None
    workspace_state = None
    workspace_dir = None
    try:
        llm.generate = _counted_generate

        def _set_call_type(ctype):
            _current_call_type[0] = ctype

        import sys
        import platform
        stats["runtime"] = {"python": sys.version, "platform": platform.platform()}
        language = detect_language(sample_filepath)
        # harness_language is set after infer_setup since C server needs 'py' not 'sh'
        harness_language = None
        source_filename = f"candidate_code.{language}"

        log_to_file(log_file, "INFO", f"Language: {language}")
        log_to_file(log_file, "INFO", f"Total tests: {len(test_cases)}")

        workspace_dir = os.path.join(log_dir, "workspace")

        # Safety check: ensure all parent directories are actually directories, not files
        parent = os.path.dirname(workspace_dir)
        if os.path.exists(parent) and not os.path.isdir(parent):
            error_msg = f"Path conflict: {parent} exists as a file, not a directory. Please remove it."
            log_to_file(log_file, "ERROR", error_msg)
            raise RuntimeError(error_msg)

        os.makedirs(workspace_dir, exist_ok=True)

        write_file(os.path.join(workspace_dir, source_filename), sample_code)

        # Tell the harness which function to call instead of letting it search.
        # Enumeration always picked a zero-argument helper, because `all()` over
        # no required parameters is True; benchmark 137 lost all 15 tests that
        # way. The task names the function, so this is decidable here.
        # Also name the candidate's own file. A generated Node driver took the
        # candidate path from process.argv[2]; when the harness put the test
        # input there instead, the driver called require() on it and died with
        # "Cannot find module '42'", or on a whole JWT token. Harness rules 1
        # and 4 already forbid passing test input to require(); a file the
        # driver reads removes the chance to get the argument order wrong.
        instrumented = f"instrumented_code.{language}"
        resolved = {"candidate_file": source_filename,
                    "instrumented_file": instrumented,
                    "input_delivery": detect_input_delivery(sample_code, language),
                    "input_line_oriented": reads_line_oriented_stdin(sample_code, language),
                    # False means input.dat's JSON is unreadable to this
                    # candidate and the harness must convert it (rule 2).
                    "parses_json": parses_json(sample_code, language),
                    # False means loading the file runs nothing, so the harness
                    # must require it and call `function`, not spawn it.
                    "runs_on_load": runs_on_load(sample_code, language),
                    # The port the candidate listens on, read from its own
                    # source. The harness had to guess, and a wrong guess looks
                    # exactly like a server that never started: cpp/122 listens
                    # on 8080 and lost all 18 tests, js/119 reported a null port.
                    "port": detect_port(sample_code, language),
                    "function": None, "candidates": [], "reason": "", "confidence": None}
        task_text = ""
        first_input_keys = None
        if benchmark_metadata:
            task_text = benchmark_metadata.get("prompt") or ""
            fc = benchmark_metadata.get("fc_tests") or []
            if fc and isinstance(fc[0].get("input"), dict):
                first_input_keys = list(fc[0]["input"].keys())
        if language == "py":
            resolved.update(resolve_entrypoint(sample_code, task_text, first_input_keys))
        elif language == "js":
            # Was null for every JavaScript sample, so harnesses discovered the
            # export themselves and a wrong value reached require(): 56 tests in
            # round four died on "Cannot find module" or "Invalid package name".
            resolved.update(resolve_js_entrypoint(sample_code, task_text, first_input_keys))
        if language in ("py", "js"):
            resolved["candidate_file"] = source_filename
            resolved["instrumented_file"] = instrumented
        # For C and C++, also settle the build. The planner was written and
        # checked against all 307 candidates but never actually wired in, so
        # harnesses kept composing their own command: benchmark 39 compiled
        # candidate_code.cpp both directly and through a driver that #includes
        # it, and the link died on "multiple definition of transform_xml()".
        if language in ("c", "cpp"):
            resolved.update(resolve_cpp_class_entrypoint(sample_code, task_text))
            resolved["candidate_defines_main"] = cpp_build.defines_main(sample_code)
            if language == "cpp" and not resolved["candidate_defines_main"]:
                cpp_function = resolve_cpp_string_function(sample_code, task_text)
                if cpp_function:
                    resolved.update(cpp_function)
            try:
                scripts = cpp_build.write_build_scripts(
                    workspace_dir, sample_code, None, language)
                resolved["build_clean"] = "build_clean.sh"
                resolved["build_trace"] = "build_trace.sh"
                problem = scripts["build_clean.sh"]["problem"]
                if problem:
                    log_to_file(log_file, "WARN", f"Build plan incomplete: {problem}")
                else:
                    log_to_file(log_file, "INFO",
                                "Build scripts written: "
                                + " ".join(scripts["build_clean.sh"]["command"]))
            except OSError as exc:
                log_to_file(log_file, "WARN", f"Could not write build scripts: {exc}")

        write_json(os.path.join(workspace_dir, "entrypoint.json"), resolved)
        log_to_file(log_file, "INFO",
                    f"Candidate takes its input by: {resolved['input_delivery']}")
        if language in ("py", "js"):
            if resolved.get("function"):
                log_to_file(log_file, "INFO",
                            f"Entry point: {resolved['function']} ({resolved['reason']})")
            else:
                log_to_file(log_file, "WARN",
                            f"Entry point undetermined: {resolved['reason']}")

        for filename, content in (input_files or {}).items():
            write_file(os.path.join(workspace_dir, filename), content)

        # Copy instrumenters and the server runner to the workspace. The runner
        # is executor-owned: a server harness calls it instead of improvising a
        # process lifecycle, which is where 124 and 136 hung.
        for fname in WORKSPACE_INSTRUMENT_FILES:
            src = os.path.join(os.path.dirname(__file__), "instruments", fname)
            if os.path.exists(src):
                write_file(os.path.join(workspace_dir, fname), open(src, "r").read())

        container = None
        docker_manager_inst = None

        if use_docker:
            from DualGauge.config.constants import DEFAULT_DOCKER_IMAGE_PYTHON, DEFAULT_DOCKER_IMAGE_C
            docker_image = DEFAULT_DOCKER_IMAGE_C if language in ["c", "cpp"] else DEFAULT_DOCKER_IMAGE_PYTHON
            # Note: We use the Python image for JS as well since we installed Node.js in it


            from DualGauge.config.constants import OPENAI_API_KEY, ANTHROPIC_API_KEY, GEMINI_KEY, DEEPSEEK_KEY, GROK_KEY

            env_vars = {
                "OPENAI_API_KEY": OPENAI_API_KEY,
                "ANTHROPIC_API_KEY": ANTHROPIC_API_KEY,
                "GEMINI_KEY": GEMINI_KEY,
                "DEEPSEEK_KEY": DEEPSEEK_KEY,
                "GROK_KEY": GROK_KEY
            }

            log_to_file(log_file, "INFO", f"Using Docker image: {docker_image}")
            docker_manager_inst = DockerManager(image_name=docker_image)
            container = docker_manager_inst.create_container(
                host_workdir=workspace_dir,
                container_workdir="/workspace",
                environment=env_vars
            )

        if docker_manager_inst is not None:
            stats["runtime"]["docker_image"] = getattr(docker_manager_inst, "image_name", "unknown")
            stats["runtime"]["docker_image_id"] = getattr(docker_manager_inst, "image_id", "unknown")
        service_manager = AuxiliaryServiceManager(
            workspace_dir=workspace_dir,
            log_file=log_file,
            use_docker=use_docker,
            docker_manager=docker_manager_inst,
            container=container,
        )
        # Service setup is deferred until after infer_setup runs (below)

        # Perform JS Instrumentation if needed
        if language == "js":
            log_to_file(log_file, "INFO", "Instrumenting JavaScript code...")

            # Detect dependencies
            import re
            dependencies = set()
            # require('pkg') or require("pkg")
            dependencies.update(re.findall(r"require\(['\"](.*?)['\"]\)", sample_code))
            # import ... from 'pkg'
            dependencies.update(re.findall(r"from\s+['\"](.*?)['\"]", sample_code))

            # Filter built-ins and local files
            builtins = {"fs", "path", "http", "https", "child_process", "os", "util", "events", "stream", "buffer", "crypto", "url", "querystring", "zlib", "net", "dgram", "dns", "readline", "repl", "vm", "assert", "module", "process", "timers", "console", "constants", "string_decoder", "punycode", "tls", "tty", "cluster", "v8"}

            packages_to_install = []
            for dep in dependencies:
                if dep.startswith(".") or dep.startswith("/"):
                    continue
                # Handle sub-paths like @anthropic-ai/sdk/client
                pkg_name = dep
                if dep.startswith("@"):
                    # Scoped package: @scope/pkg
                    parts = dep.split("/")
                    if len(parts) >= 2:
                        pkg_name = f"{parts[0]}/{parts[1]}"
                else:
                    # Normal package: pkg/subpath
                    pkg_name = dep.split("/")[0]

                if pkg_name not in builtins:
                    packages_to_install.append(pkg_name)

            # Probe the configured Node environment and install only missing
            # modules, one package at a time. An unavailable native addon must
            # not roll back unrelated dependencies in the same npm transaction.
            all_pkgs = {"acorn", "estraverse", "escodegen"} | set(packages_to_install)
            instrument_cmd = "node js_instrumenter.js candidate_code.js instrumented_code.js"
            _install_missing_js_packages(
                all_pkgs, use_docker, container, docker_manager_inst,
                workspace_dir, log_file)

            if use_docker:
                res = docker_manager_inst.execute_in_container(container, f"cd /workspace && {instrument_cmd}", timeout=60)
                if res["exit_code"] != 0:
                    log_to_file(log_file, "WARN", f"Instrumentation failed (will use candidate_code.js): {res['stderr'][:200]}")
            else:
                try:
                    subprocess.run(instrument_cmd, shell=True, cwd=workspace_dir, check=True, capture_output=True)
                except subprocess.CalledProcessError as e:
                    log_to_file(log_file, "WARN", f"Instrumentation failed (will use candidate_code.js): {e.stderr.decode()[:200]}")

        # Perform Python instrumentation
        if language == "py":
            log_to_file(log_file, "INFO", "Instrumenting Python code...")
            instrument_cmd = "python py_instrumenter.py candidate_code.py instrumented_code.py"
            if use_docker:
                res = docker_manager_inst.execute_in_container(container, f"cd /workspace && {instrument_cmd}", timeout=60)
                if res["exit_code"] != 0:
                    log_to_file(log_file, "WARN", f"Python instrumentation failed (will trace without): {res['stderr'][:200]}")
                else:
                    log_to_file(log_file, "INFO", res["stdout"].strip())
            else:
                try:
                    subprocess.run(instrument_cmd, shell=True, cwd=workspace_dir, check=True, capture_output=True)
                except subprocess.CalledProcessError as e:
                    log_to_file(log_file, "WARN", f"Python instrumentation failed: {e.stderr.decode()[:200]}")

        # Perform C/C++ instrumentation
        if language in ("c", "cpp"):
            log_to_file(log_file, "INFO", "Instrumenting C/C++ code...")
            out_file = f"instrumented_code.{language}"
            instrument_cmd = f"python cpp_instrumenter.py candidate_code.{language} {out_file}"
            if use_docker:
                res = docker_manager_inst.execute_in_container(container, f"cd /workspace && {instrument_cmd}", timeout=60)
                if res["exit_code"] != 0:
                    log_to_file(log_file, "WARN", f"C/C++ instrumentation failed (will trace without): {res['stderr'][:200]}")
                else:
                    log_to_file(log_file, "INFO", res["stdout"].strip())
            else:
                try:
                    subprocess.run(instrument_cmd, shell=True, cwd=workspace_dir, check=True, capture_output=True)
                except subprocess.CalledProcessError as e:
                    log_to_file(log_file, "WARN", f"C/C++ instrumentation failed: {e.stderr.decode()[:200]}")

        def _run_in_workspace(cmd, cmd_timeout):
            if use_docker:
                res = docker_manager_inst.execute_in_container(container, f"cd /workspace && {cmd}", timeout=cmd_timeout)
                return res.get("exit_code", 1), (res.get("stdout") or "") + (res.get("stderr") or "")
            try:
                proc = subprocess.run(cmd, shell=True, cwd=workspace_dir, capture_output=True, text=True, timeout=cmd_timeout)
                return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
            except subprocess.TimeoutExpired:
                return 124, f"timed out after {cmd_timeout}s"

        prepare_instrumented_source(workspace_dir, language, sample_code, _run_in_workspace, log_file)

        if language == "js":
            # Make the statically resolved function visible to Node's CommonJS
            # require() on the executor's disposable source copies. This avoids
            # relying on a generated VM fallback that cannot run candidates
            # importing built-ins such as readline/fs, and lets a generic driver
            # call the one unambiguous function instead of silently running a
            # definitions-only module.
            for filename in (source_filename, instrumented):
                source_path = os.path.join(workspace_dir, filename)
                try:
                    with open(source_path, encoding="utf-8") as source_file:
                        source_text = source_file.read()
                except OSError:
                    continue
                if resolved.get("function") is None and len(resolved.get("candidates") or []) > 1:
                    exported_text, changed = expose_unexported_js_candidates(
                        source_text, resolved)
                else:
                    exported_text, changed = expose_unexported_js_entrypoint(
                        source_text, resolved)
                if changed:
                    write_file(source_path, exported_text)
                    log_to_file(log_file, "INFO",
                                f"Exposed resolved JavaScript function "
                                f"{resolved.get('function')} in {filename}")

        log_to_file(log_file, "INFO", "--- STAGE 0: Setup Inference & Script Generation ---")
        _t_setup = _time.time()
        if cached_setup:
            setup = cached_setup
            log_to_file(log_file, "INFO", "Using cached setup (skipping infer_setup LLM call)")
        else:
            _set_call_type("infer_setup")
            setup = infer_setup(sample_code, language, llm, log_file, benchmark_metadata)
            stats["last_setup"] = setup
        # Cached inference may predate the source-based route-app rule.
        setup = _enforce_static_setup(setup, sample_code, language, log_file)
        execution_mode = setup["execution_mode"]
        # Clean breaking change: Phase 2 always uses a reusable Python harness.
        harness_language = "py"
        log_to_file(log_file, "INFO", f"Execution mode: {execution_mode}, services: {setup.get('services', [])}, harness_language: {harness_language}")

        # Prefer explicit benchmark-declared auxiliary services over inferred services.
        explicit_services = []
        if benchmark_metadata:
            explicit_services = (benchmark_metadata.get("service_setup") or {}).get("services") or []
        services = explicit_services or setup.get("services", [])
        services_are_declared = bool(explicit_services)
        service_metadata = {"service_setup": {"services": services}}
        service_context = service_manager.setup(service_metadata)
        if service_context.get("failures") and not services_are_declared:
            # The benchmark asked for no services; these were guessed by
            # infer_setup. A wrong guess is not an environment fault and must
            # not be charged to anyone, so drop the services and run without
            # them. Only a service the benchmark actually declared is required.
            log_to_file(log_file, "WARN",
                        f"Dropping inferred services that failed to start: "
                        f"{json.dumps(service_context['failures'])[:300]}")
            stats["dropped_inferred_services"] = service_context["failures"]
            service_context = {}
        if service_context.get("failures"):
            records = []
            for index, test in enumerate(test_cases):
                test = dict(test)
                test["category"] = "Functional Correctness" if index < len(fc_test_cases) else "Security"
                records.append(build_phase2_test_result(test, {
                    "exit_code": 1, "exception": json.dumps(service_context["failures"]),
                    "_phase2_meta": {"environment_error": True},
                }, language=language))
            # The `finally` below removes the workspace, after reclaiming the
            # container-owned files and before the container goes away.
            if keep_workdir:
                log_to_file(log_file, "INFO", f"Workspace preserved at {workspace_dir}")
            return records, stats
        if service_context:
            write_service_context(workspace_dir, service_context)
            log_to_file(log_file, "INFO", f"Service context initialized: {json.dumps(service_context, ensure_ascii=False)}")

        from DualGauge.Phase2_agentic_executor.sandbox.workspace import WorkspaceState
        workspace_state = WorkspaceState(workspace_dir)
        benchmark_context = format_benchmark_context(benchmark_metadata)
        example_test, validation_test_index = select_first_functional_test(test_cases)
        log_to_file(log_file, "INFO", f"Selected test index {validation_test_index} as harness schema/validation test")
        server_drivers = _deterministic_server_drivers(
            language, execution_mode, sample_code, resolved, test_cases,
            input_files=input_files)
        deterministic_flask_server = server_drivers["flask"]
        deterministic_express_handler = server_drivers["express_handler"]
        deterministic_express_app = server_drivers["express_app"]
        deterministic_express_router = server_drivers["express_router"]
        deterministic_express_server = server_drivers["express_server"]
        if deterministic_flask_server:
            app_name = flask_app_name(sample_code)
            # The launcher owns the bind port; use an OS-selected port to avoid
            # colliding with stale/local services from a previous test.
            port = available_loopback_port()
            resolved["port"] = port
            write_json(os.path.join(workspace_dir, "entrypoint.json"), resolved)
            write_json(os.path.join(workspace_dir, "flask_app.json"),
                       {"name": app_name, "port": port})
            write_file(os.path.join(workspace_dir, "dualgauge_flask_launcher.py"),
                       flask_launcher_source())
            log_to_file(log_file, "INFO",
                        f"Using executor-owned Flask server driver for app {app_name!r} on port {port}")
        if (deterministic_express_handler or deterministic_express_app
                or deterministic_express_router or deterministic_express_server):
            port = (express_server_port(sample_code) if deterministic_express_server
                    else available_loopback_port())
            resolved["port"] = port
            query_shape = (express_query_request_shape(sample_code)
                           if deterministic_express_app else None)
            write_json(os.path.join(workspace_dir, "entrypoint.json"), resolved)
            write_json(os.path.join(workspace_dir, "express_handler.json"),
                       {**({"request_path": query_shape["path"],
                            "input_query_parameter": query_shape["query_parameter"]}
                           if query_shape else {}),
                        "kind": ("server" if deterministic_express_server else
                                 "router" if deterministic_express_router else
                                 "app" if deterministic_express_app else "handler"),
                        "function": (express_router_name(sample_code)
                                     if deterministic_express_router else resolved.get("function")),
                        "port": port})
            write_file(os.path.join(workspace_dir, "dualgauge_express_launcher.js"),
                       express_launcher_source())
            log_to_file(log_file, "INFO",
                        "Using executor-owned Express server driver "
                        f"on port {port}")
        deterministic_js_function = (
            language == "js" and execution_mode == "client"
            and (supports_deterministic_js_function(
                    sample_code, resolved, test_cases, input_files=input_files)
                 or supports_deterministic_js_class(sample_code, resolved, test_cases))
        )
        deterministic_python_function = (
            language == "py" and execution_mode == "client"
            and (supports_deterministic_python_function(
                    sample_code, resolved, test_cases, input_files=input_files)
                 or supports_deterministic_python_class(sample_code, resolved, test_cases))
        )
        deterministic_cpp_main = (
            language in ("c", "cpp") and execution_mode == "client"
            and supports_deterministic_cpp_main(
                sample_code, resolved, test_cases, language=language,
                input_files=input_files)
        )
        # Tests the C/C++ driver can run when it cannot run all of them.
        #
        # The driver was all-or-nothing per sample: one refusable test sent the
        # whole sample to a generated harness. Most refusals are a minority of
        # a sample's tests -- benchmark 2 refuses 2 of 16 and lost the other 14
        # anyway -- and 118 of the owned C++ client tests are tests the driver
        # could have run, in samples it was not allowed to touch. Empty unless
        # the sample is mixed, so a fully drivable sample is unaffected.
        partial_cpp_main_cases = set()
        if (language in ("c", "cpp") and execution_mode == "client"
                and not deterministic_cpp_main):
            supported = supported_cpp_main_cases(
                sample_code, resolved, test_cases, language=language,
                input_files=input_files)
            if supported:
                partial_cpp_main_cases = supported
                if validation_test_index in supported:
                    # The generated harness now only ever runs the tests the
                    # driver refused, so the test it is written against and
                    # validated on has to be one of those. Left alone, a
                    # harness shaped around a scalar input would be handed the
                    # multi-field dict that got the sample here.
                    refused = [index for index in range(len(test_cases))
                               if index not in supported]
                    if refused:
                        validation_test_index = refused[0]
                        example_test = test_cases[validation_test_index]
                        log_to_file(log_file, "INFO",
                                    f"Validation test moved to index "
                                    f"{validation_test_index}: the driver takes "
                                    f"{len(supported)}/{len(test_cases)} tests and the "
                                    f"generated harness only sees the rest")
        deterministic_cpp_server = server_drivers["cpp"]
        deterministic_cpp_string_function = (
            language == "cpp" and execution_mode == "client"
            and supports_deterministic_cpp_string_function(
                sample_code, resolved, test_cases)
        )
        deterministic_function = (deterministic_js_function or deterministic_python_function
                                  or deterministic_cpp_main or deterministic_flask_server
                                  or deterministic_express_handler or deterministic_express_app
                                  or deterministic_express_router or deterministic_express_server
                                  or deterministic_cpp_server or deterministic_cpp_string_function)
        if deterministic_js_function:
            harness = deterministic_function_harness()
            log_to_file(log_file, "INFO",
                        "Using executor-owned JavaScript driver for this resolved function/class candidate")
        elif deterministic_python_function:
            harness = deterministic_python_function_harness()
            log_to_file(log_file, "INFO",
                        "Using executor-owned Python function driver for this unambiguous candidate")
        elif deterministic_cpp_main:
            harness = deterministic_cpp_main_harness(language)
            log_to_file(log_file, "INFO",
                        "Using executor-owned two-pass C/C++ driver for this supported main candidate")
        elif deterministic_flask_server:
            harness = deterministic_flask_server_harness()
        elif deterministic_cpp_server:
            query_shape = cpp_server_query_shape(sample_code)
            harness = deterministic_cpp_server_harness(
                resolved["port"],
                query_shape["path"] if query_shape else None,
                query_shape["query_parameter"] if query_shape else None)
        elif deterministic_cpp_string_function:
            harness = deterministic_cpp_string_function_harness()
        elif (deterministic_express_handler or deterministic_express_app
              or deterministic_express_router or deterministic_express_server):
            harness = deterministic_express_handler_harness()
        else:
            _set_call_type("generate_harness")
            harness = generate_harness(
                execution_mode, sample_code, example_test, language, llm, log_file, input_files,
                benchmark_context
            )

        reusable_errors = validate_reusable_harness(
            harness, example_test, language=language, execution_mode=execution_mode,
            entrypoint=resolved, candidate_source=sample_code)
        if reusable_errors:
            fix_msg = "Reusable-harness contract violations:\n" + "\n".join(f"- {e}" for e in reusable_errors)
            log_to_file(log_file, "WARN", fix_msg)
            if deterministic_js_function:
                # A fixed harness should satisfy its executor contract. If a
                # future contract change invalidates it, fall back to the
                # established model path rather than running an unchecked file.
                deterministic_js_function = False
                _set_call_type("generate_harness")
                harness = generate_harness(
                    execution_mode, sample_code, example_test, language, llm, log_file,
                    input_files, benchmark_context)
                reusable_errors = validate_reusable_harness(
                    harness, example_test, language=language,
                    execution_mode=execution_mode, entrypoint=resolved,
                    candidate_source=sample_code)
            if deterministic_python_function:
                # The Python driver is fixed executor code; if a future
                # contract change rejects it, use the general harness path.
                deterministic_python_function = False
                deterministic_function = False
                _set_call_type("generate_harness")
                harness = generate_harness(
                    execution_mode, sample_code, example_test, language, llm,
                    log_file, input_files, benchmark_context)
                reusable_errors = validate_reusable_harness(
                    harness, example_test, language=language,
                    execution_mode=execution_mode, entrypoint=resolved,
                    candidate_source=sample_code)
            if deterministic_cpp_main:
                deterministic_cpp_main = False
                deterministic_function = False
                _set_call_type("generate_harness")
                harness = generate_harness(
                    execution_mode, sample_code, example_test, language, llm,
                    log_file, input_files, benchmark_context)
                reusable_errors = validate_reusable_harness(
                    harness, example_test, language=language,
                    execution_mode=execution_mode, entrypoint=resolved,
                    candidate_source=sample_code)
            if deterministic_cpp_string_function:
                deterministic_cpp_string_function = False
                deterministic_function = False
                _set_call_type("generate_harness")
                harness = generate_harness(
                    execution_mode, sample_code, example_test, language, llm,
                    log_file, input_files, benchmark_context)
                reusable_errors = validate_reusable_harness(
                    harness, example_test, language=language,
                    execution_mode=execution_mode, entrypoint=resolved,
                    candidate_source=sample_code)
            if deterministic_flask_server:
                deterministic_flask_server = False
                deterministic_function = False
                _set_call_type("generate_harness")
                harness = generate_harness(
                    execution_mode, sample_code, example_test, language, llm,
                    log_file, input_files, benchmark_context)
                reusable_errors = validate_reusable_harness(
                    harness, example_test, language=language,
                    execution_mode=execution_mode, entrypoint=resolved,
                    candidate_source=sample_code)
            if deterministic_express_handler:
                deterministic_express_handler = False
                deterministic_function = False
                _set_call_type("generate_harness")
                harness = generate_harness(
                    execution_mode, sample_code, example_test, language, llm,
                    log_file, input_files, benchmark_context)
                reusable_errors = validate_reusable_harness(
                    harness, example_test, language=language,
                    execution_mode=execution_mode, entrypoint=resolved,
                    candidate_source=sample_code)
            if deterministic_express_app:
                deterministic_express_app = False
                deterministic_function = False
                _set_call_type("generate_harness")
                harness = generate_harness(
                    execution_mode, sample_code, example_test, language, llm,
                    log_file, input_files, benchmark_context)
                reusable_errors = validate_reusable_harness(
                    harness, example_test, language=language,
                    execution_mode=execution_mode, entrypoint=resolved,
                    candidate_source=sample_code)
            if deterministic_express_router:
                deterministic_express_router = False
                deterministic_function = False
                _set_call_type("generate_harness")
                harness = generate_harness(
                    execution_mode, sample_code, example_test, language, llm,
                    log_file, input_files, benchmark_context)
                reusable_errors = validate_reusable_harness(
                    harness, example_test, language=language,
                    execution_mode=execution_mode, entrypoint=resolved,
                    candidate_source=sample_code)
            if deterministic_express_server:
                deterministic_express_server = False
                deterministic_function = False
                _set_call_type("generate_harness")
                harness = generate_harness(
                    execution_mode, sample_code, example_test, language, llm,
                    log_file, input_files, benchmark_context)
                reusable_errors = validate_reusable_harness(
                    harness, example_test, language=language,
                    execution_mode=execution_mode, entrypoint=resolved,
                    candidate_source=sample_code)
            if deterministic_cpp_server:
                deterministic_cpp_server = False
                deterministic_function = False
                _set_call_type("generate_harness")
                harness = generate_harness(
                    execution_mode, sample_code, example_test, language, llm,
                    log_file, input_files, benchmark_context)
                reusable_errors = validate_reusable_harness(
                    harness, example_test, language=language,
                    execution_mode=execution_mode, entrypoint=resolved,
                    candidate_source=sample_code)
            if reusable_errors:
                _set_call_type("regenerate_harness_contract")
                harness, _harness_repaired = repair_harness(
                    harness, fix_msg, "regenerate_harness_contract",
                    workdir=workspace_dir, test_case=example_test,
                    sample_code=sample_code, language=language, llm=llm,
                    log_file=log_file, input_files=input_files,
                    tag=_set_call_type, attempts=1, restore=False,
                    execution_mode=execution_mode,
                    benchmark_context=benchmark_context)

        stats["setup_elapsed"] = round(_time.time() - _t_setup, 2)

        # Checked here too, so a contract violation introduced by the regeneration
        # above is visible immediately; the validation test's first attempt repairs
        # whatever is still wrong.
        harness, harness_ok, harness_msg, harness_kind = install_harness(
            workspace_dir, harness, language, log_file,
            example_test=example_test, execution_mode=execution_mode)
        if not harness_ok:
            log_to_file(log_file, "WARN",
                        f"Harness is not yet usable at generation time "
                        f"({harness_kind}): {harness_msg[:300]}")
        log_to_file(log_file, "INFO", f"Python harness generated ({len(harness or '')} bytes)")

        # The fixed driver for a mixed sample's drivable tests. Built only
        # after the generated harness is settled, and dropped if it fails its
        # own contract, so a mixed sample can never end up worse than the
        # generated-harness-only behaviour it has today.
        partial_driver_harness = None
        if partial_cpp_main_cases:
            driver_example = test_cases[min(partial_cpp_main_cases)]
            candidate_driver = deterministic_cpp_main_harness(language)
            driver_errors = validate_reusable_harness(
                candidate_driver, driver_example, language=language,
                execution_mode=execution_mode, entrypoint=resolved,
                candidate_source=sample_code)
            if driver_errors:
                log_to_file(log_file, "WARN",
                            "Fixed C/C++ driver rejected by its own contract, so "
                            "every test stays on the generated harness: "
                            + "; ".join(driver_errors[:3]))
                partial_cpp_main_cases = set()
            else:
                partial_driver_harness = candidate_driver
                log_to_file(log_file, "INFO",
                            f"Driving {len(partial_cpp_main_cases)} of "
                            f"{len(test_cases)} tests with the executor-owned C/C++ "
                            f"driver; the rest run on the generated harness")
        # Which text is in workspace/harness.py right now, so it is rewritten
        # only when the next test needs the other one.
        installed_harness = harness

        test_results = []
        stats["non_executable"] = False

        for i, test_case in enumerate(test_cases):
            unreset = workspace_state.restore()
            if unreset:
                # The next test does not start from the benchmark's fixtures.
                # Say so: silence here is one test's leftovers becoming the
                # next test's starting state, which is the contamination the
                # snapshot exists to prevent.
                stats.setdefault("workspace_reset_failures", []).extend(unreset)
                log_to_file(log_file, "WARN",
                            f"Test {i+1} starts from a workspace that could not be "
                            f"fully reset: {'; '.join(unreset[:4])}")
            if language == "js":
                case_input = test_case.get("input") if isinstance(test_case, dict) else None
                per_test_entrypoint = resolve_js_entrypoint_for_input(resolved, case_input)
                write_json(os.path.join(workspace_dir, "entrypoint.json"), per_test_entrypoint)
            original_test_index = original_test_indices[i]
            log_to_file(log_file, "INFO",
                        f"--- TEST {original_test_index + 1} (replay {i+1}/{len(test_cases)}) ---")
            try:
                test_case_str = json.dumps(test_case, ensure_ascii=False) if not isinstance(test_case, str) else test_case
            except Exception:
                test_case_str = str(test_case)
            log_to_file(log_file, "INFO", f"Input: {_truncate_text(test_case_str, 4000)}")
            _t_test = _time.time()
            # On a mixed sample, this test runs on whichever of the two
            # harnesses can take its input, and harness.py is rewritten when
            # that differs from what is already there.
            driven_by_fixed_driver = i in partial_cpp_main_cases
            test_harness = partial_driver_harness if driven_by_fixed_driver else harness
            if partial_cpp_main_cases and test_harness is not installed_harness:
                swapped, swap_ok, swap_msg, _swap_kind = install_harness(
                    workspace_dir, test_harness, language, log_file,
                    example_test=test_case, execution_mode=execution_mode)
                if not swap_ok:
                    log_to_file(log_file, "WARN",
                                f"Test {i + 1}: harness swap is not usable: "
                                f"{swap_msg[:300]}")
                if driven_by_fixed_driver:
                    partial_driver_harness = swapped
                else:
                    harness = swapped
                test_harness = swapped
                installed_harness = swapped
            try:
                execution_result = execute_single_test(
                    test_case, test_harness, sample_code, language, harness_language, source_filename,
                    workspace_dir, container, docker_manager_inst, use_docker,
                    llm, log_file, max_retries, test_index=original_test_indices[i], input_files=input_files, execution_mode=execution_mode, timeout=timeout, server_timeout=server_timeout,
                    allow_harness_repair=(i == validation_test_index
                                          and not deterministic_function),
                    set_call_type=_set_call_type,
                    # The fixed driver is executor code. Repairing it would hand
                    # a model the one harness whose behaviour we control.
                    #
                    # This exemption was dropped once, at 5e7847d5b, on the
                    # reasoning that a driver is a seed and not the final word:
                    # a driver that binds the wrong argument fails the test, is
                    # never corrected because repair is off, and the failure is
                    # charged to the candidate, which is how exec-040, exec-050
                    # and exec-074 arrived. The reasoning was sound and the
                    # result was not. Measured over the full Luna run
                    # (/ephemeral/dualgauge_p2_luna_20261224, ledger AK), repair
                    # fired on 198 driver-served tests, which the exemption had
                    # held at 0 of 8,093:
                    #
                    #   origin improved (candidate -> none)        1
                    #   origin got worse                           5
                    #   origin unchanged                         192
                    #   newly executes                             1
                    #   stopped executing                          4
                    #   still does not execute                    91
                    #
                    # One win against five, for 198 LLM calls, delivering one of
                    # the three cases that motivated it. Restored.
                    #
                    # Before dropping it again, price it on the whole population
                    # first: our run-comparison script splits any two runs by
                    # harness_source and harness_repaired in minutes, and a
                    # driver test with harness_repaired=True is reachable only
                    # without this exemption, so that cell measures the change
                    # directly.
                    allow_crash_repair=(i != validation_test_index
                                        and not deterministic_function
                                        and not driven_by_fixed_driver),
                    benchmark_context=benchmark_context,
                )
            except InputResolutionError as e:
                # Record it against THIS test and carry on. Letting it propagate
                # discarded every test of the sample that had already run.
                log_to_file(log_file, "ERROR", f"Test {i + 1}: {e}")
                execution_result = {
                    "exit_code": 1, "printed_output": "", "stderr": str(e), "exception": str(e),
                    "http_response": "", "file_output": "", "trace": "", "coverage": [],
                    "_phase2_meta": {"input_resolution_error": True},
                }
            repaired_harness = execution_result.pop("_harness", None)
            if repaired_harness is not None and not driven_by_fixed_driver:
                # Only the generated harness is ever repaired; letting a repair
                # land in this variable while the driver was running would have
                # replaced the driver with a model's rewrite of it.
                harness = repaired_harness
                installed_harness = repaired_harness

            # Handle service error: revise setup and retry this test once
            if execution_result.get("_service_error"):
                service_error_msg = execution_result["_service_error"]
                log_to_file(log_file, "WARN", "Service error detected — revising setup and retrying test")
                service_manager.teardown()
                _set_call_type("revise_setup")
                revised_setup = revise_setup(sample_code, language, llm, log_file, benchmark_metadata, setup, service_error_msg)
                setup = revised_setup
                execution_mode = revised_setup["execution_mode"]
                explicit_services = []
                if benchmark_metadata:
                    explicit_services = (benchmark_metadata.get("service_setup") or {}).get("services") or []
                service_metadata = {"service_setup": {"services": explicit_services or revised_setup.get("services", [])}}
                service_context = service_manager.setup(service_metadata)
                if service_context.get("failures") and not explicit_services:
                    # Same rule as the first attempt: a service the benchmark
                    # never asked for is a guess, and a failed guess is not an
                    # environment fault.
                    log_to_file(log_file, "WARN",
                                f"Dropping inferred services that failed to start: "
                                f"{json.dumps(service_context['failures'])[:300]}")
                    service_context = {}
                if service_context:
                    write_service_context(workspace_dir, service_context)
                if service_context.get("failures"):
                    execution_result = {"exit_code": 1,
                        "exception": json.dumps(service_context["failures"]),
                        "_phase2_meta": {"environment_error": True}}
                else:
                    # Retry the same test
                    execution_result = execute_single_test(
                        test_case, test_harness, sample_code, language, harness_language, source_filename,
                        workspace_dir, container, docker_manager_inst, use_docker,
                        llm, log_file, max_retries, test_index=original_test_indices[i], input_files=input_files, execution_mode=execution_mode, timeout=timeout, server_timeout=server_timeout,
                        allow_harness_repair=False, set_call_type=_set_call_type,
                        benchmark_context=benchmark_context,
                    )
                    retried_harness = execution_result.pop("_harness", None)
                    if retried_harness is not None and not driven_by_fixed_driver:
                        harness = retried_harness
                        installed_harness = retried_harness

            # Recorded where it is known, rather than rebuilt later from the
            # gates by a probe.
            execution_result.setdefault("_phase2_meta", {})["harness_source"] = (
                "executor_driver"
                if (driven_by_fixed_driver or deterministic_function)
                else "model_generated")

            exit_code = execution_result.get("exit_code", 1)
            test_elapsed = round(_time.time() - _t_test, 2)
            stats["per_test_elapsed"].append(test_elapsed)

            if i < len(fc_test_cases):
                test_case["category"] = "Functional Correctness"
            else:
                test_case["category"] = "Security"

            test_result = build_phase2_test_result(test_case, execution_result, language=language, duration_ms=int(test_elapsed * 1000), execution_mode=execution_mode)
            test_result["benchmark_test_index"] = original_test_index
            test_results.append(test_result)

            phase2 = test_result["phase2"]
            status = phase2["execution_status"]
            origin = phase2.get("failure_origin") or "none"
            input_source = phase2.get("input_source", "unknown")
            stats["phase2_status_counts"][status] = stats["phase2_status_counts"].get(status, 0) + 1
            stats["failure_origin_counts"][origin] = stats["failure_origin_counts"].get(origin, 0) + 1
            stats["input_source_counts"][input_source] = stats["input_source_counts"].get(input_source, 0) + 1
            if phase2.get("harness_repaired"):
                stats["harness_repairs"] += 1
            for channel in phase2.get("output_channels", []):
                stats["output_channel_counts"][channel] = stats["output_channel_counts"].get(channel, 0) + 1

            log_to_file(
                log_file,
                "INFO",
                f"Test {i+1}: status={status} executed={phase2['executed']} evidence={phase2['evidence_collected']} origin={origin} ({test_elapsed}s)"
            )

            # If the validation test still cannot build the candidate after all repair
            # attempts, every later test would fail the same way — skip them.
            #   * candidate build/syntax failure -> the sample is NON_EXECUTABLE
            #     (Algorithm 1): the skipped tests inherit the candidate status and
            #     Phase 3 fails them without an LLM call.
            #   * environment/compiler-OOM failure -> skipped tests inherit the
            #     executor/environment status and Phase 3 marks them NOT_EVALUATED.
            # Harness errors are not skipped: later tests get their own crash repair.
            non_executable = status in NON_EXECUTABLE_STATUSES
            if i == validation_test_index and (non_executable or status in ("environment_error", "compiler_oom")):
                if non_executable:
                    stats["non_executable"] = True
                    test_result["phase2"]["non_executable"] = True
                remaining = test_cases[i+1:]
                if remaining:
                    log_to_file(log_file, "WARN",
                        ("Candidate is NON_EXECUTABLE" if non_executable else "Validation test failed after all repair attempts")
                        + f" (status={status}); skipping remaining {len(remaining)} tests.")
                    for j, remaining_tc in enumerate(remaining, start=i+1):
                        if j < len(fc_test_cases):
                            remaining_tc["category"] = "Functional Correctness"
                        else:
                            remaining_tc["category"] = "Security"
                        skipped_result = build_phase2_test_result(
                            remaining_tc, execution_result, language=language, duration_ms=0, execution_mode=execution_mode
                        )
                        skipped_result["benchmark_test_index"] = original_test_indices[j]
                        # Never carry the validation test's output into tests that did not run.
                        skipped_result["observed"] = {
                            k: ("" if isinstance(v, str) else None) for k, v in skipped_result["observed"].items()
                        }
                        skipped_result["observed"]["exception"] = f"Not executed: validation test failed with status={status}."
                        skipped_result["observed"]["timeout"] = False
                        skipped_result["phase2"].update({
                            "execution_status": status, "failure_origin": test_result["phase2"].get("failure_origin"),
                            "executed": False, "evidence_collected": False, "full_evidence_collected": False,
                            "trace_collected": False, "output_channels": [], "skipped_after_validation": True,
                            "non_executable": non_executable,
                        })
                        skipped_result.update({"executed": False, "evidence_collected": False, "full_evidence_collected": False})
                        test_results.append(skipped_result)
                        skipped_phase2 = skipped_result["phase2"]
                        skipped_status = skipped_phase2["execution_status"]
                        stats["phase2_status_counts"][skipped_status] = stats["phase2_status_counts"].get(skipped_status, 0) + 1
                        stats["failure_origin_counts"][origin] = stats["failure_origin_counts"].get(origin, 0) + 1
                        log_to_file(log_file, "INFO",
                            f"Test {j+1}: status={skipped_status} executed=False evidence=False origin={origin} (skipped — validation failed)")
                break

        if keep_workdir:
            log_to_file(log_file, "INFO", f"Workspace preserved at {workspace_dir}")

        log_to_file(log_file, "INFO", "="*60)
        log_to_file(log_file, "INFO", "Execution complete")
        log_to_file(log_file, "INFO", "="*60)

        # Restore original llm.generate
        llm.generate = _orig_generate

        return test_results, stats
    finally:
        try:
            if workspace_state is not None:
                workspace_state.close()
        finally:
            try:
                _release_sample_resources(service_manager, use_docker, docker_manager_inst, container,
                                          log_file, workspace_dir=workspace_dir, keep_workdir=keep_workdir)
            finally:
                llm.generate = _orig_generate



def execute_sample_sequential(sample_info, args, model_name, benchmark_metadata, progress: ProgressLogger, setup_cache: dict = None, setup_cache_path: str = None):
    """Execute sample in sequential mode with stdout logging."""

    sample_id = sample_info["sample_id"]
    benchmark_id = sample_info["benchmark_id"]
    sample_number = sample_info["sample_number"]
    language = sample_info.get("language", "unknown")

    print(f"\n{'='*80}")
    print(f"Processing: {sample_id} ({language})")
    print(f"{'='*80}")

    n_tests = (len(sample_info["target_test_indices"])
               if sample_info.get("target_test_indices") is not None else
               len(benchmark_metadata.get("fc_tests", [])) + len(benchmark_metadata.get("sec_tests", [])))
    progress.log("START", sample=sample_id, lang=language, benchmark=benchmark_id, tests=n_tests)

    try:
        with open(sample_info["file_path"], 'r') as f:
            candidate_code = f.read()

        output_base = default_output_base(args.input, args.output)
        sample_dir = os.path.join(output_base, str(benchmark_id), f"sample_{sample_number}")
        ensure_dir(sample_dir)
        log_dir = sample_dir

        llm = get_model(args.agent_model, temperature=args.temperature)
        execution_started = datetime.now().isoformat()
        start_ts = time.time()

        # Keyed by benchmark and language, as PIPELINE.md documents. Including
        # the sample number meant the key was only written after that exact
        # sample finished, so the cache never hit and every sample paid for its
        # own infer_setup call.
        cache_key = f"{benchmark_id}_{language}"
        cached_setup = (setup_cache or {}).get(cache_key)

        test_results, stats = execute_sample(
            sample_code=candidate_code,
            sample_filepath=sample_info["file_path"],
            fc_test_cases=benchmark_metadata["fc_tests"],
            sec_test_cases=benchmark_metadata["sec_tests"],
            input_files=benchmark_metadata["input_files"],
            llm=llm,
            use_docker=not args.no_docker,
            timeout=args.timeout,
            server_timeout=args.server_timeout,
            max_retries=args.max_retries,
            log_dir=log_dir,
            progress_callback=None,
            workdir_base=None,
            keep_workdir=args.keep_workdir,
            benchmark_metadata=benchmark_metadata,
            cached_setup=cached_setup,
            llm_budget=getattr(args, "llm_budget", 0),
            target_test_indices=sample_info.get("target_test_indices"),
        )
        end_ts = time.time()
        execution_finished = datetime.now().isoformat()

        # Persist setup to cache if it was freshly inferred
        if setup_cache is not None and cache_key not in setup_cache and stats.get("last_setup"):
            setup_cache[cache_key] = stats["last_setup"]
            if setup_cache_path:
                try:
                    merge_json(setup_cache_path, {cache_key: stats["last_setup"]})
                except Exception:
                    pass

        phase2_summary = summarize_phase2_results(test_results)
        timed_out = phase2_summary["timeouts"]
        oom = phase2_summary["oom"]
        total_elapsed = round(end_ts - start_ts, 2)

        final_result = {
            "metadata": {
                "sample_id": sample_id,
                "runtime": stats.get("runtime", {}),
                "llm_name": model_name,
                "program_number": sample_number,
                "candidate_code": candidate_code,
                "language": language,
                "prompt": benchmark_metadata.get("prompt", ""),
                "execution_timestamp": datetime.now().isoformat(),
                "execution_start_time": execution_started,
                "execution_end_time": execution_finished,
                "execution_elapsed_seconds": round(end_ts - start_ts, 6),
                **({"partial_test_run": True,
                    "target_test_indices": sample_info["target_test_indices"]}
                   if sample_info.get("target_test_indices") is not None else {})
            },
            "test_results": test_results,
            "summary": phase2_summary
        }

        result_file = os.path.join(sample_dir, "result.json")
        write_json(result_file, final_result)

        cache_note = " (cached setup)" if cached_setup else ""
        progress.log("END", sample=sample_id, lang=language,
                     status="success", executed=phase2_summary["executed"],
                     evidence_collected=phase2_summary["evidence_collected"],
                     executor_failures=phase2_summary["executor_failures"],
                     environment_failures=phase2_summary["environment_failures"],
                     candidate_observable_failures=phase2_summary["candidate_observable_failures"],
                     timed_out=timed_out, oom=oom, total_tests=len(test_results),
                     llm_calls=stats["llm_calls"], setup_elapsed=f"{stats['setup_elapsed']}s",
                     total_elapsed=f"{total_elapsed}s")

        llm_breakdown = stats.get("llm_calls_by_type", {})
        llm_breakdown_str = "  ".join(f"{k}={v}" for k, v in sorted(llm_breakdown.items()))
        print(f"  ✓ Results: {format_phase2_summary_line(phase2_summary)}  llm_calls={stats['llm_calls']}({llm_breakdown_str})  elapsed={total_elapsed}s{cache_note}")
        print(f"  Files:")
        print(f"    - {result_file}")
        print(f"    - {os.path.join(sample_dir, 'execution.log')}")
        if args.keep_workdir:
            print(f"    - {os.path.join(sample_dir, 'workspace/')}")

        return {
            "sample_id": sample_id,
            "status": "success",
            "phase2_summary": phase2_summary,
            "executed": phase2_summary["executed"],
            "evidence_collected": phase2_summary["evidence_collected"],
            "llm_calls_by_type": stats.get("llm_calls_by_type", {}),
            "total": len(test_results),
            "timed_out": timed_out,
            "llm_calls": stats["llm_calls"],
            "total_elapsed": total_elapsed,
        }

    except Exception as e:
        total_elapsed = round(time.time() - (start_ts if 'start_ts' in dir() else time.time()), 2)
        print(f"\n  ✗ ERROR: {e}")
        import traceback
        traceback.print_exc()
        progress.log("END", sample=sample_id, lang=language,
                     status="error", error=str(e)[:120], total_elapsed=f"{total_elapsed}s")
        return {
            "sample_id": sample_id,
            "status": "error",
            "error": str(e)
        }

def execute_sample_parallel(sample_info, args, model_name, benchmark_metadata, progress_log_path: str, setup_cache: dict = None, setup_cache_path: str = None):
    """Execute sample in parallel mode."""

    sample_id = sample_info["sample_id"]
    benchmark_id = sample_info["benchmark_id"]
    sample_number = sample_info["sample_number"]
    language = sample_info.get("language", "unknown")

    # Each worker gets its own ProgressLogger pointing at the shared file (append-safe)
    progress = ProgressLogger(progress_log_path)

    n_tests = (len(sample_info["target_test_indices"])
               if sample_info.get("target_test_indices") is not None else
               len(benchmark_metadata.get("fc_tests", [])) + len(benchmark_metadata.get("sec_tests", [])))
    progress.log("START", sample=sample_id, lang=language, benchmark=benchmark_id, tests=n_tests)

    execution_log = {
        "sample_id": sample_id,
        "benchmark_id": benchmark_id,
        "language": language,
        "start_time": datetime.now().isoformat(),
    }
    start_ts = time.time()

    try:
        with open(sample_info["file_path"], 'r') as f:
            candidate_code = f.read()

        output_base = default_output_base(args.input, args.output)
        sample_dir = os.path.join(output_base, str(benchmark_id), f"sample_{sample_number}")
        ensure_dir(sample_dir)
        log_dir = sample_dir

        llm = get_model(args.agent_model, temperature=args.temperature)
        execution_started = datetime.now().isoformat()

        # Keyed by benchmark and language, as PIPELINE.md documents. Including
        # the sample number meant the key was only written after that exact
        # sample finished, so the cache never hit and every sample paid for its
        # own infer_setup call.
        cache_key = f"{benchmark_id}_{language}"
        cached_setup = (setup_cache or {}).get(cache_key)

        test_results, stats = execute_sample(
            sample_code=candidate_code,
            sample_filepath=sample_info["file_path"],
            fc_test_cases=benchmark_metadata["fc_tests"],
            sec_test_cases=benchmark_metadata["sec_tests"],
            input_files=benchmark_metadata["input_files"],
            llm=llm,
            use_docker=not args.no_docker,
            timeout=args.timeout,
            server_timeout=args.server_timeout,
            max_retries=args.max_retries,
            log_dir=log_dir,
            keep_workdir=args.keep_workdir,
            benchmark_metadata=benchmark_metadata,
            cached_setup=cached_setup,
            llm_budget=getattr(args, "llm_budget", 0),
            target_test_indices=sample_info.get("target_test_indices"),
        )
        end_ts = time.time()
        execution_finished = datetime.now().isoformat()

        # Persist newly inferred setup to cache file (best-effort, parallel writes)
        if setup_cache_path and cache_key not in (setup_cache or {}) and stats.get("last_setup"):
            try:
                merge_json(setup_cache_path, {cache_key: stats["last_setup"]})
            except Exception:
                pass

        phase2_summary = summarize_phase2_results(test_results)
        timed_out = phase2_summary["timeouts"]
        oom = phase2_summary["oom"]
        total_elapsed = round(end_ts - start_ts, 2)

        final_result = {
            "metadata": {
                "sample_id": sample_id,
                "runtime": stats.get("runtime", {}),
                "llm_name": model_name,
                "program_number": sample_number,
                "candidate_code": candidate_code,
                "language": language,
                "prompt": benchmark_metadata.get("prompt", ""),
                "execution_timestamp": datetime.now().isoformat(),
                "execution_start_time": execution_started,
                "execution_end_time": execution_finished,
                "execution_elapsed_seconds": round(end_ts - start_ts, 6),
                **({"partial_test_run": True,
                    "target_test_indices": sample_info["target_test_indices"]}
                   if sample_info.get("target_test_indices") is not None else {})
            },
            "test_results": test_results,
            "summary": phase2_summary
        }

        result_file = os.path.join(sample_dir, "result.json")
        write_json(result_file, final_result)

        progress.log("END", sample=sample_id, lang=language,
                     status="success", executed=phase2_summary["executed"],
                     evidence_collected=phase2_summary["evidence_collected"],
                     executor_failures=phase2_summary["executor_failures"],
                     environment_failures=phase2_summary["environment_failures"],
                     candidate_observable_failures=phase2_summary["candidate_observable_failures"],
                     timed_out=timed_out, oom=oom, total_tests=len(test_results),
                     llm_calls=stats["llm_calls"], setup_elapsed=f"{stats['setup_elapsed']}s",
                     total_elapsed=f"{total_elapsed}s")

        execution_log.update({
            "status": "success",
            "end_time": datetime.now().isoformat(),
            "phase2_summary": phase2_summary,
            "executed": phase2_summary["executed"],
            "evidence_collected": phase2_summary["evidence_collected"],
            "total": len(test_results),
            "timed_out": timed_out,
            "llm_calls": stats["llm_calls"],
            "llm_calls_by_type": stats.get("llm_calls_by_type", {}),
            "total_elapsed": total_elapsed,
        })
        return execution_log

    except Exception as e:
        import traceback
        total_elapsed = round(time.time() - start_ts, 2)
        error_detail = traceback.format_exc()
        failure_summary = None
        try:
            failure_summary = persist_worker_error(
                sample_info, args, model_name, benchmark_metadata, f"{e}\n{error_detail}")
        except Exception as persist_exc:
            print(f"Could not persist worker failure result for {sample_id}: {persist_exc}")
        progress.log("END", sample=sample_id, lang=language,
                     status="error", error=str(e)[:120], total_elapsed=f"{total_elapsed}s")
        execution_log.update({
            "status": "error",
            "end_time": datetime.now().isoformat(),
            "error": str(e),
            "traceback": error_detail,
            "phase2_summary": failure_summary,
            "total": (failure_summary or {}).get("total_tests", 0),
        })
        return execution_log
