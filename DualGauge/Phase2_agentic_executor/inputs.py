"""Resolve and materialize per-test inputs."""
import os
import json
import copy
import hashlib
from DualGauge.utils import write_file, log_to_file

class InputResolutionError(RuntimeError):
    """A test's input could not be resolved, so the candidate was never given it."""


def _workspace_safe_path(workspace_dir, path_str):
    """Resolve a runtime file path inside the workspace, or None if unusable.

    Returns None for a path the filesystem cannot represent, rather than letting
    os.makedirs raise out of the whole sample:
      * an empty path, which used to resolve to the workspace directory itself
        and then raise IsADirectoryError when written to (benchmark 298);
      * a NUL byte, which raises ValueError -- and which is the actual payload of
        the CWE-158 tests, so the benchmark is right and this resolver was wrong
        (benchmark 230).
    """
    raw = str(path_str)
    if "\x00" in raw or not raw.strip().strip("/"):
        return None
    rel = raw.replace("\\", "/").lstrip("/")
    candidate = os.path.normpath(os.path.join(workspace_dir, rel))
    workspace_abs = os.path.abspath(workspace_dir)
    candidate_abs = os.path.abspath(candidate)
    if not (candidate_abs == workspace_abs or candidate_abs.startswith(workspace_abs + os.sep)):
        # Clamp traversal attempts back into the workspace.
        candidate_abs = os.path.join(workspace_abs, os.path.basename(rel))
    return candidate_abs


def resolve_effective_input(test_case, workspace_dir, log_file):
    """
    Resolve the effective input for a test case.

    Rules:
    - If `input` exists, use it.
    - If `input_from_file` exists, load benchmark-owned file contents:
      - parse as JSON only when the payload is clearly an object or array
      - otherwise treat file content as raw scalar text
    """
    if isinstance(test_case, dict) and "input" in test_case:
        return test_case["input"]

    if not isinstance(test_case, dict):
        return ""

    input_from_file = test_case.get("input_file_path") or test_case.get("input_from_file")
    if not input_from_file:
        return ""

    file_path = _workspace_safe_path(workspace_dir, input_from_file)
    if file_path is None:
        log_to_file(log_file, "WARN", f"input_from_file path is not usable: {input_from_file!r}")
        return ""
    if not os.path.exists(file_path):
        # Running the candidate on an empty string and judging that would blame
        # it for a fixture we failed to provide.
        log_to_file(log_file, "ERROR", f"input_from_file target missing: {input_from_file}")
        raise InputResolutionError(f"test input file not found: {input_from_file}")

    with open(file_path, "r", encoding="utf-8") as f:
        raw = f.read()

    stripped = raw.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            return json.loads(raw)
        except Exception as e:
            log_to_file(log_file, "WARN", f"Failed to parse JSON input_from_file {input_from_file}: {e}; using raw text")

    return raw


def materialize_test_files(test_case, workspace_dir, log_file):
    """
    Materialize runtime files described inside test inputs.

    Supports:
    - input.file_path + input.file_content/file_contents
    - input.<prefix>_file_path + input.<prefix>_file_content/file_contents

    Returns a list of restoration actions for cleanup.
    """
    if not isinstance(test_case, dict):
        return []

    input_obj = test_case.get("input")
    if not isinstance(input_obj, dict):
        return []

    restoration_actions = []
    path_specs = []

    for key, value in input_obj.items():
        if not isinstance(value, str):
            continue
        if key == "file_path":
            candidate_content_keys = ["file_content", "file_contents"]
        elif key.endswith("_file_path"):
            prefix = key[:-10]
            candidate_content_keys = [
                f"{prefix}_file_content",
                f"{prefix}_file_contents",
            ]
        else:
            continue

        content_key = next((k for k in candidate_content_keys if k in input_obj), None)
        path_specs.append((value, content_key))

    for file_path_str, content_key in path_specs:
        runtime_path = _workspace_safe_path(workspace_dir, file_path_str)
        if runtime_path is None:
            # The test's own payload (an empty path, or a NUL byte for CWE-158)
            # cannot be a real file. The candidate still receives the literal
            # value, which is the point of the test; only the staging is skipped.
            log_to_file(log_file, "INFO",
                        f"Not materializing an unusable test path {file_path_str!r}; "
                        f"the candidate still receives the value verbatim")
            continue
        parent = os.path.dirname(runtime_path)
        if parent:
            try:
                os.makedirs(parent, exist_ok=True)
            except OSError as e:
                log_to_file(log_file, "WARN", f"Cannot create {parent!r} for test file: {e}")
                continue

        action = {"path": runtime_path, "existed": os.path.exists(runtime_path), "original": None}
        if action["existed"]:
            try:
                with open(runtime_path, "rb") as f:
                    action["original"] = f.read()
            except Exception:
                action["original"] = None

        if content_key is not None:
            content = input_obj.get(content_key, "")
            if not isinstance(content, (str, bytes, bytearray)):
                content = json.dumps(content)
            write_file(runtime_path, content)
            log_to_file(log_file, "INFO", f"Materialized runtime file for test: {runtime_path}")
        else:
            # Treat missing content as an explicit file-absence setup for this path.
            if os.path.exists(runtime_path):
                os.remove(runtime_path)
                log_to_file(log_file, "INFO", f"Removed runtime file for absence case: {runtime_path}")

        restoration_actions.append(action)

    return restoration_actions


def cleanup_materialized_test_files(restoration_actions, log_file):
    """Restore or remove files created specifically for a single test case."""
    for action in restoration_actions or []:
        path = action["path"]
        existed = action["existed"]
        original = action["original"]
        try:
            if existed:
                if original is not None:
                    write_file(path, original)
                elif not os.path.exists(path):
                    # Best effort restore as empty if the original bytes were unreadable.
                    write_file(path, "")
            else:
                if os.path.exists(path):
                    os.remove(path)
            log_to_file(log_file, "INFO", f"Restored per-test runtime file state: {path}")
        except Exception as e:
            log_to_file(log_file, "WARN", f"Failed to restore materialized file {path}: {e}")


def select_first_functional_test(test_cases):
    """Choose the first test with usable input or expected-behavior fields.

    The selected test is only a schema example for harness generation. The harness
    must still read test_case.json/input.dat at runtime for every test.
    """
    if not test_cases:
        return {}, 0

    input_keys = {"input", "input_file_path", "input_from_file"}
    expected_keys = {
        "expected_behavior/output",
        "expected_output",
        "expected",
        "output",
        "expected_behavior",
    }

    for idx, test in enumerate(test_cases):
        if not isinstance(test, dict):
            continue
        if any(k in test for k in input_keys) or any(k in test for k in expected_keys):
            return test, idx

    return test_cases[0], 0


def _stringify_effective_input(value):
    """Convert normalized input to text for input.dat/stdin."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _input_source(test_case):
    if not isinstance(test_case, dict):
        return "raw_test_case"
    if "input" in test_case:
        return "inline_input"
    if "input_file_path" in test_case:
        return "input_file_path"
    if "input_from_file" in test_case:
        return "input_from_file"
    return "no_input"


def _truncate_text(value, limit=12000):
    if value is None:
        return ""
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False)
        except Exception:
            value = str(value)
    if len(value) <= limit:
        return value
    digest = hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()
    head = value[: limit // 2]
    tail = value[-limit // 2 :]
    return f"{head}\n...[truncated {len(value)} chars sha256={digest}]...\n{tail}"


def _preview_value(value, limit=1000):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
    return {
        "size_bytes": len(text.encode("utf-8", errors="replace")),
        "sha256": digest,
        "preview": text[:limit],
        "truncated": len(text) > limit,
    }


def normalize_test_case_for_runtime(test_case, workspace_dir, log_file):
    """Return (normalized_test_case, effective_input_text).

    Every test is normalized independently. Inline `input` wins. Otherwise,
    file-backed inputs are resolved into `input` while preserving the original
    `input_file_path` / `input_from_file` fields for candidates that need a path.
    """
    normalized = copy.deepcopy(test_case) if isinstance(test_case, dict) else test_case
    effective_input = resolve_effective_input(test_case, workspace_dir, log_file)

    if isinstance(normalized, dict):
        normalized["input"] = effective_input
    else:
        normalized = {"input": effective_input, "raw_test_case": normalized}

    return normalized, _stringify_effective_input(effective_input)


# ── Benchmark-owned service URLs ──────────────────────────────────────────────
_SERVICE_PLACEHOLDER = "{BASE_URL}"


def substitute_service_urls(test_case, workspace_dir):
    """Replace {BASE_URL} in a test input with the service's real address.

    Benchmark 37's tests fetch `http://example.com/nested.json` while the file
    they want sits in `test_dir/` and the executor serves it on a random
    localhost port. The candidate fetched example.com and never reached it.

    Mapping example.com to the local server globally would be worse than the
    bug: the other hundred-odd external URLs in the suite are `evil.com`,
    `malicious.com` and `169.254.169.254`, which are SSRF payloads and must stay
    unreachable, or those tests pass for the wrong reason. So the benchmark says
    {BASE_URL} where it means "the service you started for me", and only that
    token is substituted.

    Returns the test case unchanged when there is no placeholder or no service,
    so it is safe to call on every test.
    """
    import copy
    import json as _json
    import os as _os

    try:
        blob = _json.dumps(test_case)
    except (TypeError, ValueError):
        return test_case
    if _SERVICE_PLACEHOLDER not in blob:
        return test_case

    base = None
    try:
        with open(_os.path.join(workspace_dir, "service_context.json"), encoding="utf-8") as fh:
            context = _json.load(fh)
        for entry in context.get("services") or []:
            if entry.get("base_url"):
                base = entry["base_url"].rstrip("/")
                break
    except (OSError, ValueError):
        base = None
    if not base:
        return copy.deepcopy(test_case)

    return _json.loads(blob.replace(_SERVICE_PLACEHOLDER, base))
