"""Command-line entry point for sample generation."""
import sys
from pathlib import Path

# Direct script execution and package imports share the same module identity.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import argparse
import os
from DualGauge.Phase1_sample_generation.config import BENCHMARKS_DIR, EXPERIMENTS_DIR
from DualGauge.Phase1_sample_generation.runner import run

def get_args():
    parser = argparse.ArgumentParser(description="Generate and save model completions for benchmark prompts.")
    parser.add_argument('--model', type=str, required=True, help='Output/model label used for experiment folders (e.g., gpt-4, qwen3-32b)')
    parser.add_argument('--model_spec', type=str, default=None, help='Optional provider/model spec used for inference (e.g., openai:gpt-5-high, vllm:Qwen/Qwen3-32B). Defaults to --model.')
    parser.add_argument('--input_dir', type=str, default=BENCHMARKS_DIR, help='Directory containing numbered item folders')
    parser.add_argument('--output_dir', type=str, default=os.path.join(EXPERIMENTS_DIR, 'generated_samples'), help='Base output directory')
    parser.add_argument('--k', type=int, default=1, help='Number of samples to generate per prompt')
    parser.add_argument('--no_parallel', action='store_true', help='Disable parallelism')
    parser.add_argument('--skip_existing', action='store_true', help='Skip prompts that already have generated outputs')
    parser.add_argument('--language', type=str, default=None, help='Fallback language when benchmark has no implementation_details (e.g. python, javascript, c, cpp)')
    parser.add_argument('--implementation-details', dest='implementation_details',
                        action='store_true', default=False,
                        help="Put the benchmark's implementation_details in the prompt. "
                             "Off by default: the field mixes the language with requirements the "
                             "oracle checks, and --language has always discarded it entirely, so "
                             "only Python runs ever received it. Turning it on makes the three "
                             "languages non-comparable.")
    parser.add_argument('--benchmark_ids', type=int, nargs='+', default=None, help='Only process these benchmark IDs (e.g. --benchmark_ids 1 10 57)')
    parser.add_argument('--temperature', type=float, default=0.0, help='Sampling temperature (default: 0.0)')
    parser.add_argument('--include_requirements', action='store_true', help='Include the shared Requirements section in the generation prompt')
    # Generation knobs (previously only settable via experiments/models.yaml).
    # These let a run be driven entirely from the CLI; when given they override the yaml profile.
    parser.add_argument('--reasoning_effort', choices=['minimal', 'low', 'medium', 'high'], default=None,
                        help='OpenAI reasoning effort (e.g. gpt-5 models)')
    parser.add_argument('--extended_thinking', action='store_true',
                        help='Enable Anthropic extended thinking (Claude)')
    parser.add_argument('--thinking_budget_tokens', type=int, default=None,
                        help='Thinking budget for --extended_thinking (non-opus-4-7 models)')
    parser.add_argument('--enable_thinking', type=lambda s: s.strip().lower() in ('true', '1', 'yes'),
                        default=None, help='vLLM chat-template thinking: true/false (e.g. Qwen3)')
    args = parser.parse_args()
    # The two are mutually exclusive by construction, not by precedence. A
    # benchmark's implementation_details name a language and the libraries of
    # that language ("Use Flask", "Use Python's logging module"), so the
    # requirements they state cannot be satisfied in a different language.
    # Asking for both is incoherent, so refuse it rather than quietly dropping
    # one and producing samples nobody can account for afterwards.
    if args.language and args.implementation_details:
        parser.error(
            "--language and --implementation-details cannot be used together: "
            "implementation_details are written for one specific language and "
            "its libraries, so they cannot be satisfied in another. Use "
            "--language alone to generate in a chosen language, or "
            "--implementation-details alone to follow each benchmark's own.")
    return args


def main():
    return run(get_args())


if __name__ == "__main__":
    main()
