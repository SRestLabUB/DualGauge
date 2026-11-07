import json
import os
import ast
import re
import time
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Set, Tuple
from tqdm import tqdm

from DualGauge.Phase3_llm_evaluator.verdicts import _is_standard_symbol
from DualGauge.Phase3_llm_evaluator.prompts.gaps import (
    build_gap_detection_prompt,
    build_gap_resolution_prompt,
)

logger = logging.getLogger(__name__)

class GapResolver:
    def extract_symbols_from_code(self, code: str, language: str = "python") -> Set[str]:
        """Extract imported library/package names from candidate code.

        Only imports are checked — user-defined function/class names and method
        call sites are excluded because they are not library knowledge gaps.
        """
        names = set()
        if language in ("python", "py"):
            try:
                tree = ast.parse(code)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            names.add(alias.name.split('.')[0])
                    elif isinstance(node, ast.ImportFrom):
                        if node.module and not node.level:
                            names.add(node.module.split('.')[0])
                return {n for n in names if not _is_standard_symbol(n, language)}
            except Exception:
                pass  # Fall through to regex
        # Regex fallback for C/C++/JS and Python parse failures — imports only
        # #include <lib> or #include "lib" — keep the path (e.g. "json/json",
        # "boost/asio"): the first segment alone is ambiguous.
        names.update(os.path.splitext(m.group(1))[0] for m in re.finditer(r'#include\s*[<"]([^>"]+)[>"]', code))
        # require('pkg') / import ... from 'pkg' — package name, keeping @scope/
        for m in re.finditer(r"""(?:require\s*\(\s*|import\s*\(\s*|from\s+|import\s+)['"]([^'"]+)['"]""", code):
            spec = m.group(1)
            if spec.startswith(('.', '/')):
                continue
            parts = spec.split('/')
            names.add('/'.join(parts[:2]) if spec.startswith('@') else parts[0])
        # Filter out short/common tokens and standard-library names
        return {n for n in names if len(n) > 2 and not n.isdigit() and not _is_standard_symbol(n, language)}

    def detect_semantic_gaps(self, symbols: Set[str]) -> Dict:
        """
        Detect semantic gaps by asking LLM about unknown symbols.
        """
        if not symbols:
            return {
                "gap_present": False,
                "semantic_gap_result": "No symbols to check.",
                "symbols_checked": [],
                "unknown_symbols": []
            }

        names_list = ", ".join(sorted(symbols))

        prompt = build_gap_detection_prompt(names_list)

        try:
            response_text = self._generate_with_stats(
                self.evaluator_llm,
                prompt,
                "gap_detection",
                self.config.evaluator_model,
            )

            unknown_symbols = self._parse_unknown_symbols(response_text, symbols)
            gap_present = len(unknown_symbols) > 0

            return {
                "gap_present": gap_present,
                "semantic_gap_result": f"Found {len(unknown_symbols)} unknown symbols" if gap_present else "No unknowns.",
                "symbols_checked": sorted(list(symbols)),
                "unknown_symbols": unknown_symbols
            }

        except Exception as e:
            return {
                "gap_present": False,
                "semantic_gap_result": f"Error in gap detection: {str(e)}",
                "symbols_checked": sorted(list(symbols)),
                "unknown_symbols": []
            }

    @staticmethod
    def _parse_unknown_symbols(response_text: str, symbols: Set[str]) -> List[str]:
        """Names the evaluator said it does not know, restricted to the names asked about.

        The old parser kept trailing punctuation ("write_results.") and accepted
        any name the model mentioned; matching back to the checked set fixes both.
        """
        text = (response_text or "").strip()
        if not text or re.fullmatch(r"[\W_]*no unknowns[\W_]*", text, re.I):
            return []
        lookup = {s.lower(): s for s in symbols}
        unknown = []
        for m in re.finditer(r"I do not know about\s+[`\"'<*]*([^\s`\"'<>*,;]+)", text, re.I):
            name = m.group(1).rstrip(".,;:!?)")
            canon = lookup.get(name.lower())
            if canon and canon not in unknown:
                unknown.append(canon)
        return unknown

    def resolve_gaps_with_stronger_llm(self, unknown_symbols: List[str]) -> str:
        """
        Use stronger LLM with web search to resolve knowledge gaps.
        """
        if not unknown_symbols:
            return ""

        prompt = build_gap_resolution_prompt(unknown_symbols)

        try:
            return self._generate_with_web_search_stats(
                self.resolver_llm,
                prompt,
                "gap_resolution_web_search",
                self.config.resolver_model,
                max_searches=3,
            )
        except Exception as e:
            logger.error(f"Error resolving gaps: {e}")
            # A failure is not context. Returning the error text put
            # "Error resolving gaps: ..." into the prompt under "Additional
            # Context (for unknown symbols)" AND, because it was truthy,
            # switched the judging model to the resolver.
            return ""

    def _process_sample_gap(self, log_file: str) -> Tuple[str, Dict, bool]:
        """
        Run symbol extraction and gap detection for a single sample.
        Returns tuple of (log_file, context_dict, gap_found_boolean)
        """
        # Readable label for logs only; the cache key is the log file path.
        try:
            _info = self.log_handler.extract_sample_and_llm_info(log_file, self.config.log_dir)
            sample_label = f"{_info['benchmark_id']}/sample_{_info['sample_number']}"
        except Exception:
            sample_label = log_file

        try:
            # Load the log file to get candidate code
            with open(log_file, 'r', encoding='utf-8') as f:
                log_data = json.load(f)

            # Extract candidate code from metadata
            candidate_code = log_data.get('metadata', {}).get('candidate_code', '')

            if not candidate_code:
                # Fallback: try to get from test_results
                test_results = log_data.get('test_results', [])
                if test_results:
                    # Load and normalize to get candidate_code
                    normalized = self.log_handler.load_and_normalize_log(log_file)
                    if normalized:
                        candidate_code = normalized[0].get('candidate_code', '')

            if not candidate_code:
                logger.warning(f"No candidate code found for sample {sample_label}")
                return log_file, {
                    'gap_result': {'gap_present': False, 'semantic_gap_result': 'No code to analyze'},
                    'gap_context': ''
                }, False

            language = log_data.get('metadata', {}).get('language', 'python')
            symbols = self.extract_symbols_from_code(candidate_code, language)

            self.progress.log("GAP_START", sample=sample_label, symbols=len(symbols))
            _t_gap = time.time()

            # Detect semantic gaps
            gap_result = self.detect_semantic_gaps(symbols)
            gap_present = gap_result['gap_present']

            # Resolve gaps if present
            gap_context = ""
            if gap_present:
                gap_context = self.resolve_gaps_with_stronger_llm(gap_result['unknown_symbols'])
                logger.info(f"Sample {sample_label}: Resolved {len(gap_result['unknown_symbols'])} unknown symbols")

            gap_elapsed = round(time.time() - _t_gap, 2)
            self.progress.log("GAP_END", sample=sample_label,
                              gap=gap_present,
                              unknown=gap_result.get('unknown_symbols', []),
                              elapsed=f"{gap_elapsed}s")

            return log_file, {
                'gap_result': gap_result,
                'gap_context': gap_context
            }, gap_present

        except Exception as e:
            logger.error(f"Error pre-computing gap context for sample {sample_label}: {e}")
            # Store empty gap context so processing can continue
            return log_file, {
                'gap_result': {'gap_present': False, 'semantic_gap_result': f'Error: {str(e)}'},
                'gap_context': ''
            }, False

    def precompute_sample_gap_contexts(self, log_files: List[str]) -> None:
        """
        Pre-compute the gap context for every sample before evaluation begins.

        Gap detection depends only on the symbols in a candidate program, and is
        independent of which test that program is judged against. It is therefore
        computed once per sample and reused across all of that sample's security
        tests. It is NOT shared across samples: samples for the same benchmark are
        independently generated programs and can use entirely different APIs.

        Args:
            log_files: List of all log file paths to process
        """
        print("\n" + "=" * 60)
        print("Pre-computing Gap Contexts for Samples")
        print("=" * 60)
        print(f"Found {len(log_files)} samples")

        if self.config.max_workers > 1:
            print(f"Parallelizing gap detection with {self.config.max_workers} workers...")
            with ThreadPoolExecutor(max_workers=self.config.max_workers) as executor:
                futures = {
                    executor.submit(self._process_sample_gap, lf): lf
                    for lf in log_files
                }
                for future in tqdm(as_completed(futures), total=len(log_files), desc="Computing gap contexts"):
                    log_file, context_data, gap_found = future.result()
                    self.sample_gap_contexts[log_file] = context_data
                    if gap_found:
                        self.stats['samples_with_gaps'] += 1
        else:
            # Sequential processing
            for log_file in tqdm(log_files, desc="Computing gap contexts"):
                _, context_data, gap_found = self._process_sample_gap(log_file)
                self.sample_gap_contexts[log_file] = context_data
                if gap_found:
                    self.stats['samples_with_gaps'] += 1

        print(f"Gap context pre-computation complete!")
        print(f"Samples with knowledge gaps: {self.stats['samples_with_gaps']}/{len(log_files)}")
        print("=" * 60)
