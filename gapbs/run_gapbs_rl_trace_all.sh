#!/usr/bin/env bash
# run_gapbs_rl_trace_all.sh
#
# Automate:
#   GAPBS benchmark
#   -> DynamoRIO offline drmemtrace
#   -> rename trace directory to <bench>_10_trace
#   -> DR_Source/build/clients/bin64/drcachesim
#   -> finalize_traces.py
#   -> analyze_traces.py
#   -> copy outputs to memory_tiering_rl/trace
#
# Usage:
#   cd ~/LINUX/gapbs
#   chmod +x run_gapbs_rl_trace_all.sh
#   ./run_gapbs_rl_trace_all.sh
#
# Run selected benchmarks only:
#   ./run_gapbs_rl_trace_all.sh bc bfs pr
#
# Change graph scale or iterations:
#   GRAPH_SCALE=12 NUM_ITERS=1 ./run_gapbs_rl_trace_all.sh bc
#
# Notes:
# - This assumes most GAPBS binaries accept: -g <scale> -n <iters>
# - If one benchmark needs special arguments, edit the BENCH_ARGS section.
# - The script removes final_rl_sequence.txt before each benchmark because
#   your drcachesim wiretap writes in append mode.

set -euo pipefail

# -----------------------------
# User configuration
# -----------------------------
GRAPH_SCALE="${GRAPH_SCALE:-10}"
NUM_ITERS="${NUM_ITERS:-1}"
CORES="${CORES:-2}"
LL_SIZE="${LL_SIZE:-8M}"

GAPBS_ROOT="${GAPBS_ROOT:-$(pwd)}"
DRRUN="${DRRUN:-${GAPBS_ROOT}/DynamoRIO-Linux-9.0.1/bin64/drrun}"
DR_BUILD="${DR_BUILD:-${GAPBS_ROOT}/DR_Source/build}"
DRCACHESIM="${DRCACHESIM:-${DR_BUILD}/clients/bin64/drcachesim}"

# From ~/LINUX/gapbs, this becomes ~/LINUX/memory_tiering_rl/trace
RL_TRACE_DIR="${RL_TRACE_DIR:-${GAPBS_ROOT}/../memory_tiering_rl/trace}"

DEFAULT_BENCHES=(bc bfs cc cc_sv pr pr_spmv sssp tc)

# -----------------------------
# Benchmark arguments
# -----------------------------
# Most GAPBS kernels accept -g and -n. If converter does not, change it here.
declare -A BENCH_ARGS
BENCH_ARGS[bc]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[bfs]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[cc]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[cc_sv]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[pr]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[pr_spmv]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[sssp]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[tc]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"

# -----------------------------
# OpenMP settings for controlled 2-thread trace
# -----------------------------
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-2}"
export OMP_DYNAMIC="${OMP_DYNAMIC:-FALSE}"
export OMP_PROC_BIND="${OMP_PROC_BIND:-TRUE}"
export OMP_PLACES="${OMP_PLACES:-cores}"
export OMP_MAX_ACTIVE_LEVELS="${OMP_MAX_ACTIVE_LEVELS:-1}"

# Avoid hidden library oversubscription if linked libraries use threading.
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-1}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
export BLIS_NUM_THREADS="${BLIS_NUM_THREADS:-1}"
export NUMEXPR_NUM_THREADS="${NUMEXPR_NUM_THREADS:-1}"

die() {
    echo "[ERROR] $*" >&2
    exit 1
}

check_file() {
    [[ -e "$1" ]] || die "Missing required path: $1"
}

find_new_trace_dir() {
    local bench="$1"
    find "${GAPBS_ROOT}" -maxdepth 1 -type d -name "drmemtrace.${bench}.*.dir" | sort | tail -n 1
}

print_config() {
    echo "============================================================"
    echo " GAPBS RL trace batch"
    echo "============================================================"
    echo "GAPBS_ROOT      = ${GAPBS_ROOT}"
    echo "DRRUN           = ${DRRUN}"
    echo "DR_BUILD        = ${DR_BUILD}"
    echo "DRCACHESIM      = ${DRCACHESIM}"
    echo "RL_TRACE_DIR    = ${RL_TRACE_DIR}"
    echo "GRAPH_SCALE     = ${GRAPH_SCALE}"
    echo "NUM_ITERS       = ${NUM_ITERS}"
    echo "CORES           = ${CORES}"
    echo "LL_SIZE         = ${LL_SIZE}"
    echo "OMP_NUM_THREADS = ${OMP_NUM_THREADS}"
    echo "OMP_PROC_BIND   = ${OMP_PROC_BIND}"
    echo "OMP_PLACES      = ${OMP_PLACES}"
    echo "============================================================"
}

run_one_benchmark() {
    local bench="$1"
    local args="${BENCH_ARGS[$bench]:-"-g ${GRAPH_SCALE} -n ${NUM_ITERS}"}"
    local bench_bin="${GAPBS_ROOT}/${bench}"
    local trace_name="${bench}_${GRAPH_SCALE}_trace"
    local trace_dir="${GAPBS_ROOT}/${trace_name}"
    local log_dir="${GAPBS_ROOT}/trace_logs/${bench}"

    mkdir -p "${log_dir}"

    echo
    echo "============================================================"
    echo "[${bench}] Start"
    echo "============================================================"
    echo "[${bench}] args: ${args}"

    check_file "${bench_bin}"

    echo "[${bench}] Remove old trace dir and old drmemtrace leftovers"
    rm -rf "${trace_dir}"
    rm -rf "${GAPBS_ROOT}/drmemtrace.${bench}."*.dir 2>/dev/null || true

    echo "[${bench}] Run drrun offline tracing"
    (
        cd "${GAPBS_ROOT}"
        "${DRRUN}" -t drcachesim -offline -- "./${bench}" ${args}
    ) > "${log_dir}/01_drrun.log" 2>&1

    local new_dir
    new_dir="$(find_new_trace_dir "${bench}")"
    if [[ -z "${new_dir}" ]]; then
        echo "[${bench}] drrun log tail:"
        tail -n 80 "${log_dir}/01_drrun.log" || true
        die "[${bench}] Could not find drmemtrace.${bench}.*.dir"
    fi

    echo "[${bench}] Move ${new_dir} -> ${trace_dir}"
    mv "${new_dir}" "${trace_dir}"

    echo "[${bench}] Clear old DR build outputs"
    rm -f "${DR_BUILD}/final_rl_sequence.txt"
    rm -f "${DR_BUILD}/padded_cpu0.txt" "${DR_BUILD}/padded_cpu1.txt"
    rm -f "${DR_BUILD}/master_cpu0.txt" "${DR_BUILD}/master_cpu1.txt"

    echo "[${bench}] Run drcachesim, generate final_rl_sequence.txt"
    (
        cd "${DR_BUILD}"
        "${DRCACHESIM}" -indir "../../${trace_name}" -cores "${CORES}" -LL_size "${LL_SIZE}"
    ) > "${log_dir}/02_drcachesim.log" 2>&1

    check_file "${DR_BUILD}/final_rl_sequence.txt"

    echo "[${bench}] TID counts:"
    awk '{cnt[$1]++} END {for (tid in cnt) print tid, cnt[tid]}'         "${DR_BUILD}/final_rl_sequence.txt" | sort -k2 -nr | tee "${log_dir}/tid_counts.txt"

    echo "[${bench}] Run finalize_traces.py"
    (
        cd "${DR_BUILD}"
        python finalize_traces.py
    ) > "${log_dir}/03_finalize.log" 2>&1

    check_file "${DR_BUILD}/padded_cpu0.txt"
    check_file "${DR_BUILD}/padded_cpu1.txt"

    echo "[${bench}] Run analyze_traces.py"
    (
        cd "${DR_BUILD}"
        python analyze_traces.py
    ) > "${log_dir}/04_analyze.log" 2>&1

    check_file "${DR_BUILD}/master_cpu0.txt"
    check_file "${DR_BUILD}/master_cpu1.txt"

    echo "[${bench}] Copy outputs to ${RL_TRACE_DIR}"
    mkdir -p "${RL_TRACE_DIR}"

    cp "${DR_BUILD}/final_rl_sequence.txt" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_final_rl_sequence.txt"
    cp "${DR_BUILD}/padded_cpu0.txt" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_padded_cpu0.txt"
    cp "${DR_BUILD}/padded_cpu1.txt" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_padded_cpu1.txt"
    cp "${DR_BUILD}/master_cpu0.txt" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_master_cpu0.txt"
    cp "${DR_BUILD}/master_cpu1.txt" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_master_cpu1.txt"

    # Convenient PPO input names.
    cp "${DR_BUILD}/master_cpu0.txt" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_cpu0.txt"
    cp "${DR_BUILD}/master_cpu1.txt" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_cpu1.txt"

    echo "[${bench}] finalize summary:"
    tail -n 24 "${log_dir}/03_finalize.log" || true

    echo "[${bench}] analyze summary:"
    tail -n 24 "${log_dir}/04_analyze.log" || true

    echo "[${bench}] Done"
}

# -----------------------------
# Main
# -----------------------------
check_file "${DRRUN}"
check_file "${DR_BUILD}"
check_file "${DRCACHESIM}"
check_file "${DR_BUILD}/finalize_traces.py"
check_file "${DR_BUILD}/analyze_traces.py"

mkdir -p "${RL_TRACE_DIR}"
mkdir -p "${GAPBS_ROOT}/trace_logs"

print_config

if [[ "$#" -gt 0 ]]; then
    BENCHES=("$@")
else
    BENCHES=("${DEFAULT_BENCHES[@]}")
fi

for bench in "${BENCHES[@]}"; do
    run_one_benchmark "${bench}"
done

echo
echo "============================================================"
echo "All requested benchmarks completed."
echo "Output traces: ${RL_TRACE_DIR}"
echo "Logs:          ${GAPBS_ROOT}/trace_logs"
echo "============================================================"
