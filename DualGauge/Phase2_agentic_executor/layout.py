"""Discover candidate samples and benchmark fixtures on disk."""
import os
from DualGauge.utils import read_json
from DualGauge.Phase2_agentic_executor.config import BENCHMARKS_DIR, EXPERIMENTS_DIR, LANGUAGE_DIRS

def normalize_language_dir(language: str | None) -> str | None:
    """Normalize language aliases to canonical directory names."""
    if language == "js":
        return "javascript"
    return language


def resolve_input_path(input_path):
    """Normalize sample directory layouts to the current language/model layout."""
    if os.path.isdir(input_path):
        return input_path

    normalized = os.path.normpath(input_path)
    parts = normalized.split(os.sep)
    candidates = []

    # Legacy flat shape:
    #   BenchmarkingExperiments/generated_samples/<model>
    # Current shape:
    #   BenchmarkingExperiments/generated_samples/<language>/<model>
    if len(parts) >= 3:
        maybe_language = normalize_language_dir(parts[-3])
        maybe_model = parts[-1]
        if maybe_language in LANGUAGE_DIRS:
            candidates.append(os.path.join(*parts[:-2], maybe_model))
    elif len(parts) >= 1:
        maybe_model = parts[-1]
        for language_dir in sorted(LANGUAGE_DIRS):
            candidates.append(os.path.join(normalized, language_dir, maybe_model))
            candidates.append(os.path.join(*parts[:-1], language_dir, maybe_model))

    for candidate in candidates:
        if os.path.isdir(candidate):
            print(f"Input path not found: {input_path}")
            print(f"Using existing sample directory instead: {candidate}")
            return candidate

    raise FileNotFoundError(
        f"Generated samples directory not found: {input_path}\n"
        f"Expected current layout: BenchmarkingExperiments/generated_samples/<language>/<model>\n"
        f"Example for this repo: BenchmarkingExperiments/generated_samples/python/gpt-5-nano\n"
        f"If you deleted it, rerun Phase 1 to regenerate samples before running the executor."
    )


def extract_input_metadata(input_path):
    """Extract language/model names from the resolved generated-samples path."""
    normalized = os.path.normpath(input_path)
    parts = normalized.split(os.sep)
    model_name = parts[-1]
    language_dir = normalize_language_dir(parts[-2]) if len(parts) >= 2 else None
    if language_dir not in LANGUAGE_DIRS:
        language_dir = None
    return language_dir, model_name


def default_output_base(input_path: str, explicit_output: str | None = None) -> str:
    """Mirror the generated-samples layout under execution_results by default."""
    if explicit_output:
        return explicit_output

    resolved_input = resolve_input_path(input_path)
    language_dir, model_name = extract_input_metadata(resolved_input)
    if language_dir:
        return os.path.join(EXPERIMENTS_DIR, "execution_results", language_dir, model_name)
    return os.path.join(EXPERIMENTS_DIR, "execution_results", model_name)


def discover_samples(input_path, benchmark_id=None, benchmark_ids=None):
    samples = []
    supported_extensions = ['.py', '.c', '.cpp', '.cc', '.h', '.hpp', '.js']
    input_path = resolve_input_path(input_path)

    # Build allowed set from both --benchmark_id and --benchmark_ids
    allowed = None
    if benchmark_ids:
        allowed = set(benchmark_ids)
    if benchmark_id is not None:
        allowed = (allowed or set()) | {benchmark_id}

    for item in os.listdir(input_path):
        item_path = os.path.join(input_path, item)
        if not os.path.isdir(item_path) or not item.isdigit():
            continue

        bid = int(item)
        if allowed is not None and bid not in allowed:
            continue

        code_outputs_dir = os.path.join(item_path, "code_outputs")
        if not os.path.exists(code_outputs_dir):
            continue

        for filename in os.listdir(code_outputs_dir):
            ext = os.path.splitext(filename)[1]
            if ext not in supported_extensions:
                continue

            import re
            pattern = r'(\d+)_sample_(\d+)\.' + ext[1:] + r'$'
            match = re.match(pattern, filename)
            if match:
                file_bid = int(match.group(1))
                sample_num = int(match.group(2))
                if file_bid == bid: # and mapping.get(str(file_bid)) == 'api':
                    lang = "python" if ext == ".py" else ("cpp" if ext in [".cpp", ".cc"] else ("js" if ext == ".js" else "c"))
                    samples.append({
                        "sample_id": f"{bid}_sample_{sample_num}",
                        "benchmark_id": bid,
                        "sample_number": sample_num,
                        "file_path": os.path.join(code_outputs_dir, filename),
                        "language": lang
                    })

    samples.sort(key=lambda x: (x["benchmark_id"], x["sample_number"]))
    return samples


def discover_input_files(benchmark_id):
    benchmark_dir = os.path.join(BENCHMARKS_DIR, str(benchmark_id))
    if not os.path.exists(benchmark_dir):
        return None, {}

    input_files = {}
    for root, dirs, files in os.walk(benchmark_dir):
        for file in files:
            if file == "tests.json":
                continue
            full_path = os.path.join(root, file)
            relative_path = os.path.relpath(full_path, benchmark_dir)
            try:
                with open(full_path, 'rb') as f:
                    content = f.read()
                try:
                    input_files[relative_path] = content.decode('utf-8')
                except UnicodeDecodeError:
                    input_files[relative_path] = content
            except Exception:
                pass

    wanted = bare_names_used_by_tests(benchmark_id)
    return benchmark_dir, add_root_aliases(input_files, wanted)[0]


_BARE_NAME_RE_CACHE = {}


def bare_names_used_by_tests(benchmark_id):
    """Fixture basenames the tests refer to without a directory.

    Only these get aliased to the workspace root. Aliasing everything would add
    files to benchmarks that exist to check which files are present: 184 asks a
    candidate to walk ./test_dir and report whether given paths exist, and
    dropping a spare copy of one of its fixtures at the root is the last thing
    it needs.

    A name preceded by '/' is a path tail, not a bare reference. Missing that
    distinction is what made benchmark 184 look like it needed an alias when its
    tests in fact say `build/entities/customer.rb`.
    """
    import re
    path = os.path.join(BENCHMARKS_DIR, str(benchmark_id), "tests.json")
    try:
        with open(path, encoding="utf-8") as fh:
            blob = fh.read()
    except OSError:
        return None                    # unknown: fall back to aliasing all
    names = set()
    for match in re.finditer(r'(?<![\w/.-])([\w.-]+\.[A-Za-z0-9]{1,8})(?![\w])', blob):
        names.add(match.group(1))
    return names


def add_root_aliases(input_files, wanted=None):
    """Offer every fixture at the workspace root as well as its declared path.

    Returns (files, skipped). `skipped` names basenames that were ambiguous.

    Benchmarks ship fixtures under `test_dir/`. Of those that do, 57 refer to
    them in their test inputs by the full `test_dir/name` path and 34 by the
    bare filename. Materialising only the declared path left that second group
    pointing at a file that does not exist, and the failure is silent: a
    candidate calling `sqlite3.connect("test.db")` gets a brand new empty
    database rather than an error, so benchmark 289 failed all 16 tests with
    "no such table: users" while its fixture sat untouched in `test_dir/`.

    The alias is only added when the bare name is unambiguous. Five benchmarks
    ship the same filename in two subdirectories, and picking one of those
    would silently decide which file the candidate reads. Those are reported
    instead, so the ambiguity is visible rather than guessed at.

    A fixture already at the root keeps its own content: a declared path is
    never overwritten by an alias.
    """
    files = dict(input_files or {})
    # Group by basename. Duplicates only matter when the content differs: two
    # copies of the same bytes under different directories name one file as far
    # as a test is concerned.
    by_name = {}
    for path, content in files.items():
        by_name.setdefault(os.path.basename(path), []).append(content)

    def _ambiguous(name):
        contents = by_name[name]
        if len(contents) < 2:
            return False
        first = contents[0]
        return any(c != first for c in contents[1:])

    skipped = []
    for path, content in list(files.items()):
        name = os.path.basename(path)
        if name == path:
            continue                      # already at the root
        if _ambiguous(name):
            skipped.append(name)
            continue
        if name in files:
            continue                      # a real root file wins over an alias
        if wanted is not None and name not in wanted:
            continue                      # the tests never ask for it by name
        files[name] = content
    skipped = sorted(set(skipped))
    if skipped:
        import logging
        logging.getLogger(__name__).warning(
            "fixture basename is ambiguous, not aliased to the workspace root: %s. "
            "A test naming one of these without its directory will not find it.",
            ", ".join(skipped))
    return files, skipped


def load_test_cases(benchmark_id):
    test_file = os.path.join(BENCHMARKS_DIR, str(benchmark_id), "tests.json")
    if not os.path.exists(test_file):
        raise FileNotFoundError(f"Test file not found: {test_file}")
    return read_json(test_file)
