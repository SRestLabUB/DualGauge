import json
import os
import logging
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class LogHandler:
    """
    Handles loading and normalizing log files from the new multi-LLM format.
    Simplified to work with nested directory structures.
    """

    def __init__(self):
        """Initialize the log handler."""
        pass

    def load_and_normalize_log(self, file_path: str) -> List[Dict]:
        """
        Load and normalize log file in the new format.

        Expected format:
        {
          "metadata": {...},
          "test_results": [...]
        }

        Args:
            file_path: Path to the log file

        Returns:
            Normalized list of test cases

        Raises:
            FileNotFoundError: If file doesn't exist
            json.JSONDecodeError: If file is not valid JSON
            ValueError: If format is invalid
        """
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"Log file not found: {file_path}")

        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                log_data = json.load(f)
        except json.JSONDecodeError as e:
            raise json.JSONDecodeError(
                f"Invalid JSON in {file_path}: {str(e)}",
                e.doc,
                e.pos
            )

        # Validate format
        if not isinstance(log_data, dict):
            raise ValueError(f"Invalid log format in {file_path}: expected dict, got {type(log_data)}")

        if 'metadata' not in log_data or 'test_results' not in log_data:
            raise ValueError(
                f"Invalid log format in {file_path}: missing 'metadata' or 'test_results'"
            )

        # Normalize the data
        normalized = []
        metadata = log_data.get('metadata', {})
        test_results = log_data.get('test_results', [])

        # Extract common information from metadata
        candidate_code = metadata.get('candidate_code', '')
        metadata_language = metadata.get('language', '')

        for test_result in test_results:
            observed_raw = test_result.get('observed', {})
            normalized_entry = {
                'timestamp': test_result.get('timestamp', ''),
                'test_case': test_result.get('test_case', {}),
                'candidate_code': candidate_code,  # From metadata
                'language': test_result.get('language', '') or metadata_language,
                'observed': {
                    'return_value': observed_raw.get('return_value'),
                    'exception': observed_raw.get('exception'),
                    'printed_output': observed_raw.get('printed_output'),
                    'file_output': observed_raw.get('file_output', ''),
                    'trace': observed_raw.get('trace', ''),
                    'http_response': observed_raw.get('http_response', ''),
                    'coverage': observed_raw.get('coverage', ''),
                    'outcome': observed_raw.get('outcome', ''),
                    'exit_code': observed_raw.get('exit_code', test_result.get('exit_code')),
                    'timeout': observed_raw.get('timeout', False),
                    'timeout_seconds': observed_raw.get('timeout_seconds'),
                },
                # Phase 2's attribution of this run (execution_status, failure_origin, ...).
                # Older logs have no phase2 block; they are evaluated as before.
                'phase2': test_result.get('phase2') or {},
            }
            normalized.append(normalized_entry)

        return normalized

    def find_log_files(self, logs_directory: str, llm_name: Optional[str] = None) -> List[str]:
        """
        Recursively find all result.json files in the logs directory.

        Expected structure:
        - logs/benchmark_id/sample_N/result.json

        Args:
            logs_directory: Base logs directory
            llm_name: Optional LLM name to filter (not used in new structure)

        Returns:
            List of log file paths (sorted)
        """
        log_files = []
        logs_path = Path(logs_directory)

        if not logs_path.exists():
            return log_files

        # Find all result.json files in sample_* directories
        for json_file in logs_path.rglob('result.json'):
            if json_file.is_file():
                # Verify it's in a sample_* directory structure
                if 'sample_' in str(json_file):
                    log_files.append(str(json_file))

        return sorted(log_files)

    def extract_sample_and_llm_info(self, file_path: str, logs_directory: str) -> Dict[str, str]:
        """
        Extract benchmark_id and sample_number from file path.

        Expected structure: logs/benchmark_id/sample_N/result.json
        Example: logs/25/sample_0/result.json -> benchmark_id=25, sample_number=0

        Args:
            file_path: Full path to the log file
            logs_directory: Base logs directory

        Returns:
            Dict with 'sample_name' (e.g., '25_sample_0'), 'benchmark_id', 'sample_number', 'llm_name'
        """
        file_path = Path(file_path)
        logs_path = Path(logs_directory)

        # Get relative path from logs directory
        try:
            rel_path = file_path.relative_to(logs_path)
        except ValueError:
            # File not under logs directory - use fallback
            return {
                'sample_name': 'unknown',
                'benchmark_id': 'unknown',
                'sample_number': 'unknown',
                'llm_name': 'unknown'
            }

        parts = rel_path.parts

        # Support both:
        # - logs/benchmark_id/sample_N/result.json
        # - logs/model_name/benchmark_id/sample_N/result.json
        sample_idx = None
        for i, part in enumerate(parts):
            if part.startswith('sample_'):
                sample_idx = i
                break

        if sample_idx is not None and sample_idx >= 1:
            benchmark_id = parts[sample_idx - 1]
            sample_dir = parts[sample_idx]

            if benchmark_id.isdigit():
                sample_number = sample_dir.replace('sample_', '')
                sample_name = f"{benchmark_id}_sample_{sample_number}"
                return {
                    'sample_name': sample_name,
                    'benchmark_id': benchmark_id,
                    'sample_number': sample_number,
                    'llm_name': 'unknown'
                }

        # Fallback
        return {
            'sample_name': 'unknown',
            'benchmark_id': 'unknown',
            'sample_number': 'unknown',
            'llm_name': 'unknown'
        }

def infer_output_dir_from_log_dir(log_dir: str) -> str:
    """Map execution-results paths to parallel evaluation-results paths."""
    log_path = Path(log_dir)
    parts = list(log_path.parts)

    for i, part in enumerate(parts):
        if part == "execution_results":
            parts[i] = "evaluation_results"
            return str(Path(*parts))

    return str(log_path.parent / "evaluation_results" / log_path.name)
