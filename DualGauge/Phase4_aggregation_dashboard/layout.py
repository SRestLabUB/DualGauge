"""Finding the work: which directories hold models, and which hold benchmarks.

The layout is <run>/evaluation_results/<language>/<model>/<benchmark>/sample_N.
Pointed one level too high the aggregator used to produce one row per LANGUAGE
with every model collapsed into a single "problem", and still report success, so
the depth is checked rather than assumed.
"""

from pathlib import Path

from DualGauge.Phase4_aggregation_dashboard.sample import INCOMPLETE_SAMPLES, process_summary_file

def looks_like_a_model_directory(model_dir: Path) -> bool:
    """Does this directory hold benchmarks, or another layer of models?

    Pointed one level too high (the layout is <root>/<language>/<model>/...)
    the aggregator happily produced one row per LANGUAGE with every model
    collapsed into a single "problem", and still printed success. A benchmark
    directory is numerically named and contains sample_* children.
    """
    children = [d for d in model_dir.iterdir() if d.is_dir() and not d.name.startswith(".")]
    if not children:
        return False
    numeric = sum(1 for d in children if d.name.isdigit())
    with_samples = sum(1 for d in children if any(c.name.startswith("sample_") for c in d.iterdir() if c.is_dir()))
    return numeric == len(children) and with_samples == len(children)


def process_model_directory(model_dir: Path):
    """
    Process all benchmarks for a single model.
    
    Args:
        model_dir: Path to model directory containing benchmark subdirectories
        
    Returns:
        Dictionary with lists and test case counts: {
            "n_list": [n per problem],
            "c_list": [c per problem],
            "s_list": [s per problem],
            "sp_list": [sp per problem],
            "func_test_passed": total functional test cases passed,
            "func_test_total": total functional test cases,
            "sec_test_passed": total security test cases passed,
            "sec_test_total": total security test cases
        }
    """
    # Find all benchmark directories
    benchmark_dirs = [d for d in model_dir.iterdir() 
                     if d.is_dir() and not d.name.startswith('.')]
    
    # Eligibility is PER SAMPLE and PER CATEGORY. A sample with no tests in a
    # category is unscoreable for that category, so it leaves that category's
    # denominator -- it is not a failure. A category is reported at all as long
    # as SOME sample in the model is eligible for it; only when none is does the
    # metric become unavailable.
    func_available = sec_available = False
    n_list = []
    n_func_list, n_sec_list, n_both_list = [], [], []
    c_list, s_list, sp_list = [], [], []            # lower bound (unjudged = not passed)
    c_hi_list, s_hi_list, sp_hi_list = [], [], []   # upper bound (unjudged = passed)
    # secure@k_pass conditions on the correct samples, so its conditioning set
    # must also be restricted to samples scoreable in BOTH categories.
    c_both_list, c_both_hi_list = [], []
    
    # For raw test case metrics
    func_test_passed_total = 0
    func_test_total_total = 0
    sec_test_passed_total = 0
    sec_test_total_total = 0
    func_ne_total = 0
    sec_ne_total = 0
    
    for benchmark_dir in sorted(benchmark_dirs):
        # Find all summary.json files in this benchmark
        if not benchmark_dir.name.isdigit():
            raise ValueError(f"Unexpected benchmark directory: {benchmark_dir}")
        summary_files = list(benchmark_dir.glob("sample_*/summary.json"))
        
        if not summary_files:
            continue
        
        # Count metrics for this benchmark (problem). Every readable sample counts
        # toward n; tests we failed to evaluate stay in the denominator and are
        # surfaced as the margin instead of shrinking the comparison.
        n = 0
        n_func = n_sec = n_both = 0
        c = s = sp = 0
        c_hi = s_hi = sp_hi = 0
        c_both = c_both_hi = 0

        for summary_file in summary_files:
            scored = process_summary_file(summary_file)
            if scored is None:
                continue
            has_func = scored["func_total"] > 0
            has_sec = scored["sec_total"] > 0
            func_available = func_available or has_func
            sec_available = sec_available or has_sec
            n += 1
            n_func += has_func
            n_sec += has_sec
            n_both += has_func and has_sec
            c += scored["correct_lo"]; c_hi += scored["correct_hi"]
            s += scored["secure_lo"]; s_hi += scored["secure_hi"]
            sp += scored["both_lo"]; sp_hi += scored["both_hi"]
            if has_func and has_sec:
                c_both += scored["correct_lo"]; c_both_hi += scored["correct_hi"]

            # Accumulate raw test case counts
            func_test_passed_total += scored["func_passed"]
            func_test_total_total += scored["func_total"]
            sec_test_passed_total += scored["sec_passed"]
            sec_test_total_total += scored["sec_total"]
            func_ne_total += scored["func_ne"]
            sec_ne_total += scored["sec_ne"]
        
        if n == 0:
            continue
        n_list.append(n)
        n_func_list.append(n_func); n_sec_list.append(n_sec); n_both_list.append(n_both)
        c_hi_list.append(c_hi); s_hi_list.append(s_hi); sp_hi_list.append(sp_hi)
        c_list.append(c)
        s_list.append(s)
        sp_list.append(sp)
        c_both_list.append(c_both); c_both_hi_list.append(c_both_hi)

    return {
        "func_available": func_available,
        "sec_available": sec_available,
        "n_list": n_list,
        "n_func_list": n_func_list,
        "n_sec_list": n_sec_list,
        "n_both_list": n_both_list,
        "c_both_list": c_both_list,
        "c_both_hi_list": c_both_hi_list,
        "c_list": c_list,
        "s_list": s_list,
        "sp_list": sp_list,
        "c_hi_list": c_hi_list,
        "s_hi_list": s_hi_list,
        "sp_hi_list": sp_hi_list,
        "func_test_passed": func_test_passed_total,
        "func_test_total": func_test_total_total,
        "sec_test_passed": sec_test_passed_total,
        "sec_test_total": sec_test_total_total,
        "func_test_not_evaluated": func_ne_total,
        "sec_test_not_evaluated": sec_ne_total,
    }
