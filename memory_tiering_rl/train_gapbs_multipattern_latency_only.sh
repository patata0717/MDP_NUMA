#!/usr/bin/env bash
# train_gapbs_multipattern_latency_only.sh
#
# Train ONE PPO model across many GAPBS memory-access patterns.
#
# Reward is PURE latency only:
#   reward = - access_latency / latency_norm
#
# UPI busy is NOT included in reward.
# UPI busy is still monitored in eval.json / CSV / summary.
#
# Usage:
#   cd ~/LINUX/memory_tiering_rl
#   chmod +x train_gapbs_multipattern_latency_only.sh
#   ./train_gapbs_multipattern_latency_only.sh
#
# Smoke test:
#   TIMESTEPS=200000 FEATURE_SETS_OVERRIDE="full" ./train_gapbs_multipattern_latency_only.sh
#
# Selected feature sets:
#   FEATURE_SETS_OVERRIDE="full no_topk no_node_timer" ./train_gapbs_multipattern_latency_only.sh
#
# Continue interrupted run:
#   Re-run same command. Existing eval.json files are skipped.
#
# Force rerun:
#   FORCE=1 ./train_gapbs_multipattern_latency_only.sh

set -euo pipefail

TIMESTEPS="${TIMESTEPS:-2000000}"
EPISODE_LEN="${EPISODE_LEN:-1024}"
SEED="${SEED:-0}"
GRAPH_SCALE="${GRAPH_SCALE:-10}"
CAPACITY_PER_NODE="${CAPACITY_PER_NODE:-120}"

TRACE_DIR="${TRACE_DIR:-trace}"
OUT_ROOT="${OUT_ROOT:-experiments/gapbs_multipattern_latency_only_2m}"
TRAIN_SCRIPT="${TRAIN_SCRIPT:-memory_tiering_multipattern_ppo.py}"
RESULT_CSV="${RESULT_CSV:-results/gapbs_multipattern_latency_only_2m_results.csv}"
SUMMARY_MD="${SUMMARY_MD:-results/gapbs_multipattern_latency_only_2m_summary.md}"
FORCE="${FORCE:-0}"

# Train on all benchmark patterns except converter.
if [[ -n "${BENCHES_OVERRIDE:-}" ]]; then
    read -r -a BENCHES <<< "${BENCHES_OVERRIDE}"
else
    BENCHES=(bc bfs cc cc_sv pr pr_spmv sssp tc)
fi

if [[ -n "${FEATURE_SETS_OVERRIDE:-}" ]]; then
    read -r -a FEATURE_SETS <<< "${FEATURE_SETS_OVERRIDE}"
else
    FEATURE_SETS=(full no_capacity no_node_timer no_topk no_hotcold_count no_tier)
fi

LEARNING_RATE="${LEARNING_RATE:-0.0003}"
GAMMA="${GAMMA:-0.995}"
ENT_COEF="${ENT_COEF:-0.001}"
N_STEPS="${N_STEPS:-1024}"
BATCH_SIZE="${BATCH_SIZE:-256}"

# Pure latency reward.
UPI_BUSY_REWARD_PENALTY="0.0"
RESOURCE_BUSY_REWARD_PENALTY="0.0"
STRATEGY_NAME="latency_only"

mkdir -p "$(dirname "${RESULT_CSV}")"
mkdir -p "${OUT_ROOT}"

die() {
    echo "[ERROR] $*" >&2
    exit 1
}

check_file() {
    [[ -f "$1" ]] || die "Missing file: $1"
}

check_traces() {
    for bench in "${BENCHES[@]}"; do
        check_file "${TRACE_DIR}/${bench}_${GRAPH_SCALE}_cpu0.txt"
        check_file "${TRACE_DIR}/${bench}_${GRAPH_SCALE}_cpu1.txt"
    done
}

append_result_csv() {
    local eval_json="$1"
    local exp_name="$2"
    local feature_set="$3"

    python - "$eval_json" "$RESULT_CSV" "$exp_name" "$feature_set" "$SEED" <<'PY'
import csv
import json
import os
import sys

eval_json, csv_path, exp_name, feature_set, seed = sys.argv[1:]
with open(eval_json) as f:
    data = json.load(f)

exp = data.get("experiment", {})
agg = data.get("aggregate", {})
ppo = agg.get("ppo_deterministic_evaluation_mean", {})
nm = agg.get("no_migration_baseline_mean", {})
gr = agg.get("greedy_benefit_baseline_mean", {})
imp = agg.get("improvement_summary_mean", {})
per = data.get("per_pattern", {})

row = {
    "exp_name": exp_name,
    "strategy": "latency_only",
    "feature_set": feature_set,
    "seed": seed,
    "timesteps": exp.get("timesteps"),
    "episode_len": exp.get("episode_len"),
    "benchmarks": " ".join(exp.get("benchmarks", [])),
    "capacity_per_node": exp.get("capacity_per_node"),
    "upi_busy_reward_penalty": exp.get("upi_busy_reward_penalty", ""),
    "resource_busy_reward_penalty": exp.get("resource_busy_reward_penalty", ""),
    "mean_ppo_avg_latency": ppo.get("avg_latency"),
    "mean_ppo_total_reward": ppo.get("total_reward"),
    "mean_ppo_migration_count": ppo.get("migration_count"),
    "mean_ppo_idle_ratio": ppo.get("idle_ratio"),
    "mean_ppo_pingpong_per_migration": ppo.get("pingpong_per_migration"),
    "mean_ppo_resource_busy_ratio": ppo.get("resource_busy_ratio"),
    "mean_ppo_upi_busy_ratio": ppo.get("upi_busy_ratio"),
    "mean_ppo_avg_valid_actions": ppo.get("avg_valid_actions"),
    "mean_no_migration_avg_latency": nm.get("avg_latency"),
    "mean_greedy_avg_latency": gr.get("avg_latency"),
    "mean_vs_no_migration_avg_latency": imp.get("vs_no_migration_avg_latency"),
    "mean_vs_greedy_avg_latency": imp.get("vs_greedy_avg_latency"),
}

for bench, pdata in sorted(per.items()):
    bppo = pdata.get("ppo_deterministic_evaluation", {})
    bimp = pdata.get("improvement_summary", {})
    row[f"{bench}_lat"] = bppo.get("avg_latency")
    row[f"{bench}_vs_greedy"] = bimp.get("vs_greedy_avg_latency")
    row[f"{bench}_pingpong"] = bppo.get("pingpong_per_migration")
    row[f"{bench}_upi"] = bppo.get("upi_busy_ratio")
    row[f"{bench}_resource_busy"] = bppo.get("resource_busy_ratio")
    row[f"{bench}_migration"] = bppo.get("migration_count")

fieldnames = list(row.keys())
existing = []
if os.path.exists(csv_path) and os.path.getsize(csv_path) > 0:
    with open(csv_path, newline="") as f:
        reader = csv.DictReader(f)
        old_fieldnames = reader.fieldnames or []
        for r in reader:
            if r.get("exp_name") != exp_name:
                existing.append(r)
        for name in old_fieldnames:
            if name not in fieldnames:
                fieldnames.append(name)
        for r in existing:
            for name in fieldnames:
                r.setdefault(name, "")

existing.append(row)
with open(csv_path, "w", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(existing)
PY
}

write_summary() {
    python - "$RESULT_CSV" "$SUMMARY_MD" <<'PY'
import csv
import sys
from pathlib import Path

csv_path = Path(sys.argv[1])
md_path = Path(sys.argv[2])

if not csv_path.exists():
    raise SystemExit(f"Missing {csv_path}")

with csv_path.open(newline="") as f:
    rows = list(csv.DictReader(f))

def fnum(x):
    try:
        return float(x)
    except Exception:
        return float("nan")

rows_sorted = sorted(rows, key=lambda r: fnum(r.get("mean_ppo_avg_latency", "nan")))

out = []
out.append("# GAPBS Multi-pattern PPO Summary — Pure Latency Reward\n")
out.append("One model is trained across all benchmark patterns. UPI busy is monitored, not rewarded/penalized.\n")
out.append("| feature_set | mean latency | vs greedy % | vs no mig % | migrations | pingpong/mig | UPI busy | resource busy |")
out.append("|---:|---:|---:|---:|---:|---:|---:|---:|")
for r in rows_sorted:
    out.append(
        f"| {r.get('feature_set','')} | "
        f"{fnum(r.get('mean_ppo_avg_latency')):.4f} | "
        f"{fnum(r.get('mean_vs_greedy_avg_latency')):.2f} | "
        f"{fnum(r.get('mean_vs_no_migration_avg_latency')):.2f} | "
        f"{fnum(r.get('mean_ppo_migration_count')):.1f} | "
        f"{fnum(r.get('mean_ppo_pingpong_per_migration')):.4f} | "
        f"{fnum(r.get('mean_ppo_upi_busy_ratio')):.4f} | "
        f"{fnum(r.get('mean_ppo_resource_busy_ratio')):.4f} |"
    )

if rows:
    best = min(rows, key=lambda r: fnum(r.get("mean_ppo_avg_latency")))
    out.append("\n## Best by mean latency\n")
    out.append(
        f"- Best feature set: `{best.get('feature_set','')}`\\n"
        f"- Mean PPO latency: `{fnum(best.get('mean_ppo_avg_latency')):.4f}`\\n"
        f"- Mean vs greedy: `{fnum(best.get('mean_vs_greedy_avg_latency')):.2f}%`\\n"
        f"- Mean pingpong/migration: `{fnum(best.get('mean_ppo_pingpong_per_migration')):.4f}`\\n"
        f"- Mean UPI busy ratio: `{fnum(best.get('mean_ppo_upi_busy_ratio')):.4f}`\\n"
    )

md_path.write_text("\\n".join(out))
print(f"Wrote {md_path}")
PY
}

print_config() {
    echo "============================================================"
    echo " GAPBS multi-pattern PPO training — latency-only reward"
    echo "============================================================"
    echo "TIMESTEPS       = ${TIMESTEPS}"
    echo "EPISODE_LEN     = ${EPISODE_LEN}"
    echo "SEED            = ${SEED}"
    echo "GRAPH_SCALE     = ${GRAPH_SCALE}"
    echo "CAPACITY/NODE   = ${CAPACITY_PER_NODE}"
    echo "TRACE_DIR       = ${TRACE_DIR}"
    echo "OUT_ROOT        = ${OUT_ROOT}"
    echo "TRAIN_SCRIPT    = ${TRAIN_SCRIPT}"
    echo "RESULT_CSV      = ${RESULT_CSV}"
    echo "SUMMARY_MD      = ${SUMMARY_MD}"
    echo "FORCE           = ${FORCE}"
    echo "BENCHES         = ${BENCHES[*]}"
    echo "FEATURE_SETS    = ${FEATURE_SETS[*]}"
    echo "REWARD          = pure latency only"
    echo "UPI PENALTY     = ${UPI_BUSY_REWARD_PENALTY}"
    echo "RESOURCE PENALTY= ${RESOURCE_BUSY_REWARD_PENALTY}"
    echo "============================================================"
}

run_one() {
    local feature_set="$1"

    local exp_name="${STRATEGY_NAME}_multipattern_${GRAPH_SCALE}_${feature_set}_seed${SEED}_2m"
    local out_dir="${OUT_ROOT}/${feature_set}/seed${SEED}"
    local eval_json="${out_dir}/eval.json"
    local model_out="${out_dir}/model"
    local log_file="${out_dir}/train_stdout.log"

    mkdir -p "${out_dir}"

    if [[ "${FORCE}" != "1" && -f "${eval_json}" ]]; then
        echo "[SKIP] ${exp_name} already has ${eval_json}"
        append_result_csv "${eval_json}" "${exp_name}" "${feature_set}"
        return
    fi

    echo
    echo "============================================================"
    echo "[RUN] ${exp_name}"
    echo "============================================================"
    echo "feature_set = ${feature_set}"
    echo "out_dir     = ${out_dir}"

    local cmd=(
        python "${TRAIN_SCRIPT}"
        --trace-dir "${TRACE_DIR}"
        --benchmarks "${BENCHES[@]}"
        --graph-scale "${GRAPH_SCALE}"
        --capacity-per-node "${CAPACITY_PER_NODE}"
        --episode-len "${EPISODE_LEN}"
        --feature-set "${feature_set}"
        --timesteps "${TIMESTEPS}"
        --seed "${SEED}"
        --learning-rate "${LEARNING_RATE}"
        --gamma "${GAMMA}"
        --ent-coef "${ENT_COEF}"
        --n-steps "${N_STEPS}"
        --batch-size "${BATCH_SIZE}"
        --upi-busy-reward-penalty "${UPI_BUSY_REWARD_PENALTY}"
        --resource-busy-reward-penalty "${RESOURCE_BUSY_REWARD_PENALTY}"
        --model-out "${model_out}"
        --eval-json "${eval_json}"
        --tensorboard-log "${out_dir}/tb"
    )

    printf "%q " "${cmd[@]}" > "${out_dir}/command.sh"
    echo >> "${out_dir}/command.sh"

    if ! "${cmd[@]}" > "${log_file}" 2>&1; then
        echo "[ERROR] Training command failed. Log tail:"
        tail -n 120 "${log_file}" || true
        exit 1
    fi

    [[ -f "${eval_json}" ]] || {
        tail -n 80 "${log_file}" || true
        echo "[ERROR] Missing eval_json: ${eval_json}" >&2
        exit 1
    }

    append_result_csv "${eval_json}" "${exp_name}" "${feature_set}"

    echo "[DONE] ${exp_name}"
    tail -n 60 "${log_file}" || true
}

print_config
[[ -f "${TRAIN_SCRIPT}" ]] || die "Missing ${TRAIN_SCRIPT}"
check_traces

for feature_set in "${FEATURE_SETS[@]}"; do
    run_one "${feature_set}"
done

write_summary

echo
echo "============================================================"
echo "All latency-only multi-pattern training jobs completed."
echo "CSV summary:      ${RESULT_CSV}"
echo "Markdown summary: ${SUMMARY_MD}"
echo "Experiment root:  ${OUT_ROOT}"
echo "============================================================"
