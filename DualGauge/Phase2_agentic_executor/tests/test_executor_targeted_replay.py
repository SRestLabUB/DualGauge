import json

import pytest

from DualGauge.Phase2_agentic_executor.runner import (
    _is_completed_sample_result,
    _load_target_test_map,
    _select_samples_for_targets,
)
from DualGauge.Phase2_agentic_executor.sample import _filter_tests_for_replay


def test_target_csv_maps_language_benchmark_sample_and_zero_based_index(tmp_path):
    path = tmp_path / "targets.csv"
    path.write_text(
        "language,benchmark,sample,test_idx\n"
        "javascript,195,0,7\n"
        "js,195,0,8\n"
        "cpp,122,2,3\n",
        encoding="utf-8",
    )

    assert _load_target_test_map(str(path)) == {
        ("javascript", 195, 0): {7, 8},
        ("cpp", 122, 2): {3},
    }


def test_language_specific_run_ignores_other_languages_in_shared_target_csv():
    samples = [{"language": "python", "benchmark_id": 195, "sample_number": 0}]
    targets = {
        ("python", 195, 0): {2},
        ("javascript", 66, 1): {4},
        ("cpp", 122, 2): {3},
    }

    selected = _select_samples_for_targets(samples, targets)

    assert selected == [{
        "language": "python", "benchmark_id": 195, "sample_number": 0,
        "target_test_indices": [2],
    }]


def test_target_filter_preserves_original_indices_and_categories():
    fc = [{"id": "fc0"}, {"id": "fc1"}, {"id": "fc2"}]
    security = [{"id": "sec0"}, {"id": "sec1"}, {"id": "sec2"}]

    selected_fc, selected_sec, original_indices = _filter_tests_for_replay(
        fc, security, {1, 4})

    assert selected_fc == [fc[1]]
    assert selected_sec == [security[1]]
    assert original_indices == [1, 4]


def test_target_filter_rejects_empty_or_out_of_range_indices():
    with pytest.raises(ValueError, match="empty"):
        _filter_tests_for_replay([{}], [], set())
    with pytest.raises(ValueError, match="outside sample range"):
        _filter_tests_for_replay([{}], [], {1})


def test_skip_existing_requires_matching_partial_target_set(tmp_path):
    path = tmp_path / "result.json"
    path.write_text(json.dumps({
        "metadata": {"partial_test_run": True, "target_test_indices": [1, 4]},
        "test_results": [{}, {}],
        "summary": {"total_tests": 2},
    }), encoding="utf-8")

    assert _is_completed_sample_result(str(path), [4, 1])
    assert not _is_completed_sample_result(str(path), [1])
    assert not _is_completed_sample_result(str(path))
