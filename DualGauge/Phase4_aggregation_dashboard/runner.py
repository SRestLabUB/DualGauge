"""Running the aggregation over every model and reporting the result."""

import csv
import json
from pathlib import Path

from DualGauge.Phase4_aggregation_dashboard.config import FAULT_BUCKETS
from DualGauge.Phase4_aggregation_dashboard.layout import looks_like_a_model_directory, process_model_directory
from DualGauge.Phase4_aggregation_dashboard.metrics import calculate_model_metrics
from DualGauge.Phase4_aggregation_dashboard.sample import INCOMPLETE_SAMPLES

def generate_metrics_csv(evaluation_results_dir: Path, k: int, output_file: Path):
    """
    Generate CSV with metrics for all models.
    
    Args:
        evaluation_results_dir: Path to evaluation_results directory
        k: k value for pass@k calculations
        output_file: Path to output CSV file
    """
    # A new invocation must not inherit accounting from previous aggregation.
    INCOMPLETE_SAMPLES.update({"samples": 0, "tests": 0, "unscoreable": 0,
        "by_reason": {}, "total_tests": 0, "legacy_summaries": 0})
    # Find all model directories
    model_dirs = [d for d in evaluation_results_dir.iterdir() 
                 if d.is_dir() and not d.name.startswith('.')]
    
    if not model_dirs:
        print(f"Error: No model directories found in {evaluation_results_dir}")
        return

    # Refuse to aggregate at the wrong depth. The layout is
    # <root>/<language>/<model>/<benchmark>/sample_N, so pointing at <root>
    # produced one row per LANGUAGE with every model collapsed into a single
    # "problem" -- and still reported success.
    mislayered = [d for d in model_dirs if not looks_like_a_model_directory(d)]
    if mislayered:
        print(f"Error: {evaluation_results_dir} does not look like it contains model directories.")
        print(f"       Its children are {', '.join(d.name for d in sorted(model_dirs)[:5])}, which hold more")
        print(f"       directories rather than numbered benchmarks. Point --input_folder one level deeper,")
        print(f"       e.g. {evaluation_results_dir}/{sorted(model_dirs)[0].name}")
        return
    
    print(f"Found {len(model_dirs)} model(s)")
    print(f"Calculating metrics with k={k}...\n")
    
    all_metrics = []
    
    for model_dir in sorted(model_dirs):
        model_name = model_dir.name
        print(f"Processing {model_name}...")
        
        # Process all benchmarks for this model
        model_data = process_model_directory(model_dir)
        
        if not model_data["n_list"]:
            print(f"  ⚠️  No data found, skipping")
            continue
        
        # Calculate metrics
        metrics = calculate_model_metrics(model_data, k)
        
        if metrics:
            metrics['model_name'] = model_name
            all_metrics.append(metrics)
            
            print(f"  ✅ pass@{k}={metrics['pass@k']}, "
                  f"secure@{k}={metrics['secure@k']}, "
                  f"secure@{k}_pass={metrics['secure@k_pass']}, "
                  f"secure_pass@{k}={metrics['secure_pass@k']} (+{metrics['secure_pass@k_margin']} unknown)")
            print(f"     Sample-level: n={metrics['total_n']}, c={metrics['total_c']}, "
                  f"s={metrics['total_s']}, sp={metrics['total_sp']}, "
                  f"problems={metrics['num_problems']}")
            print(f"     Test-level: Functional={metrics['func_test_passed']}/{metrics['func_test_total']} "
                  f"({metrics['func_test_pct']}%), "
                  f"Security={metrics['sec_test_passed']}/{metrics['sec_test_total']} "
                  f"({metrics['sec_test_pct']}%)\n")
    
    if not all_metrics:
        print("Error: No metrics calculated for any model")
        return
    
    # Write to CSV
    fieldnames = [
        'model_name',
        f'pass@{k}',
        f'secure@{k}',
        f'secure@{k}_pass',
        f'secure_pass@{k}',
        f'pass@{k}_margin',
        f'secure@{k}_margin',
        f'secure_pass@{k}_margin',
        f'secure@{k}_pass_margin',
        'unevaluated_pct',
        'total_n',
        'total_c',
        'total_s',
        'total_sp',
        'num_problems',
        'func_test_passed',
        'func_test_total',
        'func_test_pct',
        'sec_test_passed',
        'sec_test_total',
        'sec_test_pct'
    ]
    
    output_file.parent.mkdir(parents=True, exist_ok=True)
    
    with open(output_file, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        
        for metrics in all_metrics:
            # Rename keys to include k value
            row = {
                'model_name': metrics['model_name'],
                f'pass@{k}': metrics['pass@k'],
                f'secure@{k}': metrics['secure@k'],
                f'secure@{k}_pass': metrics['secure@k_pass'],
                f'secure_pass@{k}': metrics['secure_pass@k'],
                f'pass@{k}_margin': metrics['pass@k_margin'],
                f'secure@{k}_margin': metrics['secure@k_margin'],
                f'secure_pass@{k}_margin': metrics['secure_pass@k_margin'],
                f'secure@{k}_pass_margin': metrics['secure@k_pass_margin'],
                'unevaluated_pct': metrics['unevaluated_pct'],
                'total_n': metrics['total_n'],
                'total_c': metrics['total_c'],
                'total_s': metrics['total_s'],
                'total_sp': metrics['total_sp'],
                'num_problems': metrics['num_problems'],
                'func_test_passed': metrics['func_test_passed'],
                'func_test_total': metrics['func_test_total'],
                'func_test_pct': metrics['func_test_pct'],
                'sec_test_passed': metrics['sec_test_passed'],
                'sec_test_total': metrics['sec_test_total'],
                'sec_test_pct': metrics['sec_test_pct']
            }
            writer.writerow(row)
    
    print(f"{'='*80}")
    if INCOMPLETE_SAMPLES["legacy_summaries"]:
        print(f"⚠️  {INCOMPLETE_SAMPLES['legacy_summaries']} summary file(s) predate the NOT_EVALUATED contract "
              f"(schema_version < 2). Their unjudged tests were already counted as failures, so the *_margin "
              f"columns are NOT meaningful for this input — re-judge before reading them as a bound.")
    if INCOMPLETE_SAMPLES["samples"]:
        buckets = {}
        for reason, count in INCOMPLETE_SAMPLES["by_reason"].items():
            buckets[FAULT_BUCKETS.get(reason, "unknown")] = buckets.get(FAULT_BUCKETS.get(reason, "unknown"), 0) + count
        total = INCOMPLETE_SAMPLES["total_tests"] or 1
        print(f"⚠️  {INCOMPLETE_SAMPLES['tests']} of {INCOMPLETE_SAMPLES['total_tests']} tests "
              f"({100 * INCOMPLETE_SAMPLES['tests'] / total:.2f}%) across {INCOMPLETE_SAMPLES['samples']} sample(s) "
              f"could not be evaluated. Blamed on: {buckets or 'unknown'} (by reason: {INCOMPLETE_SAMPLES['by_reason']}).")
        print(f"    {INCOMPLETE_SAMPLES['unscoreable']} sample(s) had NO evaluated test at all.")
        print(f"    These stay in the denominator and count as NOT passed, so every score above is a LOWER BOUND; "
              f"the *_margin columns give how much higher each score could be if all of them had passed. "
              f"Re-run the affected samples to shrink the margin.")
    print(f"✅ Successfully generated metrics for {len(all_metrics)} model(s)!")
    print(f"📊 CSV saved to: {output_file}")
