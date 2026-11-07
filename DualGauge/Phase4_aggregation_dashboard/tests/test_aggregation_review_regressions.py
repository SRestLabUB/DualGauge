"""Current review's metric and directory-layout counterexamples."""
import json

import pytest

from DualGauge.Phase4_aggregation_dashboard.metrics import calculate_model_metrics
from DualGauge.Phase4_aggregation_dashboard.layout import (
    looks_like_a_model_directory, process_model_directory)
from DualGauge.Phase4_aggregation_dashboard.sample import (
    INCOMPLETE_SAMPLES, process_summary_file)


def write_summary(path, func=(1, 1, 0), sec=(1, 1, 0), **extra):
    """A minimal schema-2 summary. Each category is (passed, total, unjudged)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = ("passed_test_cases", "total_test_cases", "not_evaluated_test_cases")
    body = {"schema_version": 2, "status": "success", "categories": {}}
    if func is not None:
        body["categories"]["Functional Correctness"] = dict(zip(keys, func))
    if sec is not None:
        body["categories"]["Security"] = dict(zip(keys, sec))
    body.update(extra)
    path.write_text(json.dumps(body))
    return path


def test_conditional_uncertainty_never_reports_negative_margin():
    data = dict(n_list=[2],c_list=[1],s_list=[1],sp_list=[1],c_hi_list=[2],s_hi_list=[1],sp_hi_list=[1],func_test_passed=1,func_test_total=2,sec_test_passed=1,sec_test_total=2)
    result = calculate_model_metrics(data,1)
    assert result['secure@k_pass'] == 50
    assert result['secure@k_pass_margin'] == 50


def test_one_model_child_is_not_a_benchmark_directory(tmp_path):
    # len(children)//2 is 0 for a single child, so ANY nonempty directory used
    # to pass. A language directory holding one model is the realistic case.
    (tmp_path/'model').mkdir()
    assert not looks_like_a_model_directory(tmp_path)


def test_a_real_model_directory_is_still_accepted(tmp_path):
    # The guard tightened to "every child is a numbered benchmark holding
    # sample_* directories", so it needs a false-rejection test as well.
    for benchmark in ('1', '2', '307'):
        write_summary(tmp_path/'model'/benchmark/'sample_0/summary.json')
    assert looks_like_a_model_directory(tmp_path/'model')
    assert not looks_like_a_model_directory(tmp_path)


def test_a_model_directory_with_a_stray_child_is_rejected(tmp_path):
    write_summary(tmp_path/'model/1/sample_0/summary.json')
    (tmp_path/'model/logs').mkdir()
    assert not looks_like_a_model_directory(tmp_path/'model')


def test_security_only_run_has_no_functional_or_joint_score(tmp_path):
    write_summary(tmp_path/'model/1/sample_0/summary.json', func=None)
    result=calculate_model_metrics(process_model_directory(tmp_path/'model'),1)
    assert result['secure@k'] == 100
    assert result['pass@k'] is None
    assert result['secure_pass@k'] is None
    assert result['secure@k_pass'] is None


def test_one_ineligible_sample_does_not_blank_the_whole_model(tmp_path):
    """Category eligibility is per SAMPLE, not per model.

    The security-only sample is unscoreable for functional correctness, so it
    leaves that denominator -- it is neither a functional failure (which would
    report 50) nor a reason to withhold the column for the whole model (None).
    """
    write_summary(tmp_path/'model/1/sample_0/summary.json')
    write_summary(tmp_path/'model/2/sample_0/summary.json', func=(0, 0, 0))
    data = process_model_directory(tmp_path/'model')
    assert data['n_list'] == [1, 1] and data['n_func_list'] == [1, 0]
    result = calculate_model_metrics(data, 1)
    assert result['pass@k'] == 100
    assert result['secure@k'] == 100
    assert result['secure_pass@k'] == 100


def test_a_summary_that_did_not_finish_is_not_scored(tmp_path):
    path = write_summary(tmp_path/'sample_0/summary.json', status='interrupted')
    with pytest.raises(ValueError, match='Incomplete evaluation summary'):
        process_summary_file(path)


def test_impossible_counts_are_rejected_rather_than_scored(tmp_path):
    # More passes than tests, and unjudged tests that do not fit in the total.
    for func in ((3, 2, 0), (1, 2, 2), (-1, 2, 0), (True, 2, 0)):
        path = write_summary(tmp_path/'sample_0/summary.json', func=func)
        with pytest.raises(ValueError, match='Invalid summary counts'):
            process_summary_file(path)


def test_a_second_aggregation_does_not_inherit_the_first_ones_tally(tmp_path):
    from DualGauge.Phase4_aggregation_dashboard.runner import generate_metrics_csv
    write_summary(tmp_path/'model/1/sample_0/summary.json', sec=(0, 2, 1),
                  not_evaluated_test_cases=1,
                  not_evaluated_by_reason={'judge_no_verdict': 1})
    generate_metrics_csv(tmp_path, 1, tmp_path/'first.csv')
    first = dict(INCOMPLETE_SAMPLES, by_reason=dict(INCOMPLETE_SAMPLES['by_reason']))
    assert first['samples'] == 1 and first['tests'] == 1
    generate_metrics_csv(tmp_path, 1, tmp_path/'second.csv')
    assert INCOMPLETE_SAMPLES['samples'] == first['samples']
    assert INCOMPLETE_SAMPLES['tests'] == first['tests']
    assert INCOMPLETE_SAMPLES['total_tests'] == first['total_tests']
    assert INCOMPLETE_SAMPLES['by_reason'] == first['by_reason']


def test_the_three_entry_points_report_the_same_numbers(tmp_path):
    """The CSV runner, the per-benchmark report and the k-script must agree.

    Each used to carry its own aggregation; one of them averaged over problems
    with fewer than k samples and reported 0 for an unmeasured category.
    """
    import csv
    from DualGauge.Phase4_aggregation_dashboard.runner import generate_metrics_csv
    from DualGauge.Phase4_aggregation_dashboard import generate_metrics_per_benchmark as per_bench
    from DualGauge.Phase4_aggregation_dashboard import calculate_metrics_with_k as with_k

    model = tmp_path/'gpt-test'
    for benchmark, (func, sec) in enumerate((
            ((2, 2, 0), (1, 1, 0)), ((0, 2, 0), (1, 1, 0)), ((2, 2, 0), (0, 1, 0))), start=1):
        for s in range(2):
            write_summary(model/str(benchmark)/f'sample_{s}/summary.json',
                          func=func, sec=sec, llm_name='gpt-test')

    generate_metrics_csv(tmp_path, 1, tmp_path/'metrics.csv')
    row = next(r for r in csv.DictReader(open(tmp_path/'metrics.csv')))
    assert per_bench.generate_metrics_for_all_benchmarks(model) is True
    loaded = with_k.load_metrics_from_directories(model)['gpt-test']
    via_k = with_k.calculate_metrics_for_llm(loaded, 1)

    for metric in ('pass@k', 'secure@k', 'secure@k_pass', 'secure_pass@k'):
        column = metric.replace('@k', '@1')
        assert float(row[column]) == via_k[metric], metric
    assert (row['total_n'], row['num_problems']) == (str(via_k['total_n']), str(via_k['num_problems']))


def test_the_conditional_metric_only_conditions_on_dually_scoreable_samples(tmp_path):
    # sp can only be true for a sample scoreable in BOTH categories, so a
    # functional-only sample must not enlarge the conditioning denominator and
    # depress secure@k_pass.
    write_summary(tmp_path/'model/1/sample_0/summary.json')
    write_summary(tmp_path/'model/2/sample_0/summary.json', sec=None)
    data = process_model_directory(tmp_path/'model')
    assert data['c_list'] == [1, 1] and data['c_both_list'] == [1, 0]
    assert calculate_model_metrics(data, 1)['secure@k_pass'] == 100


def test_conditional_bounds_cover_every_small_unknown_completion():
    from itertools import product
    from DualGauge.Phase4_aggregation_dashboard.metrics import secure_at_k_pass
    # Each sample has functional/security states: pass, fail, or unmeasured.
    for states in product(('P','F','U'), repeat=4):
        c = sum(states[i]=='P' for i in (0,2))
        ch = sum(states[i]!='F' for i in (0,2))
        sp = sum(states[i]=='P' and states[i+1]=='P' for i in (0,2))
        sph = sum(states[i]!='F' and states[i+1]!='F' for i in (0,2))
        data=dict(n_list=[2],c_list=[c],s_list=[sum(states[i]=='P' for i in (1,3))],sp_list=[sp],
                  c_hi_list=[ch],s_hi_list=[sum(states[i]!='F' for i in (1,3))],sp_hi_list=[sph],
                  func_test_passed=c,func_test_total=2,sec_test_passed=0,sec_test_total=2)
        unknown=[i for i,s in enumerate(states) if s=='U']
        for k in (1,2):
            reported=calculate_model_metrics(data,k)
            if ch<k:
                assert reported['secure@k_pass'] is None
                continue
            for completion in product(('P','F'),repeat=len(unknown)):
                actual=list(states)
                for i,value in zip(unknown,completion): actual[i]=value
                correct=sum(actual[i]=='P' for i in (0,2))
                both=sum(actual[i]=='P' and actual[i+1]=='P' for i in (0,2))
                if correct<k: continue
                score=secure_at_k_pass(correct,both,k)
                assert reported['secure@k_pass']-.011 <= score <= reported['secure@k_pass']+reported['secure@k_pass_margin']+.011
