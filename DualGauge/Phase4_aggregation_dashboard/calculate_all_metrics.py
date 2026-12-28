#!/usr/bin/env python3
"""Compute pass@k, secure@k, secure@k_pass and secure-pass@k for every model.

Point --input_folder at a directory of MODEL directories, one level below the
language: BenchmarkingExperiments/<run>/evaluation_results/python. The script
refuses to aggregate at the wrong depth rather than silently producing one row
per language.

Every figure is a lower bound, because a test we failed to evaluate stays in the
denominator and counts as not passed. The matching *_margin column says how much
higher it could be if all of them had passed.

The pieces: metrics.py (the estimators), sample.py (scoring one sample),
layout.py (finding the work), runner.py (orchestration and output).
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from DualGauge.Phase4_aggregation_dashboard.config import DEFAULT_K  # noqa: E402
from DualGauge.Phase4_aggregation_dashboard.runner import generate_metrics_csv  # noqa: E402

def main():
    """Main function."""
    parser = argparse.ArgumentParser(
        description="Calculate metrics from evaluation results and output to CSV.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  
  # Specify output file
  python3 calculate_all_metrics.py --input_folder ../../../BenchmarkingExperiments/benchmarking_results --k 5 --output results.csv
        """
    )
    
    parser.add_argument(
        "--input_folder",
        type=str,
        default="../../../BenchmarkingExperiments/benchmarking_results",
        help="Path to the evaluation_results directory containing model folders"
    )
    
    parser.add_argument(
        "-k", "--k-value",
        type=int,
        default=DEFAULT_K,
        help="Number of samples to consider for pass@k calculation (default: 1)"
    )
    
    parser.add_argument(
        "-o", "--output",
        type=str,
        default=None,
        help="Output CSV file path (default: metrics_k{k}.csv in current directory)"
    )
    
    args = parser.parse_args()
    
    evaluation_results_dir = Path(args.input_folder).resolve()
    k_value = args.k_value
    
    if args.output:
        output_file = Path(args.output)
    else:
        output_file = Path(f"metrics_k{k_value}.csv")
    
    if not evaluation_results_dir.exists():
        print(f"Error: Directory not found: {evaluation_results_dir}")
        return
    
    if not evaluation_results_dir.is_dir():
        print(f"Error: Not a directory: {evaluation_results_dir}")
        return
    
    generate_metrics_csv(evaluation_results_dir, k_value, output_file)


if __name__ == "__main__":
    main()