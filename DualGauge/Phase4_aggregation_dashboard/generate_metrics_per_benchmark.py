#!/usr/bin/env python3
"""
Script to generate metrics.json files for each benchmark directory.

This script:
1. Reads all summary.json files from evaluation_results/{benchmark_id}/*/summary.json
2. For each benchmark, groups samples by LLM
3. Calculates per-benchmark metrics for each LLM:
   - n: total number of samples
   - c: number of functionally correct samples
   - s: number of secure samples
   - sp: number of samples that are both functionally correct and secure
   - pass_at_k: pass@k for k=1,2,3,4,5
   - secure_pass_at_k: secure_pass@k for k=1,2,3,4,5
   - secure_at_k_pass: secure@k_pass for k=1,2,3,4,5
4. Stores metrics.json in each benchmark directory

Usage: python3 scripts/generate_metrics_per_benchmark.py -f BenchmarkingExperiments/benchmarking_results/claude-haiku-4-5
"""

import argparse
import json
from pathlib import Path
from collections import defaultdict


# These estimators are defined once, in metrics.py. Each of the three scripts
# in this directory used to carry its own copy, which is how secure@k_pass and
# secure-pass@k came to hold each other's arguments without anything noticing.
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
from DualGauge.Phase4_aggregation_dashboard.metrics import (  # noqa: E402
    calculate_at_k, pass_at_k, secure_at_k, secure_at_k_pass, secure_pass_at_k,
    calculate_model_metrics)
from DualGauge.Phase4_aggregation_dashboard.sample import process_summary_file  # noqa: E402
from DualGauge.Phase4_aggregation_dashboard.layout import looks_like_a_model_directory  # noqa: E402


def _model_data_for(scored_samples: list):
    """Fold one LLM's scored samples into the shared aggregator's input shape.

    One benchmark is one problem, so every list has length one. Eligibility is
    per sample and per category: a sample with no tests in a category leaves
    THAT category's denominator only, which is why the counts are tracked
    separately rather than reusing n for all four metrics.
    """
    n = n_func = n_sec = n_both = 0
    c = c_hi = s = s_hi = sp = sp_hi = 0
    c_both = c_both_hi = 0
    func_passed = func_total = func_ne = 0
    sec_passed = sec_total = sec_ne = 0
    for scored in scored_samples:
        has_func = scored["func_total"] > 0
        has_sec = scored["sec_total"] > 0
        n += 1
        n_func += has_func
        n_sec += has_sec
        n_both += has_func and has_sec
        c += scored["correct_lo"]; c_hi += scored["correct_hi"]
        s += scored["secure_lo"]; s_hi += scored["secure_hi"]
        sp += scored["both_lo"]; sp_hi += scored["both_hi"]
        if has_func and has_sec:
            c_both += scored["correct_lo"]; c_both_hi += scored["correct_hi"]
        func_passed += scored["func_passed"]; func_total += scored["func_total"]
        func_ne += scored["func_ne"]
        sec_passed += scored["sec_passed"]; sec_total += scored["sec_total"]
        sec_ne += scored["sec_ne"]
    return {
        "func_available": n_func > 0, "sec_available": n_sec > 0,
        "n_list": [n], "n_func_list": [n_func], "n_sec_list": [n_sec],
        "n_both_list": [n_both],
        "c_list": [c], "s_list": [s], "sp_list": [sp],
        "c_hi_list": [c_hi], "s_hi_list": [s_hi], "sp_hi_list": [sp_hi],
        "c_both_list": [c_both], "c_both_hi_list": [c_both_hi],
        "func_test_passed": func_passed, "func_test_total": func_total,
        "func_test_not_evaluated": func_ne,
        "sec_test_passed": sec_passed, "sec_test_total": sec_total,
        "sec_test_not_evaluated": sec_ne,
    }


def calculate_metrics_for_llm(scored_samples: list, k_values=[1, 2, 3, 4, 5]):
    """
    Calculate metrics for a single LLM based on its samples.

    Scoring and the @k estimators both come from the shared Phase 4 modules, so
    this script, the CSV runner and the dashboard export cannot disagree. A
    metric that is unavailable (no sample eligible for that category) is null
    rather than 0, and secure@k_pass is the bounded conditional ratio.

    Args:
        scored_samples: process_summary_file() results for one LLM
        k_values: List of k values to calculate pass@k metrics for

    Returns:
        Dictionary with n, c, s, sp, and pass@k metrics
    """
    data = _model_data_for(scored_samples)
    metrics = {
        "n": data["n_list"][0],
        "c": data["c_list"][0],
        "s": data["s_list"][0],
        "sp": data["sp_list"][0],
        # Per-category denominators, so a downstream aggregation over these
        # files does not have to re-read the summaries to get them right.
        "n_func": data["n_func_list"][0],
        "n_sec": data["n_sec_list"][0],
        "n_both": data["n_both_list"][0],
        "c_hi": data["c_hi_list"][0],
        "s_hi": data["s_hi_list"][0],
        "sp_hi": data["sp_hi_list"][0],
        "c_both": data["c_both_list"][0],
        "c_both_hi": data["c_both_hi_list"][0],
        # Raw test counts, so an aggregation over these files can report the
        # test-level percentages and the unevaluated share without re-reading
        # every summary.
        "func_test_passed": data["func_test_passed"],
        "func_test_total": data["func_test_total"],
        "func_test_not_evaluated": data["func_test_not_evaluated"],
        "sec_test_passed": data["sec_test_passed"],
        "sec_test_total": data["sec_test_total"],
        "sec_test_not_evaluated": data["sec_test_not_evaluated"],
        "pass_at_k": {},
        "secure_pass_at_k": {},
        "secure_at_k_pass": {}
    }

    for k in k_values:
        scored = calculate_model_metrics(data, k) or {}
        # secure@k_pass conditions on the CORRECT samples (c); secure-pass@k is
        # over all samples (n). These two were passed each other's argument.
        metrics["pass_at_k"][f"k{k}"] = scored.get("pass@k")
        metrics["secure_at_k_pass"][f"k{k}"] = scored.get("secure@k_pass")
        metrics["secure_pass_at_k"][f"k{k}"] = scored.get("secure_pass@k")

    return metrics


def process_benchmark_directory(benchmark_dir: Path):
    """
    Process a single benchmark directory and generate metrics.json.
    
    Args:
        benchmark_dir: Path to benchmark directory (e.g., evaluation_results/0/)
        
    Returns:
        Dictionary with metrics for each LLM, or None if no samples found
    """
    # Only a sample directory holds a summary; rglob used to accept a summary at
    # ANY depth, which is how a wrong --input_folder could collapse several
    # benchmarks into one problem and still report success.
    summary_files = list(benchmark_dir.glob("sample_*/summary.json"))

    if not summary_files:
        return None

    # Group samples by LLM
    llm_samples = defaultdict(list)

    for summary_file in sorted(summary_files):
        scored = process_summary_file(summary_file)
        if scored is None:
            continue

        llm_name = scored["llm_name"]
        if not llm_name:
            print(f"Warning: No llm_name found in {summary_file}")
            continue

        llm_samples[llm_name].append(scored)

    if not llm_samples:
        return None
    
    # Calculate metrics for each LLM
    metrics_data = {}
    
    for llm_name, samples in llm_samples.items():
        metrics = calculate_metrics_for_llm(samples)
        metrics_data[llm_name] = metrics
    
    return metrics_data


def generate_metrics_for_all_benchmarks(evaluation_results_dir: Path):
    """
    Generate metrics.json for all benchmark directories.
    
    Args:
        evaluation_results_dir: Path to evaluation_results directory
    """
    # Find all benchmark directories (direct subdirectories)
    benchmark_dirs = [d for d in evaluation_results_dir.iterdir() 
                     if d.is_dir() and not d.name.startswith('.')]
    
    if not benchmark_dirs:
        print(f"No benchmark directories found in {evaluation_results_dir}")
        return False

    # The input folder must be ONE model's results, whose children are numbered
    # benchmarks holding sample_* directories. Without this check, pointing at
    # the language or evaluation_results level silently treated every
    # descendant summary as part of one problem.
    if not looks_like_a_model_directory(evaluation_results_dir):
        print(f"Error: {evaluation_results_dir} does not look like a single model's results.")
        print(f"       Its children are {', '.join(d.name for d in sorted(benchmark_dirs)[:5])}, which are not")
        print(f"       numbered benchmark directories holding sample_* subdirectories.")
        print(f"       Point -f at one model, e.g. .../evaluation_results/python/gpt-4.1")
        return False

    print(f"Found {len(benchmark_dirs)} benchmark directories")
    
    processed_count = 0
    skipped_count = 0
    
    for benchmark_dir in sorted(benchmark_dirs):
        benchmark_id = benchmark_dir.name
        metrics_file = benchmark_dir / "metrics.json"
        
        print(f"\nProcessing benchmark {benchmark_id}...")
        
        # Process benchmark directory
        metrics_data = process_benchmark_directory(benchmark_dir)
        
        if not metrics_data:
            print(f"  ⚠️  No samples found, skipping {benchmark_id}")
            skipped_count += 1
            continue
        
        # Write metrics.json
        try:
            with open(metrics_file, 'w') as f:
                json.dump(metrics_data, f, indent=2)
            
            print(f"  ✅ Generated metrics.json for {benchmark_id}")
            print(f"     Found {len(metrics_data)} LLM(s): {', '.join(metrics_data.keys())}")
            
            # Print summary for each LLM
            for llm_name, metrics in metrics_data.items():
                print(f"     - {llm_name}: n={metrics['n']}, c={metrics['c']}, s={metrics['s']}, sp={metrics['sp']}")
            
            processed_count += 1
            
        except Exception as e:
            print(f"  ❌ Error writing metrics.json for {benchmark_id}: {e}")
            skipped_count += 1
    
    print(f"\n{'='*80}")
    print(f"Summary:")
    print(f"  ✅ Processed: {processed_count} benchmarks")
    print(f"  ⚠️  Skipped: {skipped_count} benchmarks")
    print(f"{'='*80}")
    return True


def main():
    """Main function to generate metrics for all benchmarks."""
    parser = argparse.ArgumentParser(
        description="Generate metrics.json files for each benchmark directory.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Use default evaluation_results directory
  python3 generate_metrics_per_benchmark.py
  
  # Use custom directory
  python3 generate_metrics_per_benchmark.py --folder /path/to/evaluation_results
  python3 generate_metrics_per_benchmark.py -f ../../../BenchmarkingExperiments/benchmarking_results_2
        """
    )
    
    parser.add_argument(
        "-f", "--folder",
        type=str,
        help="Path to the evaluation results directory containing benchmark folders. "
             "Defaults to ../../../BenchmarkingExperiments/benchmarking_results relative to script location.",
        default=None
    )
    
    args = parser.parse_args()
    
    # Determine evaluation_results_dir
    if args.folder:
        evaluation_results_dir = Path(args.folder).resolve()
    else:
        # Use default path relative to script location
        script_dir = Path(__file__).parent
        evaluation_results_dir = script_dir.parent / "BenchmarkingExperiments" / "benchmarking_results"
    
    print(f"Generating metrics.json files for all benchmarks...")
    print(f"Evaluation results directory: {evaluation_results_dir}")
    
    if not evaluation_results_dir.exists():
        print(f"Error: evaluation_results directory not found at {evaluation_results_dir}")
        print(f"Please provide a valid directory path using --folder or -f option.")
        return
    
    # Do not claim success when the layout check or the directory scan refused.
    if not generate_metrics_for_all_benchmarks(evaluation_results_dir):
        _sys.exit(1)
    
    print(f"\n✅ Done! All metrics.json files have been generated.")


if __name__ == "__main__":
    main()

