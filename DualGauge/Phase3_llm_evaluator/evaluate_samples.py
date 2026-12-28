"""Command-line entry point for semantic evaluation."""
import sys
from pathlib import Path

# Direct script execution and package imports share the same module identity.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import argparse
import os
from DualGauge.config.constants import EXPERIMENTS_DIR
from DualGauge.Phase3_llm_evaluator.runner import run

def parse_arguments():
    """Parse command-line arguments."""
    default_log_dir = os.path.join(EXPERIMENTS_DIR, 'execution_results')

    parser = argparse.ArgumentParser(
        description='Run the LLM Security Benchmark Evaluation Pipeline',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s --log-dir BenchmarkingExperiments/execution_results/python/gpt-5-nano-v10
  %(prog)s --log-dir BenchmarkingExperiments/execution_results --model gpt-4o
  %(prog)s --evaluator-model gpt-4o --resolver-model claude-sonnet-4-6
        """
    )

    parser.add_argument(
        '--log-dir',
        type=str,
        default=default_log_dir,
        help='Path to the directory containing execution results (result.json files)'
    )

    parser.add_argument(
        '--output-dir',
        type=str,
        default=None,
        help='Path to the output directory for results (default: derived from --log-dir)'
    )

    parser.add_argument(
        '--model',
        type=str,
        default=None,
        help='Use a single model for both evaluation and resolution (e.g., gpt-4o, claude-sonnet-4-6)'
    )

    parser.add_argument(
        '--evaluator-model',
        type=str,
        default=None,
        help='LLM model for evaluation (default: gpt-6-luna)'
    )

    parser.add_argument(
        '--resolver-model',
        type=str,
        default=None,
        help='LLM model for gap resolution (default: same as evaluator-model)'
    )

    parser.add_argument(
        '--prompt-variant',
        type=str,
        default=None,
        choices=['baseline', 'no_trace', 'no_rubric', 'cot', 'auditor', 'terse'],
        help='Security-prompt strategy (rebuttal Exp 1). baseline = paper prompt (default); '
             'other values change only the security guidance/evidence.'
    )

    parser.add_argument(
        '--targets-csv',
        type=str,
        default=None,
        help='Restrict judging to the exact (benchmark,test_idx) rows in this CSV '
             '(rebuttal Exp 1). Requires --targets-lang and --targets-model to pick the rows '
             'for the cell being judged. Everything else runs like normal (incl. gap resolution).'
    )
    parser.add_argument('--targets-lang', type=str, default=None,
                        help='language column value to select rows from --targets-csv')
    parser.add_argument('--targets-model', type=str, default=None,
                        help='model column value to select rows from --targets-csv')
    parser.add_argument('--targets-category', type=str, default=None,
                        help='optional category filter for --targets-csv (e.g. Security)')

    parser.add_argument(
        '--max-workers',
        type=int,
        default=None,
        help='Number of parallel workers (default: 5)'
    )

    parser.add_argument(
        '--benchmark_ids',
        type=int,
        nargs='+',
        default=None,
        help='Only evaluate these benchmark IDs (e.g. --benchmark_ids 1 10 57)'
    )

    return parser.parse_args()


def main():
    return run(parse_arguments())


if __name__ == "__main__":
    sys.exit(main())
