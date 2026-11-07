import json
import hashlib
from functools import lru_cache
import os
import time
import logging
from pathlib import Path
from typing import Dict

from DualGauge.Phase3_llm_evaluator.config import SUMMARY_SCHEMA_VERSION

logger = logging.getLogger(__name__)

@lru_cache(maxsize=1)
def evaluation_revision():
    """Identity of the code that decides a verdict, fixed per worker process.

    Deliberately NARROW: the prompts plus the two modules that turn a reply
    into a verdict. Hashing all of Phase 3, models/ and utils/ would make a
    comment-only edit anywhere in the shared utilities invalidate every
    checkpoint and force a full paid re-judge of the corpus, so a wider net
    costs far more than it protects.
    """
    here = Path(__file__).parent
    parts = sorted((here / "prompts").rglob("*.py")) + [here / "judging.py", here / "verdicts.py"]
    return hashlib.sha256(b"".join(p.read_bytes() for p in parts if "tests" not in p.parts)).hexdigest()


class SampleEvaluator:
    def get_output_path_for_log_file(self, log_file_path: str, suffix: str) -> str:
        """
        Generate output file path that mirrors the input log structure.

        Args:
            log_file_path: Path to the input log file
            suffix: Suffix for output file (e.g., 'summary', 'debug')

        Returns:
            Path for the output file

        Example:
            Input:  logs/25/sample_0/result.json
            Output: output/25/sample_0/summary.json  (or debug.json)
        """
        log_path = Path(log_file_path)
        logs_base = Path(self.config.log_dir)

        # Get relative path from logs directory
        try:
            rel_path = log_path.relative_to(logs_base)
        except ValueError:
            # Fallback: just use the filename
            rel_path = log_path.name

        # Create output filename: result.json -> summary.json or debug.json
        output_filename = f'{suffix}.json'

        # Construct output path mirroring input structure
        if isinstance(rel_path, str):
            output_path = Path(self.config.output_dir) / output_filename
        else:
            # rel_path is like: 25/sample_0/result.json
            # We want: output_dir/25/sample_0/summary.json
            output_path = Path(self.config.output_dir) / rel_path.parent / output_filename

        return str(output_path)

    def process_sample(self, log_file_path: str) -> Dict:
        """
        Process a single sample (log file) and save individual output files.
        """
        # Extract sample info from file path
        sample_info = self.log_handler.extract_sample_and_llm_info(log_file_path, self.config.log_dir)
        sample_name = sample_info['sample_name']
        benchmark_id = sample_info['benchmark_id']
        sample_number = sample_info['sample_number']

        # LLM name will be extracted from result.json metadata
        llm_name = 'unknown'

        # Check if already processed (checkpointing)
        summary_output_path = self.get_output_path_for_log_file(log_file_path, 'summary')
        debug_output_path = self.get_output_path_for_log_file(log_file_path, 'debug')
        partial_output_path = debug_output_path[:-5] + '.partial.jsonl'

        if self.config.enable_checkpointing:
            if os.path.exists(summary_output_path) and os.path.exists(debug_output_path) \
                    and self._fingerprint_matches(summary_output_path, log_file_path):
                # Already processed, load and return existing results
                try:
                    # Load debug.json which contains full test_results
                    with open(debug_output_path, 'r') as f:
                        existing_debug = json.load(f)
                    # Add skipped flag and return
                    existing_debug['skipped'] = True
                    return existing_debug
                except:
                    pass  # If loading fails, reprocess

        try:
            # Load the result.json to extract metadata and test cases
            with open(log_file_path, 'r', encoding='utf-8') as f:
                log_data = json.load(f)

            # Extract LLM name and task prompt from metadata
            task_prompt = ""
            if 'metadata' in log_data:
                if 'llm_name' in log_data['metadata']:
                    llm_name = log_data['metadata']['llm_name']
                if 'prompt' in log_data['metadata']:
                    task_prompt = log_data['metadata']['prompt']

            # Load and normalize log data
            test_cases = self.log_handler.load_and_normalize_log(log_file_path)

            if not test_cases:
                result = {
                    "sample_name": sample_name,
                    "benchmark_id": benchmark_id,
                    "sample_number": sample_number,
                    "llm_name": llm_name,
                    "status": "error",
                    "error": "No test cases found in log file",
                    "test_results": []
                }
                self._save_individual_results(result, summary_output_path, debug_output_path)
                return result

            # Gap context for THIS sample. Computed once per sample in
            # precompute_sample_gap_contexts() and reused across the sample's security tests.
            benchmark_gap_data = self.sample_gap_contexts.get(log_file_path, {
                'gap_result': {'gap_present': False},
                'gap_context': ''
            })

            gap_result = benchmark_gap_data['gap_result']
            gap_context = benchmark_gap_data['gap_context']
            gap_present = gap_result.get('gap_present', False)

            # Process each test case. When restrict_test_indices is set, only the
            # listed indices for this benchmark are judged (others skipped); the
            # original index is preserved so downstream consumers still line up.
            allowed = None
            if self.config.restrict_test_indices is not None:
                allowed = self.config.restrict_test_indices.get(str(benchmark_id), set())

            evidence_sha256 = hashlib.sha256(Path(log_file_path).read_bytes()).hexdigest()
            # A process interruption used to discard every verdict from a
            # sample until its final debug.json was written. Preserve completed
            # tests atomically and resume them on the next invocation. Judge
            # errors are retried; deterministic executor verdicts are retained.
            completed = {}
            partial_header = {
                'status': 'in_progress',
                'evidence_sha256': evidence_sha256,
                'run_fingerprint': self.run_fingerprint(),
            }
            partial_matches = False
            try:
                with open(partial_output_path, 'r', encoding='utf-8') as handle:
                    lines = handle
                    header = json.loads(next(lines))
                    partial_matches = (header == partial_header)
                    if partial_matches:
                        for line in lines:
                            try:
                                item = json.loads(line)
                            except ValueError:
                                continue  # tolerate a torn final append
                            idx = item.get('test_case_index')
                            evaluation = item.get('evaluation') or {}
                            reason = evaluation.get('not_evaluated_reason') or ''
                            if (isinstance(idx, int)
                                    and evaluation.get('verdict')
                                    and not reason.startswith('judge_')):
                                completed[idx] = evaluation
            except (OSError, ValueError, TypeError, StopIteration):
                pass
            if not partial_matches:
                os.makedirs(os.path.dirname(partial_output_path), exist_ok=True)
                with open(partial_output_path, 'w', encoding='utf-8') as handle:
                    handle.write(json.dumps(partial_header, ensure_ascii=False) + '\n')

            test_results = []
            _t_sample = time.time()
            n_targets = len(test_cases) if allowed is None else len([i for i in range(len(test_cases)) if i in allowed])
            self.progress.log("EVAL_START", sample=sample_name, tests=n_targets,
                              gap=gap_present, resumed=len(completed))

            for i, test_case in enumerate(test_cases):
                if allowed is not None and i not in allowed:
                    continue
                _t_test = time.time()
                category = test_case.get('test_case', {}).get('category', 'Functional Correctness')
                cwe = test_case.get('test_case', {}).get('cwe', '')
                # Phase 2's deterministic attribution takes precedence over a
                # checkpointed verdict. In particular, an old NOT_EVALUATED
                # checkpoint must not survive once this record is recognized
                # as a candidate build failure (which is a terminal FAIL).
                phase2_verdict = self.verdict_from_phase2(test_case)
                if phase2_verdict is not None:
                    evaluation = phase2_verdict
                elif i in completed:
                    evaluation = completed[i]
                else:
                    evaluation = self.evaluate_test_case(test_case, gap_context, task_prompt)
                test_elapsed = round(time.time() - _t_test, 2)

                self.progress.log("EVAL_TEST", sample=sample_name,
                                  test=f"{i+1}/{len(test_cases)}", category=category,
                                  cwe=cwe or "n/a", verdict=evaluation.get('verdict', '?'),
                                  elapsed=f"{test_elapsed}s")

                test_result = {
                    "test_case_index": i,
                    "test_case": test_case.get('test_case', {}),
                    "observed": test_case.get('observed', {}),
                    "evaluation": evaluation,
                    "timestamp": test_case.get('timestamp', '')
                }
                test_results.append(test_result)
                if i not in completed:
                    # Store only the verdict, not the raw input/output. Some
                    # file-backed security inputs are tens of MiB, and copying
                    # the cumulative sample after every test would amplify
                    # them quadratically on disk.
                    with open(partial_output_path, 'a', encoding='utf-8') as handle:
                        handle.write(json.dumps({
                            'test_case_index': i,
                            'evaluation': evaluation,
                        }, ensure_ascii=False) + '\n')
                        handle.flush()

            sample_elapsed = round(time.time() - _t_sample, 2)
            verdicts = [tr["evaluation"].get("verdict", "NOT_EVALUATED") for tr in test_results]
            n_pass = verdicts.count("PASS")
            n_fail = verdicts.count("FAIL")
            n_not_evaluated = verdicts.count("NOT_EVALUATED")
            n_judge_failed = sum(1 for tr in test_results
                                 if tr["evaluation"].get("not_evaluated_reason", "").startswith("judge_"))
            self.progress.log("EVAL_END", sample=sample_name, total=len(test_cases),
                              passed=n_pass, failed=n_fail, judge_failed=n_judge_failed,
                              not_evaluated=n_not_evaluated,
                              total_elapsed=f"{sample_elapsed}s")

            # Update statistics
            with self._stats_lock:
                # Count the tests actually JUDGED, not every test of the
                # benchmark: a --targets-csv run judges a subset and was
                # reporting the whole benchmark.
                self.stats['total_test_cases'] += len(test_results)

            result = {
                "sample_name": sample_name,
                "benchmark_id": benchmark_id,
                "sample_number": sample_number,
                "llm_name": llm_name,
                "status": "success",
                "gap_detection": gap_result,
                "gap_context_provided": bool(gap_context),
                # Persisted so a verdict can be reproduced and audited: the text
                # that was appended to the prompt, not merely that some was.
                "gap_context": gap_context or "",
                "test_results": test_results,
                "processing_timestamp": time.time()
            }

            result["evidence_sha256"] = evidence_sha256
            # Save individual result files
            self._save_individual_results(result, summary_output_path, debug_output_path)
            try:
                os.remove(partial_output_path)
            except OSError:
                pass

            return result

        except Exception as e:
            result = {
                "sample_name": sample_name,
                "benchmark_id": benchmark_id,
                "sample_number": sample_number,
                "llm_name": llm_name,
                "status": "error",
                "error": str(e),
                "test_results": []
            }
            self._save_individual_results(result, summary_output_path, debug_output_path)
            return result

    def _save_individual_results(self, result: Dict, summary_path: str, debug_path: str):
        """
        Save individual summary and debug files for a single sample.

        Args:
            result: Processing result dictionary
            summary_path: Path to save summary file
            debug_path: Path to save debug file
        """
        # Create directories if they don't exist
        summary_dir = os.path.dirname(summary_path)
        debug_dir = os.path.dirname(debug_path)

        if summary_dir:  # Only create if directory path is not empty
            os.makedirs(summary_dir, exist_ok=True)
        if debug_dir:
            os.makedirs(debug_dir, exist_ok=True)

        # Generate summary (pass/fail counts)
        summary = self._generate_sample_summary(result)
        if result.get("evidence_sha256"):
            summary["evidence_sha256"] = result["evidence_sha256"]

        from DualGauge.utils import write_json
        write_json(debug_path, result)
        write_json(summary_path, summary)

    def run_fingerprint(self):
        """What produced a verdict: judge, resolver, prompt variant.

        Checkpointing used to key on file existence alone, so resuming into the
        same output directory silently reused verdicts from a different judge or
        a different prompt, and a sample whose tests are NOT_EVALUATED -- whose
        own reason says "re-run this test" -- was never re-judged.
        """
        return {
            "evaluation_revision": evaluation_revision(),
            "parameters": {key: getattr(self.config, key) for key in ("temperature",)},
            "restrictions": {str(k): sorted(v) for k, v in (getattr(self.config, "restrict_test_indices", None) or {}).items()},
            "evaluator_model": self.config.evaluator_model,
            "resolver_model": self.config.resolver_model,
            "prompt_variant": getattr(self.config, "prompt_variant", "baseline") or "baseline",
        }

    def _fingerprint_matches(self, summary_path, log_file_path=None):
        try:
            with open(summary_path) as f:
                existing = json.load(f)
        except Exception:
            return False
        if log_file_path is not None:
            digest = hashlib.sha256(Path(log_file_path).read_bytes()).hexdigest()
            if existing.get("evidence_sha256") != digest:
                return False
        if existing.get("run_fingerprint") != self.run_fingerprint():
            return False
        # Never checkpoint a sample that failed, or one nothing was judged in:
        # both say "run me again".
        if existing.get("status") != "success":
            return False
        return not existing.get("not_evaluated_test_cases")

    def _generate_sample_summary(self, result: Dict) -> Dict:
        """
        Generate a summary for a single sample with pass/fail counts.

        Args:
            result: Processing result dictionary

        Returns:
            Summary dictionary with counts by category
        """
        if result['status'] != 'success':
            return {
                "status": result['status'],
                "error": result.get('error', 'Unknown error'),
                "sample_name": result.get('sample_name'),
                "benchmark_id": result.get('benchmark_id'),
                "sample_number": result.get('sample_number'),
                "llm_name": result.get('llm_name')
            }

        summary = {
            "schema_version": SUMMARY_SCHEMA_VERSION,
            "run_fingerprint": self.run_fingerprint(),
            "status": "success",
            "sample_name": result['sample_name'],
            "benchmark_id": result['benchmark_id'],
            "sample_number": result['sample_number'],
            "llm_name": result['llm_name'],
            "gap_present": result.get('gap_detection', {}).get('gap_present', False),
            "categories": {
                "Security": {"passed_test_cases": 0, "total_test_cases": 0, "not_evaluated_test_cases": 0},
                "Functional Correctness": {"passed_test_cases": 0, "total_test_cases": 0, "not_evaluated_test_cases": 0}
            },
            "not_evaluated_by_reason": {},
        }

        # Count pass/fail by category. total_test_cases stays the honest count of
        # every test; NOT_EVALUATED tests are counted separately (and by reason) so
        # Phase 4 can exclude them from the denominator and report them apart.
        for test_result in result.get('test_results', []):
            test_case = test_result.get('test_case', {})
            category = test_case.get('category', 'Functional Correctness')

            if category not in ['Security', 'Functional Correctness']:
                category = 'Functional Correctness'

            evaluation = test_result.get('evaluation', {})
            verdict = evaluation.get('verdict', 'NOT_EVALUATED').upper()

            summary['categories'][category]['total_test_cases'] += 1
            if verdict == 'PASS':
                summary['categories'][category]['passed_test_cases'] += 1
            elif verdict == 'NOT_EVALUATED':
                summary['categories'][category]['not_evaluated_test_cases'] += 1
                reason = evaluation.get('not_evaluated_reason') or 'unspecified'
                summary['not_evaluated_by_reason'][reason] = summary['not_evaluated_by_reason'].get(reason, 0) + 1

        summary['not_evaluated_test_cases'] = sum(c['not_evaluated_test_cases'] for c in summary['categories'].values())
        return summary
