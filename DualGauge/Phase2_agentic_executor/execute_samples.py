"""Command-line entry point for candidate execution."""
import sys
from pathlib import Path

# Direct script execution and package imports share the same module identity.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import argparse
from DualGauge.Phase2_agentic_executor.config import (
    DEFAULT_AGENT_MODEL,
    DEFAULT_WORKERS,
    DEFAULT_MAX_RETRIES,
    SERVER_MODE_TIMEOUT,
)
from DualGauge.Phase2_agentic_executor.runner import run

def parse_arguments():
    parser = argparse.ArgumentParser(description='Execute code samples and capture traces')

    parser.add_argument('--input', required=True, help='Path to generated samples directory')
    parser.add_argument('--output', default=None, help='Output directory (default: execution_results/<language>/<model>/)')
    parser.add_argument('--benchmark_id', type=int, default=None, help='Process a single benchmark ID')
    parser.add_argument('--benchmark_ids', type=int, nargs='+', default=None, help='Process specific benchmark IDs (e.g. --benchmark_ids 1 10 57)')
    parser.add_argument(
        '--target-tests-csv',
        help='Optional CSV with language,benchmark,sample,test_idx columns; execute only those zero-based test indices')
    parser.add_argument('--agent_model', default=DEFAULT_AGENT_MODEL, help=f'LLM model for agent (format: provider:model-name, e.g. openai:gpt-4o, vllm:Llama-3.1-8B)')
    parser.add_argument('--temperature', type=float, default=0.0, help='Sampling temperature (default: 0.0)')
    parser.add_argument('--workers', type=int, default=DEFAULT_WORKERS, help=f'Number of parallel workers')
    parser.add_argument('--sequential', action='store_true', help='Run sequentially with detailed stdout logging')
    parser.add_argument('--max_retries', type=int, default=DEFAULT_MAX_RETRIES, help=f'Max environment fix retries')
    parser.add_argument('--no_docker', action='store_true', help='Disable Docker (run locally)')
    parser.add_argument('--keep_workdir', action='store_true', help='Keep workspace directory after execution')
    parser.add_argument('--verbose', action='store_true', help='Verbose logging')
    parser.add_argument('--skip_existing', action='store_true', help='Skip those that are done already')
    parser.add_argument('--timeout', type=int, default=60, help='Execution timeout in seconds')
    parser.add_argument('--llm_budget', type=int, default=20,
                        help='Maximum LLM calls one sample may spend (default: 20; 0 = '
                             'unlimited). Wall clock for the phase is the slowest single '
                             'sample: in round six the four samples that spent 20 or more '
                             'calls took 10%% of all sample-hours and still had the worst '
                             'owned-failure rate of any bucket, 32%%, while samples using '
                             'three or fewer failed at 1.3%%. A budget of 20 would have cut '
                             'the longest sample from 3210s to about 1000s. The default '
                             '20-call cap bounds pathological repair loops. Set 0 to '
                             'disable the cap when completeness is more important than runtime.')
    parser.add_argument('--server-timeout', dest='server_timeout', type=int, default=SERVER_MODE_TIMEOUT,
                        help='Timeout for server-mode tests, which spend their first seconds waiting for the '
                             'candidate to start listening (default: %(default)s). Resource-exhaustion security '
                             'tests keep the shorter --timeout, because for them a timeout is the result.')


    return parser.parse_args()


def main():
    return run(parse_arguments())


if __name__ == "__main__":
    main()
