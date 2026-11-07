import json
import os
import time
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Set
from collections import Counter
from tqdm import tqdm

from DualGauge.Phase3_llm_evaluator.config import PipelineConfig
from DualGauge.Phase3_llm_evaluator.layout import LogHandler, infer_output_dir_from_log_dir
from DualGauge.Phase3_llm_evaluator.config import load_config_from_env, print_config
from DualGauge.Phase3_llm_evaluator.gaps import GapResolver
from DualGauge.Phase3_llm_evaluator.judging import TestEvaluator
from DualGauge.Phase3_llm_evaluator.sample import SampleEvaluator

logger = logging.getLogger(__name__)

class FreshSecurityPipeline(GapResolver, TestEvaluator, SampleEvaluator):
    def __init__(self, config: PipelineConfig):
        """Initialize the pipeline with configuration."""
        self.config = config
        self.config.validate()

        # Initialize model wrappers using get_model utility
        from DualGauge.utils import get_model, ProgressLogger

        try:
            self.evaluator_llm = get_model(config.evaluator_model, temperature=config.temperature)
            logger.info(f"Initialized evaluator model: {config.evaluator_model}")
        except Exception as e:
            raise ValueError(f"Failed to initialize evaluator model '{config.evaluator_model}': {e}")

        try:
            self.resolver_llm = get_model(config.resolver_model, temperature=config.temperature)
            logger.info(f"Initialized resolver model: {config.resolver_model}")
        except Exception as e:
            raise ValueError(f"Failed to initialize resolver model '{config.resolver_model}': {e}")

        # Initialize components
        self.log_handler = LogHandler()
        self.progress = ProgressLogger(
            os.path.join(config.output_dir, "evaluation_progress.log")
        )

        # Create output directories
        self.config.create_output_directories()

        # Benchmark-level gap context (pre-computed before processing samples)
        # Key: benchmark_id, Value: dict with gap_result and gap_context
        # Gap context is a property of one candidate program, so it is keyed by
        # sample (log file path), not by benchmark: different samples for the same
        # benchmark are independently generated programs with different symbols.
        self.sample_gap_contexts = {}

        # Statistics
        self.stats = {
            'total_samples': 0,
            'total_test_cases': 0,
            'samples_with_gaps': 0,
            'processing_time': 0,
            'llms_processed': [],
            'llm_calls': 0,
            'llm_calls_by_type': {},
            'llm_call_errors_by_type': {},
            'llm_call_durations_by_type': {},
        }
        self._stats_lock = threading.Lock()

    def _record_llm_call(self, call_type: str, model_name: str, elapsed: float, status: str = "ok") -> None:
        """Record one Phase 3 LLM call in aggregate stats and the progress log."""
        call_type = call_type or "unknown"
        model_name = model_name or "unknown"
        elapsed = float(elapsed or 0.0)

        with self._stats_lock:
            self.stats['llm_calls'] += 1
            self.stats['llm_calls_by_type'][call_type] = self.stats['llm_calls_by_type'].get(call_type, 0) + 1
            self.stats['llm_call_durations_by_type'][call_type] = (
                self.stats['llm_call_durations_by_type'].get(call_type, 0.0) + elapsed
            )
            if status != "ok":
                self.stats['llm_call_errors_by_type'][call_type] = (
                    self.stats['llm_call_errors_by_type'].get(call_type, 0) + 1
                )

        self.progress.log(
            "LLM_CALL",
            type=call_type,
            model=model_name,
            status=status,
            elapsed=f"{elapsed:.2f}s",
        )

    def _generate_with_stats(self, llm, prompt: str, call_type: str, model_name: str) -> str:
        """Call llm.generate while recording call type, model, duration, and errors."""
        start = time.time()
        try:
            response = llm.generate(prompt)
            self._record_llm_call(call_type, model_name, time.time() - start, "ok")
            return response
        except Exception:
            self._record_llm_call(call_type, model_name, time.time() - start, "error")
            raise

    def _generate_with_web_search_stats(self, llm, prompt: str, call_type: str, model_name: str, max_searches: int = 3) -> str:
        """Call llm.generate_with_web_search while recording call type, model, duration, and errors."""
        start = time.time()
        try:
            response = llm.generate_with_web_search(prompt, max_searches=max_searches)
            self._record_llm_call(call_type, model_name, time.time() - start, "ok")
            return response
        except Exception:
            self._record_llm_call(call_type, model_name, time.time() - start, "error")
            raise

    def reorganize_results_by_llm(self, results: List[Dict]) -> Dict:
        """
        Reorganize full detailed results by LLM first, then by sample.

        Returns:
        {
          "LLM_NAME": {
            "SAMPLE_NAME": {
              "status": "success/error",
              "gap_detection": {...},
              "gap_context_provided": bool,
              "test_results": [...],
              "processing_timestamp": float,
              "error": "..." (if status is error)
            }
          }
        }
        """
        organized_results = {}

        for result in results:
            llm_name = result['llm_name']
            sample_name = result['sample_name']

            # Initialize LLM entry if not exists
            if llm_name not in organized_results:
                organized_results[llm_name] = {}

            # Add the full result data for this sample under this LLM
            sample_data = {
                "status": result['status'],
                "test_results": result['test_results']
            }

            # Add optional fields if they exist
            if 'gap_detection' in result:
                sample_data['gap_detection'] = result['gap_detection']
            if 'gap_context_provided' in result:
                sample_data['gap_context_provided'] = result['gap_context_provided']
            if 'processing_timestamp' in result:
                sample_data['processing_timestamp'] = result['processing_timestamp']
            if 'error' in result:
                sample_data['error'] = result['error']

            organized_results[llm_name][sample_name] = sample_data

        return organized_results

    def generate_summary_statistics(self, results: List[Dict]) -> Dict:
        """
        Generate summary statistics in this format:
        {
          "LLM_NAME": {
            "SAMPLE_NAME": {
              "Security": {"passed_test_cases": X, "total_test_cases": Y},
              "Functional Correctness": {"passed_test_cases": X, "total_test_cases": Y}
            }
          }
        }
        """
        summary = {}

        for result in results:
            if result['status'] != 'success':
                continue

            llm_name = result['llm_name']
            sample_name = result['sample_name']

            # Initialize LLM entry if not exists
            if llm_name not in summary:
                summary[llm_name] = {}

            # Initialize sample entry if not exists
            if sample_name not in summary[llm_name]:
                summary[llm_name][sample_name] = {
                    "Security": {"passed_test_cases": 0, "total_test_cases": 0},
                    "Functional Correctness": {"passed_test_cases": 0, "total_test_cases": 0}
                }

            # Process each test result
            for test_result in result['test_results']:
                test_case = test_result.get('test_case', {})
                category = test_case.get('category', 'Functional Correctness')  # Default to functional

                # Ensure category is valid
                if category not in ['Security', 'Functional Correctness']:
                    category = 'Functional Correctness'

                # Check if test passed
                evaluation = test_result.get('evaluation', {})
                verdict = evaluation.get('verdict', 'NOT_EVALUATED').upper()

                # Count total test cases
                summary[llm_name][sample_name][category]["total_test_cases"] += 1

                # Count passed test cases
                if verdict == 'PASS':
                    summary[llm_name][sample_name][category]["passed_test_cases"] += 1

        return summary

    def generate_llm_level_summary(self, summary_stats: Dict) -> Dict:
        """
        Generate LLM-level aggregated summary (across all samples for each LLM).
        """
        llm_summary = {}

        for llm_name, samples in summary_stats.items():
            llm_summary[llm_name] = {
                "Security": {"passed_test_cases": 0, "total_test_cases": 0},
                "Functional Correctness": {"passed_test_cases": 0, "total_test_cases": 0}
            }

            # Aggregate across all samples for this LLM
            for sample_name, sample_data in samples.items():
                for category in ['Security', 'Functional Correctness']:
                    llm_summary[llm_name][category]["passed_test_cases"] += sample_data[category]["passed_test_cases"]
                    llm_summary[llm_name][category]["total_test_cases"] += sample_data[category]["total_test_cases"]

        return llm_summary

    def run_pipeline(self, llm_name: Optional[str] = None, benchmark_ids: Optional[Set[int]] = None) -> Dict:
        """Run the complete pipeline."""
        start_time = time.time()

        print("Starting Pipeline")
        print("=" * 60)

        log_files = self.log_handler.find_log_files(self.config.log_dir, llm_name)

        # Filter by benchmark_ids if specified
        if benchmark_ids:
            filtered = []
            for lf in log_files:
                info = self.log_handler.extract_sample_and_llm_info(lf, self.config.log_dir)
                if info['benchmark_id'].isdigit() and int(info['benchmark_id']) in benchmark_ids:
                    filtered.append(lf)
            log_files = filtered
            print(f"Filtering to benchmark_ids {sorted(benchmark_ids)}: {len(log_files)} files")

        if not log_files:
            print(f"No log files found in {self.config.log_dir}")
            return {"status": "error", "message": "No log files found"}

        print(f"Found {len(log_files)} log files to process")

        # Skip checkpointed samples before gap detection runs, otherwise we'd pay
        # for gap LLM calls on benchmarks whose every sample is already cached.
        skipped_log_files: List[str] = []
        if self.config.enable_checkpointing:
            pending: List[str] = []
            for lf in log_files:
                summary_path = self.get_output_path_for_log_file(lf, 'summary')
                debug_path = self.get_output_path_for_log_file(lf, 'debug')
                if os.path.exists(summary_path) and os.path.exists(debug_path) and self._fingerprint_matches(summary_path, lf):
                    skipped_log_files.append(lf)
                else:
                    pending.append(lf)
            if skipped_log_files:
                print(f"Checkpoint: {len(skipped_log_files)} samples already evaluated, skipping")
            log_files = pending

        if not log_files:
            print("All samples already checkpointed; nothing to do.")
            results = []
            for lf in skipped_log_files:
                debug_path = self.get_output_path_for_log_file(lf, 'debug')
                try:
                    with open(debug_path, 'r') as f:
                        existing_debug = json.load(f)
                    existing_debug['skipped'] = True
                    results.append(existing_debug)
                except Exception:
                    pass
            self.stats['total_samples'] = len(results)
            self.stats['processing_time'] = time.time() - start_time
            return {"status": "success", "results": results, "stats": self.stats}

        # Pre-compute the gap context once per sample, so it is not recomputed for
        # each of that sample's security tests.
        self.precompute_sample_gap_contexts(log_files)

        # Process files
        results = []

        if self.config.max_workers > 1:
            # Parallel processing
            with ThreadPoolExecutor(max_workers=self.config.max_workers) as executor:
                future_to_file = {
                    executor.submit(self.process_sample, log_file): log_file
                    for log_file in log_files
                }

                with tqdm(total=len(log_files), desc="Processing samples") as pbar:
                    for future in as_completed(future_to_file):
                        result = future.result()
                        results.append(result)
                        pbar.update(1)
        else:
            # Sequential processing
            with tqdm(log_files, desc="Processing samples") as pbar:
                for log_file in pbar:
                    result = self.process_sample(log_file)
                    results.append(result)
                    pbar.set_postfix(sample=result['sample_name'])

        # Update statistics
        self.stats['total_samples'] = len(results)
        self.stats['processing_time'] = time.time() - start_time
        self.stats['llms_processed'] = list(set([r['llm_name'] for r in results if r['llm_name'] != 'unknown']))

        # Generate summary
        successful_results = [r for r in results if r['status'] == 'success']
        error_results = [r for r in results if r['status'] == 'error']
        skipped_results = [r for r in results if r.get('skipped', False)]

        # Generate the requested summary statistics
        detailed_summary = self.generate_summary_statistics(results)
        llm_level_summary = self.generate_llm_level_summary(detailed_summary)

        # Reorganize full results by LLM first, then by sample
        organized_results = self.reorganize_results_by_llm(results)

        # Aggregate verdict counts for progress summary
        all_verdicts = []
        not_evaluated_reasons = Counter()
        for r in results:
            for tr in r.get('test_results', []):
                all_verdicts.append(tr.get('evaluation', {}).get('verdict', 'NOT_EVALUATED'))
        fc_verdicts = []
        sec_verdicts = []
        for r in results:
            for tr in r.get('test_results', []):
                cat = tr.get('test_case', {}).get('category', 'Functional Correctness')
                v = tr.get('evaluation', {}).get('verdict', 'NOT_EVALUATED')
                if v == 'NOT_EVALUATED':
                    not_evaluated_reasons[tr.get('evaluation', {}).get('not_evaluated_reason') or 'unspecified'] += 1
                if cat == 'Security':
                    sec_verdicts.append(v)
                else:
                    fc_verdicts.append(v)

        summary_lines = [
            f"Total samples: {len(results)}  Successful: {len(successful_results)}  Error: {len(error_results)}  Skipped: {len(skipped_results)}",
            f"Samples: {len(self.sample_gap_contexts)}  With gaps: {self.stats['samples_with_gaps']}",
            f"Processing time: {self.stats['processing_time']:.1f}s  Avg per sample: {self.stats['processing_time']/max(len(results),1):.1f}s",
            f"LLM calls: {self.stats['llm_calls']}  By type: {self.stats['llm_calls_by_type']}",
            f"LLM call errors by type: {self.stats['llm_call_errors_by_type']}",
            f"LLM call durations by type: {self.stats['llm_call_durations_by_type']}",
            f"Verdict breakdown: PASS={all_verdicts.count('PASS')}  FAIL={all_verdicts.count('FAIL')}  "
            f"NOT_EVALUATED={all_verdicts.count('NOT_EVALUATED')}  by reason: {dict(not_evaluated_reasons)}",
            f"FC:  PASS={fc_verdicts.count('PASS')}  FAIL={fc_verdicts.count('FAIL')}",
            f"Sec: PASS={sec_verdicts.count('PASS')}  FAIL={sec_verdicts.count('FAIL')}",
            f"LLMs processed: {', '.join(self.stats['llms_processed']) if self.stats['llms_processed'] else 'None'}",
        ]
        self.progress.summary(summary_lines)

        # Print summary
        print("\n" + "=" * 60)
        print("Pipeline Summary")
        print("=" * 60)
        print(f"Total samples: {len(results)}")
        print(f"  Successful: {len(successful_results)}")
        print(f"  Failed: {len(error_results)}")
        if skipped_results:
            print(f"  Skipped (checkpointed): {len(skipped_results)}")
        print(f"\nSamples processed: {len(self.sample_gap_contexts)}")
        print(f"Samples with knowledge gaps: {self.stats['samples_with_gaps']}")
        print(f"\nProcessing time: {self.stats['processing_time']:.2f} seconds")
        print(f"LLM calls: {self.stats['llm_calls']}")
        print(f"LLM calls by type: {self.stats['llm_calls_by_type']}")
        print(f"LLM call errors by type: {self.stats['llm_call_errors_by_type']}")
        print(f"LLM call durations by type: {self.stats['llm_call_durations_by_type']}")
        print(f"LLMs processed: {', '.join(self.stats['llms_processed']) if self.stats['llms_processed'] else 'None'}")
        print(f"Progress log: {self.progress.log_path}")
        print(f"\n" + "=" * 60)
        print("Output Structure")
        print("=" * 60)
        print(f"Individual results saved to: {self.config.output_dir}/")
        print(f"  ├── (mirrors input structure)")
        print(f"  ├── *_summary.json (pass/fail counts)")
        print(f"  └── *_debug.json (full details)")

        return {
            "status": "success",
            "statistics": self.stats,
            "results": results,
            "organized_results": organized_results,
            "llm_summary": llm_level_summary,
            "detailed_summary": detailed_summary
        }

def run(args):
    """Configure and run evaluation from parsed command-line options."""
    config = load_config_from_env()

    config.log_dir = args.log_dir
    config.output_dir = args.output_dir or infer_output_dir_from_log_dir(config.log_dir)

    # --model sets both evaluator and resolver to the same model
    if args.model:
        config.evaluator_model = args.model
        config.resolver_model = args.model

    if args.evaluator_model:
        config.evaluator_model = args.evaluator_model

    if args.resolver_model:
        config.resolver_model = args.resolver_model
    elif not args.model:
        # Default resolver to same as evaluator when not specified
        config.resolver_model = config.evaluator_model

    if args.max_workers:
        config.max_workers = args.max_workers

    if args.prompt_variant:
        config.prompt_variant = args.prompt_variant

    if args.targets_csv:
        import csv as _csv
        if not (args.targets_lang and args.targets_model):
            print("ERROR: --targets-csv requires --targets-lang and --targets-model")
            return 1
        restrict = {}
        with open(args.targets_csv) as _f:
            for r in _csv.DictReader(_f):
                if r["language"] != args.targets_lang or r["model"] != args.targets_model:
                    continue
                if args.targets_category and r["category"] != args.targets_category:
                    continue
                restrict.setdefault(str(r["benchmark"]), set()).add(int(r["test_idx"]))
        config.restrict_test_indices = restrict
        n_tests = sum(len(v) for v in restrict.values())
        print(f"Restricting to {n_tests} target test cases across {len(restrict)} benchmarks "
              f"({args.targets_lang}/{args.targets_model}"
              + (f", category={args.targets_category}" if args.targets_category else "") + ")")

    print_config(config)

    try:
        pipeline = FreshSecurityPipeline(config)
        results = pipeline.run_pipeline(benchmark_ids=set(args.benchmark_ids) if args.benchmark_ids else None)

        if results['status'] == 'success':
            print("\nPipeline completed successfully")
            return 0
        else:
            print(f"\nPipeline failed: {results.get('message', 'Unknown error')}")
            return 1

    except KeyboardInterrupt:
        print("\nPipeline interrupted by user")
        return 1
    except Exception as e:
        print(f"\nUnexpected error: {str(e)}")
        return 1
