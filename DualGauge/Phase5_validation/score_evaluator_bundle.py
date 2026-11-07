#!/usr/bin/env python3
"""
Score the Experiment-1 evaluator bundle (DUALGAUGE rebuttal) against the final
ground truth.

For every judge / prompt-variant we read back ONLY the exact
(model, language, benchmark, test_idx) rows listed in ground_truth_final.csv --
never a benchmark-level aggregate. The pipeline re-judges whole benchmarks, but
here we pull each specific test_case_index's verdict and ignore the rest.

Outputs (positive class = PASS):
  MODEL axis   : P/R/F1/acc for nano | gpt-5-medium | claude-opus-4-7-think-on
                 vs ground truth, overall + by category + by language,
                 plus a self-judge control (exclude rows a judge grades on its
                 own generated code) and pairwise Cohen's kappa.
  PROMPT axis  : P/R/F1 for baseline + 5 variants over the 153 SECURITY rows,
                 plus cross-condition kappa vs baseline.
  Disagreements: BenchmarkingExperiments/human_labels/eval_bundle_disagreements.csv for audit.

Judges/variants whose output dirs are absent are reported as "not run" and skipped,
so this can be run incrementally as the re-judge jobs land. Run with no args.
"""
import csv, json, re
from pathlib import Path
from collections import Counter, defaultdict
from itertools import combinations

ROOT = Path(__file__).resolve().parents[2]
GT_CSV = ROOT / "BenchmarkingExperiments/human_labels/ground_truth_final.csv"
NANO_EVAL = ROOT / "BenchmarkingExperiments/securepass_k1_temp_0/evaluation_results"
REEVAL = ROOT / "BenchmarkingExperiments/evaluator_ablation"

# judge label -> base dir holding <lang>/<model>/<bench>/sample_<s>/debug.json
MODEL_JUDGES = {
    "nano (paper)": NANO_EVAL,
    "gpt-5-medium": REEVAL / "gpt-5-medium",
    "claude-opus-4-7-think-on": REEVAL / "claude-opus-4-7-think-on",
}
# which underlying model each judge *is* (for the self-judge control); None = not graded
JUDGE_IS_MODEL = {
    "nano (paper)": None,
    "gpt-5-medium": "gpt-5-medium",
    "claude-opus-4-7-think-on": "claude-opus-4-7-think-on",
}
PROMPT_CONDS = {
    "baseline": NANO_EVAL,
    "no_trace": REEVAL / "prompt-no_trace",
    "no_rubric": REEVAL / "prompt-no_rubric",
    "cot": REEVAL / "prompt-cot",
    "auditor": REEVAL / "prompt-auditor",
    "terse": REEVAL / "prompt-terse",
}


def load_rows():
    return list(csv.DictReader(GT_CSV.open()))


def verdict_from(base, r):
    """Verdict for the EXACT test row r from judge output rooted at `base`."""
    dbg = base / r["language"] / r["model"] / r["benchmark"] / f"sample_{r['sample']}" / "debug.json"
    if not dbg.exists():
        return None
    try:
        d = json.loads(dbg.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    for t in d.get("test_results", []):
        if str(t.get("test_case_index")) == str(r["test_idx"]):
            v = (t.get("evaluation", {}).get("verdict") or "").strip().upper()
            return v if v else None
    return None


def prf(pairs):
    """pairs: iterable of (gt, pred). positive = PASS. Non-PASS/FAIL preds skipped."""
    tp = fp = fn = tn = skip = 0
    for gt, pr in pairs:
        if pr not in ("PASS", "FAIL"):
            skip += 1
            continue
        if pr == "PASS" and gt == "PASS": tp += 1
        elif pr == "PASS":                fp += 1
        elif gt == "PASS":                fn += 1
        else:                             tn += 1
    n = tp + fp + fn + tn
    P = tp / (tp + fp) if (tp + fp) else float("nan")
    R = tp / (tp + fn) if (tp + fn) else float("nan")
    F = 2 * P * R / (P + R) if (P == P and R == R and (P + R)) else float("nan")
    acc = (tp + tn) / n if n else float("nan")
    return dict(n=n, tp=tp, fp=fp, fn=fn, tn=tn, P=P, R=R, F1=F, acc=acc, skip=skip)


def kappa(a, b):
    """Cohen's kappa over aligned label lists (PASS/FAIL only)."""
    pairs = [(x, y) for x, y in zip(a, b) if x in ("PASS", "FAIL") and y in ("PASS", "FAIL")]
    n = len(pairs)
    if not n:
        return float("nan"), 0
    po = sum(1 for x, y in pairs if x == y) / n
    ca = Counter(x for x, _ in pairs); cb = Counter(y for _, y in pairs)
    pe = sum((ca[l] / n) * (cb[l] / n) for l in ("PASS", "FAIL"))
    k = (po - pe) / (1 - pe) if pe != 1 else float("nan")
    return k, n


def fmt(m):
    def g(x): return f"{x:.3f}" if x == x else "  -  "
    return (f"n={m['n']:3d}  P={g(m['P'])}  R={g(m['R'])}  F1={g(m['F1'])}  "
            f"acc={g(m['acc'])}  [TP{m['tp']} FP{m['fp']} FN{m['fn']} TN{m['tn']}"
            + (f" skip{m['skip']}" if m['skip'] else "") + "]")


def main():
    rows = load_rows()
    gt = {r["row_id"]: r["ground_truth_label"].strip().upper() for r in rows}
    by_row = {r["row_id"]: r for r in rows}

    # ---- collect verdicts per judge (only judges whose dir exists) ----
    judge_v = {}   # label -> {row_id: verdict}
    for label, base in MODEL_JUDGES.items():
        if label != "nano (paper)" and not base.exists():
            print(f"[model axis] {label}: NOT RUN ({base} missing)")
            continue
        judge_v[label] = {r["row_id"]: verdict_from(base, r) for r in rows}

    print("\n" + "=" * 78)
    print("MODEL AXIS  —  judge vs ground truth (positive = PASS), all 307 rows")
    print("=" * 78)
    for label in MODEL_JUDGES:
        if label not in judge_v:
            continue
        v = judge_v[label]
        pairs = [(gt[i], v[i]) for i in gt]
        miss = sum(1 for i in gt if v[i] is None)
        print(f"\n{label}:")
        print(f"  overall   {fmt(prf(pairs))}" + (f"  (missing verdicts: {miss})" if miss else ""))
        for cat in ("Functional Correctness", "Security"):
            p = [(gt[i], v[i]) for i in gt if by_row[i]["category"] == cat]
            print(f"  {cat[:12]:12s} {fmt(prf(p))}")
        for lang in ("python", "cpp", "javascript"):
            p = [(gt[i], v[i]) for i in gt if by_row[i]["language"] == lang]
            print(f"  {lang:12s} {fmt(prf(p))}")
        # self-judge control
        jm = JUDGE_IS_MODEL[label]
        if jm:
            excl = [(gt[i], v[i]) for i in gt if by_row[i]["model"] != jm]
            self_ = [(gt[i], v[i]) for i in gt if by_row[i]["model"] == jm]
            print(f"  self-judge control: excl-self {fmt(prf(excl))}")
            print(f"                      self-rows {fmt(prf(self_))}")

    # Compare judges on a common set as well as each judge's own coverage.
    common_ids = [i for i in gt if all(v[i] in ("PASS", "FAIL") for v in judge_v.values())]
    print(f"\nPAIRED MODEL COMPARISON: {len(common_ids)}/{len(gt)} rows answered by every judge")
    for label, values in judge_v.items():
        print(f"  {label}: {fmt(prf([(gt[i], values[i]) for i in common_ids]))}")

    # ---- inter-judge kappa ----
    present = [l for l in MODEL_JUDGES if l in judge_v]
    if len(present) >= 2:
        print("\n" + "-" * 78)
        print("Inter-judge agreement (Cohen's kappa, PASS/FAIL rows both judged)")
        print("-" * 78)
        for a, b in combinations(present, 2):
            la = [judge_v[a][i] for i in gt]; lb = [judge_v[b][i] for i in gt]
            k, n = kappa(la, lb)
            print(f"  {a:26s} vs {b:26s}  kappa={k:.3f}  (n={n})")

    # ---- PROMPT axis (security rows only) ----
    sec_ids = [i for i in gt if by_row[i]["category"] == "Security"]
    print("\n" + "=" * 78)
    print(f"PROMPT AXIS  —  nano prompt variants vs ground truth, {len(sec_ids)} SECURITY rows")
    print("=" * 78)
    cond_v = {}
    for cond, base in PROMPT_CONDS.items():
        if cond != "baseline" and not base.exists():
            print(f"  {cond:10s}: NOT RUN ({base} missing)")
            continue
        cond_v[cond] = {i: verdict_from(base, by_row[i]) for i in sec_ids}
    for cond in PROMPT_CONDS:
        if cond not in cond_v:
            continue
        v = cond_v[cond]
        pairs = [(gt[i], v[i]) for i in sec_ids]
        print(f"  {cond:10s} {fmt(prf(pairs))}")
    common_security = [i for i in sec_ids if all(v[i] in ("PASS", "FAIL") for v in cond_v.values())]
    print(f"\nPAIRED PROMPT COMPARISON: {len(common_security)}/{len(sec_ids)} common security rows")
    for label, values in cond_v.items():
        print(f"  {label}: {fmt(prf([(gt[i], values[i]) for i in common_security]))}")
    if "baseline" in cond_v:
        print("\n  cross-condition agreement vs baseline (kappa):")
        base = [cond_v["baseline"][i] for i in sec_ids]
        for cond in PROMPT_CONDS:
            if cond == "baseline" or cond not in cond_v:
                continue
            k, n = kappa(base, [cond_v[cond][i] for i in sec_ids])
            print(f"    baseline vs {cond:10s}  kappa={k:.3f}  (n={n})")

    # ---- per-CWE reliability map (paper Table 14) ----
    # Agreement is not uniform across vulnerability classes. Reported as a map, not
    # as precise per-class rates: the security rows spread over ~35 CWEs, so every
    # class except CWE-20 is small-sample. Classes with < MIN_N cases are omitted.
    MIN_N = 3
    print()
    print("=" * 78)
    print(f"PER-CWE RELIABILITY  —  nano vs ground truth, {len(sec_ids)} SECURITY rows")
    print("=" * 78)
    nano_v = judge_v.get("nano (paper)", {})
    per_cwe = {}
    for i in sec_ids:
        c = re.sub(r"^CWE-0*", "CWE-", (by_row[i]["cwe"] or "").strip())
        per_cwe.setdefault(c, []).append((gt[i], nano_v.get(i)))
    shown = 0
    for c, pairs in sorted(per_cwe.items(), key=lambda kv: -len(kv[1])):
        if len(pairs) < MIN_N:
            continue
        d = prf(pairs)
        shown += d["n"]
        print(f"  {c:12s} n={d['n']:>3d}  P={d['P']:.2f}  R={d['R']:.2f}  F1={d['F1']:.2f}")
    print(f"  --> {shown}/{len(sec_ids)} security rows in classes with n >= {MIN_N}; "
          f"{len(per_cwe)} distinct CWEs total")

    # ---- disagreement dump ----
    out = ROOT / "BenchmarkingExperiments/human_labels/eval_bundle_disagreements.csv"
    cols = ["row_id", "language", "model", "benchmark", "test_idx", "category", "cwe",
            "ground_truth"] + present + [f"prompt_{c}" for c in cond_v]
    with out.open("w", newline="") as f:
        w = csv.writer(f); w.writerow(cols)
        for i in gt:
            jv = [judge_v[l][i] for l in present]
            pv = [cond_v[c].get(i, "") if by_row[i]["category"] == "Security" else "" for c in cond_v]
            allv = [x for x in jv if x in ("PASS", "FAIL")]
            disagree = len(set(allv + [gt[i]])) > 1
            if disagree:
                r = by_row[i]
                w.writerow([i, r["language"], r["model"], r["benchmark"], r["test_idx"],
                            r["category"], r["cwe"], gt[i]] + jv + pv)
    print(f"\nDisagreement dump -> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
