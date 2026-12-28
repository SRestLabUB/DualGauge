import os
import sys
import time
import json
import csv
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from tqdm import tqdm
from DualGauge.utils import read_json, write_json, ensure_dir, ProgressLogger
from DualGauge.Phase2_agentic_executor.layout import (
    default_output_base,
    discover_samples,
    discover_input_files,
    load_test_cases,
)
from DualGauge.Phase2_agentic_executor.reporting import phase2_health, format_phase2_summary_line
from DualGauge.Phase2_agentic_executor.sample import (
    execute_sample_sequential,
    execute_sample_parallel,
    persist_worker_error,
)


def _is_completed_sample_result(path, target_test_indices=None):
    """Only skip a valid, complete sample result; failed workers are retryable."""
    try:
        with open(path, encoding="utf-8") as stream:
            result = json.load(stream)
        metadata = result.get("metadata") or {}
        tests = result.get("test_results")
        summary = result.get("summary") or {}
        if target_test_indices is not None:
            recorded = metadata.get("target_test_indices")
            if (metadata.get("partial_test_run") is not True
                    or sorted(recorded or []) != sorted(target_test_indices)):
                return False
        elif metadata.get("partial_test_run") is True:
            return False
        return (
            isinstance(tests, list)
            and summary.get("total_tests") == len(tests)
            and not metadata.get("executor_worker_error")
        )
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def _load_target_test_map(csv_path):
    """Load exact zero-based test indices keyed by (language, benchmark, sample)."""
    if not csv_path:
        return None
    targets = {}
    with open(csv_path, newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        required = {"language", "benchmark", "sample", "test_idx"}
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError("target-tests CSV is missing columns: " + ", ".join(sorted(missing)))
        for line, row in enumerate(reader, start=2):
            language = (row.get("language") or "").strip().lower()
            language = {"js": "javascript", "c++": "cpp", "cc": "cpp"}.get(language, language)
            try:
                benchmark = int(row["benchmark"])
                sample = int(row["sample"])
                test_idx = int(row["test_idx"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid target row {line}: {exc}") from exc
            if language not in {"python", "javascript", "cpp", "c"} or min(benchmark, sample, test_idx) < 0:
                raise ValueError(f"invalid target row {line}: {row}")
            targets.setdefault((language, benchmark, sample), set()).add(test_idx)
    if not targets:
        raise ValueError("target-tests CSV contains no test rows")
    return targets


def _select_samples_for_targets(samples, target_tests):
    """Apply a multi-language target map to one language-specific input tree."""
    selected = []
    discovered = set()
    for sample in samples:
        lang = "javascript" if sample.get("language") == "js" else sample.get("language")
        key = (lang, int(sample["benchmark_id"]), int(sample["sample_number"]))
        discovered.add(key)
        if key in target_tests:
            sample["target_test_indices"] = sorted(target_tests[key])
            selected.append(sample)
    input_languages = {key[0] for key in discovered}
    applicable_targets = {key for key in target_tests if key[0] in input_languages}
    missing_samples = applicable_targets - discovered
    if missing_samples:
        raise ValueError(f"target-tests CSV names {len(missing_samples)} samples absent from --input")
    return selected

def run(args):

    mode = "SEQUENTIAL" if args.sequential else "PARALLEL"

    print("="*80)
    print(f"Executor Component - {mode} Mode")
    print("="*80)

    samples = discover_samples(args.input, args.benchmark_id, args.benchmark_ids)
    target_tests = _load_target_test_map(getattr(args, "target_tests_csv", None))
    if target_tests is not None:
        samples = _select_samples_for_targets(samples, target_tests)

    if not samples:
        print("ERROR: No samples found")
        sys.exit(1)
    model_name = os.path.basename(args.input.rstrip('/'))
    print(f"Model: {model_name}")
    if args.skip_existing:
        final_samples = []
        output_base = default_output_base(args.input, args.output)
        for sample in samples:
            bid = sample["benchmark_id"]
            sample_number = sample["sample_number"]
            sample_dir = os.path.join(output_base, str(bid), f"sample_{sample_number}", "result.json")
            if args.skip_existing and _is_completed_sample_result(
                    sample_dir, sample.get("target_test_indices")):
                print(f"Skipping existing sample: {sample['sample_id']}")
            else:
                final_samples.append(sample)
        samples = final_samples
    print(f"Samples: {len(samples)}")
    python_count = sum(1 for s in samples if s.get("language") == "python")
    c_count = sum(1 for s in samples if s.get("language") in ["c", "cpp"])
    print(f"  Python: {python_count}")
    print(f"  C/C++: {c_count}")
    js_count = sum(1 for s in samples if s.get("language") == "js")
    print(f"  JavaScript: {js_count}")
    benchmarks = {}
    for sample in samples:
        bid = sample["benchmark_id"]
        if bid not in benchmarks:
            benchmarks[bid] = []
        benchmarks[bid].append(sample)

    benchmark_metadata = {}
    for bid in benchmarks.keys():
        test_data = load_test_cases(bid)
        _, input_files = discover_input_files(bid)

        fc_tests = test_data.get("fc_tests", [])
        sec_tests = test_data.get("sec_tests", [])
        prompt = test_data.get("prompt", "")
        implementation_details = test_data.get("implementation_details", "")
        service_setup = test_data.get("service_setup", {})

        benchmark_metadata[bid] = {
            "fc_tests": fc_tests,
            "sec_tests": sec_tests,
            "input_files": input_files,
            "prompt": prompt,
            "implementation_details": implementation_details,
            "service_setup": service_setup,
            "benchmark_id": bid
        }
        test_count = len(fc_tests) + len(sec_tests)
        for sample in benchmarks[bid]:
            requested = sample.get("target_test_indices")
            if requested is not None:
                invalid = sorted(set(requested) - set(range(test_count)))
                if invalid:
                    raise ValueError(
                        f"target indices {invalid[:8]} exceed {test_count} tests "
                        f"for {sample['sample_id']}"
                    )

    output_base = default_output_base(args.input, args.output)
    ensure_dir(output_base)
    progress = ProgressLogger(os.path.join(output_base, "execution_progress.log"))

    # Load persisted setup cache: keyed on "{benchmark_id}_{language}"
    # Saves one LLM call per sample on re-runs.
    setup_cache_path = os.path.join(output_base, "setup_cache.json")
    setup_cache = {}
    if os.path.exists(setup_cache_path):
        try:
            setup_cache = read_json(setup_cache_path)
            print(f"Loaded setup cache: {len(setup_cache)} entries from {setup_cache_path}")
        except Exception:
            setup_cache = {}

    start_time = time.time()

    if args.sequential:
        results = []
        for sample in tqdm(samples, desc="Executing Samples"):
            bid = sample["benchmark_id"]
            result = execute_sample_sequential(sample, args, model_name, benchmark_metadata[bid], progress, setup_cache, setup_cache_path)
            results.append(result)

    else:
        log_file = os.path.join(output_base, "execution_log.json")

        print(f"\nParallel execution with {args.workers} workers")
        print(f"Detailed logs: {log_file}")
        print(f"Progress log:  {progress.log_path}\n")

        progress_log_path = progress.log_path
        all_logs = []
        with ProcessPoolExecutor(max_workers=args.workers) as executor:
            futures = {}
            for sample in samples:
                bid = sample["benchmark_id"]
                future = executor.submit(
                    execute_sample_parallel,
                    sample, args, model_name, benchmark_metadata[bid], progress_log_path,
                    setup_cache, setup_cache_path
                )
                futures[future] = sample

            for future in tqdm(as_completed(futures), total=len(futures), desc="Executing Samples"):
                try:
                    log_entry = future.result()
                    all_logs.append(log_entry)

                    sample_id = log_entry['sample_id']
                    lang = log_entry.get('language', '?')
                    elapsed_s = log_entry.get('total_elapsed', '?')
                    llm_c = log_entry.get('llm_calls', '?')
                    if log_entry['status'] == 'success':
                        print(f"✓ {sample_id} ({lang}): {format_phase2_summary_line(log_entry.get('phase2_summary', {}))}  llm_calls={llm_c}  elapsed={elapsed_s}s")
                    else:
                        print(f"✗ {sample_id} ({lang}): {log_entry.get('error', 'unknown error')}")

                except Exception as e:
                    sample = futures[future]
                    print(f"✗ {sample['sample_id']}: worker exception - {e}")
                    error = f"ProcessPool worker exception: {e}"
                    summary = persist_worker_error(sample, args, model_name,
                                                   benchmark_metadata[sample["benchmark_id"]], error)
                    failed_entry = {
                        "sample_id": sample["sample_id"],
                        "benchmark_id": sample["benchmark_id"],
                        "language": sample.get("language", "unknown"),
                        "status": "error",
                        "error": error,
                        "phase2_summary": summary,
                        "total": summary.get("total_tests", 0),
                    }
                    all_logs.append(failed_entry)
                    progress.log("END", sample=sample["sample_id"],
                                 lang=sample.get("language", "unknown"),
                                 status="error", error=error[:120], total_elapsed="unknown")

        write_json(log_file, {
            "execution_mode": "parallel",
            "timestamp": datetime.now().isoformat(),
            "total_samples": len(samples),
            "logs": all_logs
        })

        results = all_logs

    elapsed = time.time() - start_time
    successful = sum(1 for r in results if r.get("status") == "success")

    # Aggregate phase2 stats across all samples
    agg = {
        "total_tests": 0, "executed": 0, "evidence_collected": 0,
        "full_evidence_collected": 0, "trace_collected": 0, "coverage_collected": 0,
        "executor_failures": 0, "environment_failures": 0,
        "candidate_observable_failures": 0, "timeouts": 0, "oom": 0,
    }
    status_counts = {}
    agg_llm_by_type = {}
    for r in results:
        ps = r.get("phase2_summary") or {}
        for status, count in ps.get("status_counts", {}).items():
            status_counts[status] = status_counts.get(status, 0) + count
        for k in agg:
            agg[k] += ps.get(k, 0)
        for k, v in (r.get("llm_calls_by_type") or {}).items():
            agg_llm_by_type[k] = agg_llm_by_type.get(k, 0) + v

    slowest = sorted(
        [(r.get("total_elapsed", 0), r.get("sample_id", "?")) for r in results if r.get("status") == "success"],
        reverse=True
    )[:5]
    most_llm = sorted(
        [(r.get("llm_calls", 0), r.get("sample_id", "?")) for r in results if r.get("status") == "success"],
        reverse=True
    )[:5]

    t = agg["total_tests"]
    summary_lines = [
        f"Total samples: {len(results)}  Success: {successful}  Error: {len(results)-successful}",
        f"Total elapsed: {elapsed:.1f}s  Avg per sample: {elapsed/max(len(results),1):.1f}s",
        f"Total tests: {t}",
        f"  executed:            {agg['executed']}/{t}",
        f"  evidence_collected:  {agg['evidence_collected']}/{t}",
        f"  full_evidence:       {agg['full_evidence_collected']}/{t}  (requires trace/coverage)",
        f"  trace_collected:     {agg['trace_collected']}/{t}",
        f"  coverage_collected:  {agg['coverage_collected']}/{t}",
        f"  executor_failures:   {agg['executor_failures']}",
        f"  environment_failures:{agg['environment_failures']}",
        f"  candidate_errors:    {agg['candidate_observable_failures']}",
        f"  timeouts:            {agg['timeouts']}",
        f"  oom:                 {agg['oom']}",
    ]
    health = phase2_health({**agg, "total_tests": t, "status_counts": status_counts, "failed_samples": len(samples) - successful})
    summary_lines.extend(health["lines"])
    if slowest:
        summary_lines.append("Slowest: " + "  ".join(f"{s} ({e}s)" for e, s in slowest))
    if most_llm:
        summary_lines.append("Most LLM calls: " + "  ".join(f"{s} ({c} calls)" for c, s in most_llm))
    progress.summary(summary_lines)

    print("\n" + "="*80)
    print(f"Execution Complete ({mode})")
    print(f"  Samples:   {successful}/{len(results)} succeeded")
    print(f"  Time:      {elapsed:.1f}s")
    print(f"\n  Test-level stats (across all samples):")
    print(f"    executed:           {agg['executed']}/{t}")
    print(f"    evidence:           {agg['evidence_collected']}/{t}")
    print(f"    full_evidence:      {agg['full_evidence_collected']}/{t}  ← trace/coverage required")
    print(f"    trace_collected:    {agg['trace_collected']}/{t}")
    print(f"    coverage_collected: {agg['coverage_collected']}/{t}")
    print(f"    executor_failures:  {agg['executor_failures']}")
    print(f"    env_failures:       {agg['environment_failures']}")
    print(f"    candidate_errors:   {agg['candidate_observable_failures']}")
    print(f"    timeouts:           {agg['timeouts']}")
    print(f"    oom:                {agg['oom']}")
    if agg_llm_by_type:
        total_llm = sum(agg_llm_by_type.values())
        print(f"\n  LLM calls by type (total={total_llm}):")
        for ctype, count in sorted(agg_llm_by_type.items(), key=lambda x: -x[1]):
            print(f"    {ctype:<35} {count}")
    print()
    for line in health["lines"]:
        # Only a lost sample is flagged. The owned-failure rates are reported
        # without a verdict: what share is acceptable is our call, not the code's.
        print(("  ⚠️  " if line.startswith("INCOMPLETE RUN") else "     ") + line)
    print(f"\n  Progress log: {progress.log_path}")
    print("="*80)
