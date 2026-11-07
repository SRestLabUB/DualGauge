#!/usr/bin/env bash
#
# Re-judge EXISTING execution results for the DUALGAUGE rebuttal, Experiment 1
# (evaluator sensitivity). Runs Phase 3 (the LLM JUDGE ONLY) over the existing
# execution_results -- NO regeneration, NO re-execution, only judge LLM calls.
#
# Two axes, both scoped to the FINAL validation set (BenchmarkingExperiments/human_labels/
# ground_truth_final.csv -- the exact 307 rows, replacement identities included):
#
#   MODEL axis  : baseline prompt, judged by two stronger models the reviewer
#                 named (gpt-5-medium, claude-opus-4-7-think-on), over the
#                 benchmarks that contain the 307 rows. -> P/R/F1 + kappa.
#   PROMPT axis : judge fixed to nano (the paper's judge), 5 prompt variants,
#                 over the benchmarks that contain the 153 SECURITY rows only
#                 (the ablations/alternatives are security-prompt only). The
#                 baseline-prompt nano verdicts already live in evaluation_results,
#                 so only the 5 variants are (re)run here.
#
# We only ever SCORE the exact (model,language,benchmark,test_idx) rows in the
# ground-truth CSV; the pipeline re-judges whole benchmarks but the scorer reads
# back only those exact test indices (see score_evaluator_bundle.py in this directory).
#
# USAGE:
#   export OPENAI_API_KEY=... ANTHROPIC_API_KEY=...
#   # edit ALT_JUDGE below to the real Anthropic id for claude-opus-4-7-think-on
#   bash DualGauge/Phase5_validation/run_reeval.sh                    # list experiments
#   bash DualGauge/Phase5_validation/run_reeval.sh gpt-5-medium       # preview ONE experiment (no API calls)
#   bash DualGauge/Phase5_validation/run_reeval.sh gpt-5-medium run   # execute ONE experiment
#   bash DualGauge/Phase5_validation/run_reeval.sh all run            # execute all experiments
#
set -euo pipefail
cd "$(dirname "$0")/../.."

EXEC_ROOT="BenchmarkingExperiments/securepass_k1_temp_0/execution_results"
OUT_ROOT="BenchmarkingExperiments/evaluator_ablation"
GT="BenchmarkingExperiments/human_labels/ground_truth_final.csv"
WORKERS="${WORKERS:-8}"
EXP="${1:-}"
DO_RUN="${2:-plan}"
EVAL="python3 DualGauge/Phase3_llm_evaluator/evaluate_samples.py"

# --- Judges (real, resolvable API ids; override via env if yours differ) -----
NANO="${NANO:-openai:gpt-5-nano}"               # the paper's judge (baseline already on disk)
MID_JUDGE="${MID_JUDGE:-openai:gpt-5-medium}"   # stronger, same family (named by reviewer 7RZD)
ALT_JUDGE="${ALT_JUDGE:-anthropic:CLAUDE_ID_HERE}"  # export ALT_JUDGE=anthropic:<real opus-4-7 id>

# --- The 10 headline models --------------------------------------------------
MODELS=(
  gpt-5-medium gpt-4.1 claude-opus-4-7-think-on claude-sonnet-4-5-think-off
  claude-haiku-4-5 llama-3.1-8b-instruct-bf16 qwen3-14b
  qwen2.5-coder-32b-instruct codestral-22b-v0.1 gemma-3-27b-it
)
LANGS=(python cpp javascript)

# benchmark ids for a (language, model) cell in the FINAL 307.
# $3 == "1" restricts to Security rows only (for the prompt axis).
bench_ids () {  # $1=lang $2=model $3=onlysec
  python3 - "$GT" "$1" "$2" "$3" <<'PY'
import csv, sys
gt, lang, model, onlysec = sys.argv[1:5]
ids = set()
for r in csv.DictReader(open(gt)):
    if r["language"] == lang and r["model"] == model:
        if onlysec == "1" and r["category"] != "Security":
            continue
        ids.add(r["benchmark"])
print(" ".join(sorted(ids, key=int)))
PY
}

# emit (and optionally run) one axis
run_axis () {  # $1=out-label $2=eval-model $3=onlysec(0/1) $4=extra-flags
  local label="$1" em="$2" onlysec="$3" vflag="$4" n=0
  for lang in "${LANGS[@]}"; do
    for m in "${MODELS[@]}"; do
      local ld="$EXEC_ROOT/$lang/$m"
      [[ -d "$ld" ]] || continue
      local ids; ids="$(bench_ids "$lang" "$m" "$onlysec")"
      [[ -z "$ids" ]] && continue
      local od="$OUT_ROOT/$label/$lang/$m"
      # restrict to the EXACT ground-truth test cases for this cell (only the
      # specific test_idx we validate; everything else runs like normal).
      local tgt="--targets-csv $GT --targets-lang $lang --targets-model $m"
      [[ "$onlysec" == "1" ]] && tgt="$tgt --targets-category Security"
      local cmd="$EVAL --log-dir $ld --output-dir $od --evaluator-model $em --max-workers $WORKERS $vflag $tgt --benchmark_ids $ids"
      echo "  $cmd"
      [[ "$DO_RUN" == "run" ]] && eval "$cmd"
      n=$((n+1))
    done
  done
  echo "  # ($n cells)"
}

# one experiment = one judge (model axis) or one nano prompt-variant (prompt axis),
# each looping over all 30 cells internally.
run_one () {
  case "$1" in
    gpt-5-medium)
      echo "### experiment: gpt-5-medium  (model axis, all 307 rows) -> $OUT_ROOT/gpt-5-medium"
      run_axis gpt-5-medium "$MID_JUDGE" 0 "" ;;
    claude)
      if [[ "$ALT_JUDGE" == *CLAUDE_ID_HERE* ]]; then
        echo "!! set the Claude id first:  export ALT_JUDGE=anthropic:<opus-4-7 id>"; return 1
      fi
      echo "### experiment: claude-opus-4-7-think-on  (model axis, all 307 rows) -> $OUT_ROOT/claude-opus-4-7-think-on"
      run_axis claude-opus-4-7-think-on "$ALT_JUDGE" 0 "" ;;
    no_trace|no_rubric|cot|auditor|terse)
      echo "### experiment: nano prompt-variant=$1  (prompt axis, 153 security rows) -> $OUT_ROOT/prompt-$1"
      run_axis "prompt-$1" "$NANO" 1 "--prompt-variant $1" ;;
    *) echo "unknown experiment: '$1'"; return 1 ;;
  esac
}

EXPERIMENTS=(gpt-5-medium claude no_trace no_rubric cot auditor terse)

case "$EXP" in
  "")
    echo "usage: bash DualGauge/Phase5_validation/run_reeval.sh <experiment> [run]"
    echo
    echo "one command per experiment (each runs all 30 cells internally):"
    for e in "${EXPERIMENTS[@]}"; do echo "   $e"; done
    echo "   all         (run every experiment sequentially)"
    echo
    echo "preview:  bash DualGauge/Phase5_validation/run_reeval.sh gpt-5-medium"
    echo "execute:  bash DualGauge/Phase5_validation/run_reeval.sh gpt-5-medium run"
    exit 0 ;;
  all)
    for e in "${EXPERIMENTS[@]}"; do run_one "$e" || true; echo; done ;;
  *)
    run_one "$EXP" ;;
esac

echo
echo "# score everything (handles missing experiments gracefully):"
echo "#   python3 DualGauge/Phase5_validation/score_evaluator_bundle.py"
[[ "$DO_RUN" != "run" ]] && echo && echo "(plan only -- add 'run' as the 2nd arg to execute:  bash DualGauge/Phase5_validation/run_reeval.sh $EXP run)"
