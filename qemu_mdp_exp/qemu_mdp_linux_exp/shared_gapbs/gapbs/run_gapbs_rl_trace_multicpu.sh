#!/usr/bin/env bash
# run_gapbs_rl_trace_multicpu.sh
#
# Generate GAPBS DynamoRIO offline traces once per benchmark, then run
# drcachesim with -cores 1,2,3,4 and split each final_rl_sequence.txt into
# exactly N per-CPU trace files:
#
#   <bench>_10_c1_cpu0.txt
#
#   <bench>_10_c2_cpu0.txt
#   <bench>_10_c2_cpu1.txt
#
#   <bench>_10_c3_cpu0.txt
#   <bench>_10_c3_cpu1.txt
#   <bench>_10_c3_cpu2.txt
#
#   <bench>_10_c4_cpu0.txt
#   <bench>_10_c4_cpu1.txt
#   <bench>_10_c4_cpu2.txt
#   <bench>_10_c4_cpu3.txt
#
# Usage:
#   cd ~/LINUX/gapbs
#   chmod +x run_gapbs_rl_trace_multicpu.sh
#   ./run_gapbs_rl_trace_multicpu.sh
#
# Selected benchmarks:
#   ./run_gapbs_rl_trace_multicpu.sh bc bfs pr
#
# tcsh override example:
#   env CORES_LIST="1 2 3 4" OMP_NUM_THREADS=4 ./run_gapbs_rl_trace_multicpu.sh bc
#
# Notes:
# - The drrun command form is unchanged:
#       drrun -t drcachesim -offline -- ./bench -g 10 -n 1
# - To get 4 real application worker TIDs, the benchmark should run with
#   OMP_NUM_THREADS=4. This script sets that by default.
# - drcachesim -cores N does not create application threads by itself. It
#   simulates N hardware cores using the offline trace.

set -euo pipefail

GRAPH_SCALE="${GRAPH_SCALE:-10}"
NUM_ITERS="${NUM_ITERS:-1}"
LL_SIZE="${LL_SIZE:-8M}"
CORES_LIST="${CORES_LIST:-1 2 3 4}"

GAPBS_ROOT="${GAPBS_ROOT:-$(pwd)}"
DRRUN="${DRRUN:-${GAPBS_ROOT}/DynamoRIO-Linux-9.0.1/bin64/drrun}"
DR_BUILD="${DR_BUILD:-${GAPBS_ROOT}/DR_Source/build}"
DRCACHESIM="${DRCACHESIM:-${DR_BUILD}/clients/bin64/drcachesim}"
PROCESSOR="${PROCESSOR:-${GAPBS_ROOT}/process_trace_to_n_cpus.py}"

RL_TRACE_DIR="${RL_TRACE_DIR:-${GAPBS_ROOT}/../memory_tiering_rl/trace}"

DEFAULT_BENCHES=(bc bfs cc cc_sv pr pr_spmv sssp tc)

declare -A BENCH_ARGS
BENCH_ARGS[bc]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[bfs]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[cc]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[cc_sv]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[pr]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[pr_spmv]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[sssp]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"
BENCH_ARGS[tc]="-g ${GRAPH_SCALE} -n ${NUM_ITERS}"

# For 1/2/3/4 CPU traces, default to 4 OpenMP threads so the offline trace can
# contain enough worker TIDs. User can override this with env OMP_NUM_THREADS=...
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
export OMP_DYNAMIC="${OMP_DYNAMIC:-FALSE}"
export OMP_PROC_BIND="${OMP_PROC_BIND:-TRUE}"
export OMP_PLACES="${OMP_PLACES:-cores}"
export OMP_MAX_ACTIVE_LEVELS="${OMP_MAX_ACTIVE_LEVELS:-1}"

export MKL_NUM_THREADS="${MKL_NUM_THREADS:-1}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
export BLIS_NUM_THREADS="${BLIS_NUM_THREADS:-1}"
export NUMEXPR_NUM_THREADS="${NUMEXPR_NUM_THREADS:-1}"

die() {
    echo "[ERROR] $*" >&2
    exit 1
}

check_path() {
    [[ -e "$1" ]] || die "Missing required path: $1"
}

find_new_trace_dir() {
    local bench="$1"
    find "${GAPBS_ROOT}" -maxdepth 1 -type d -name "drmemtrace.${bench}.*.dir" | sort | tail -n 1
}

print_config() {
    echo "============================================================"
    echo " GAPBS RL trace batch: multi-CPU output"
    echo "============================================================"
    echo "GAPBS_ROOT      = ${GAPBS_ROOT}"
    echo "DRRUN           = ${DRRUN}"
    echo "DR_BUILD        = ${DR_BUILD}"
    echo "DRCACHESIM      = ${DRCACHESIM}"
    echo "PROCESSOR       = ${PROCESSOR}"
    echo "RL_TRACE_DIR    = ${RL_TRACE_DIR}"
    echo "GRAPH_SCALE     = ${GRAPH_SCALE}"
    echo "NUM_ITERS       = ${NUM_ITERS}"
    echo "LL_SIZE         = ${LL_SIZE}"
    echo "CORES_LIST      = ${CORES_LIST}"
    echo "OMP_NUM_THREADS = ${OMP_NUM_THREADS}"
    echo "OMP_PROC_BIND   = ${OMP_PROC_BIND}"
    echo "OMP_PLACES      = ${OMP_PLACES}"
    echo "============================================================"
}

run_drrun_once() {
    local bench="$1"
    local args="${BENCH_ARGS[$bench]:-"-g ${GRAPH_SCALE} -n ${NUM_ITERS}"}"
    local bench_bin="${GAPBS_ROOT}/${bench}"
    local trace_name="${bench}_${GRAPH_SCALE}_trace"
    local trace_dir="${GAPBS_ROOT}/${trace_name}"
    local log_dir="${GAPBS_ROOT}/trace_logs/${bench}"

    mkdir -p "${log_dir}"
    check_path "${bench_bin}"

    echo "[${bench}] Remove old trace dir and old drmemtrace leftovers"
    rm -rf "${trace_dir}"
    rm -rf "${GAPBS_ROOT}/drmemtrace.${bench}."*.dir 2>/dev/null || true

    echo "[${bench}] Run drrun offline tracing once"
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
}

run_drcachesim_for_core_count() {
    local bench="$1"
    local cores="$2"
    local trace_name="${bench}_${GRAPH_SCALE}_trace"
    local prefix="${bench}_${GRAPH_SCALE}_c${cores}"
    local log_dir="${GAPBS_ROOT}/trace_logs/${bench}/c${cores}"

    mkdir -p "${log_dir}"

    echo
    echo "[${bench} c${cores}] Clear old DR build outputs"
    rm -f "${DR_BUILD}/final_rl_sequence.txt"
    rm -f "${DR_BUILD}/padded_cpu"*.txt 2>/dev/null || true
    rm -f "${DR_BUILD}/master_cpu"*.txt 2>/dev/null || true

    echo "[${bench} c${cores}] Run drcachesim -cores ${cores}"
    (
        cd "${DR_BUILD}"
        "${DRCACHESIM}" -indir "../../${trace_name}" -cores "${cores}" -LL_size "${LL_SIZE}"
    ) > "${log_dir}/02_drcachesim.log" 2>&1

    check_path "${DR_BUILD}/final_rl_sequence.txt"

    echo "[${bench} c${cores}] Split final_rl_sequence.txt into ${cores} CPU streams"
    python "${PROCESSOR}" \
        --input "${DR_BUILD}/final_rl_sequence.txt" \
        --cores "${cores}" \
        --out-dir "${RL_TRACE_DIR}" \
        --prefix "${prefix}" \
        --tid-policy top \
        > "${log_dir}/03_process.log" 2>&1

    check_path "${RL_TRACE_DIR}/${prefix}_metadata.json"

    cp "${DR_BUILD}/final_rl_sequence.txt" "${RL_TRACE_DIR}/${prefix}_final_rl_sequence.txt"

    echo "[${bench} c${cores}] processor summary:"
    tail -n 40 "${log_dir}/03_process.log" || true

    # Backward compatibility: keep old 2-core names for current trainer.
    if [[ "${cores}" == "2" ]]; then
        cp "${RL_TRACE_DIR}/${prefix}_cpu0.txt" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_cpu0.txt"
        cp "${RL_TRACE_DIR}/${prefix}_cpu1.txt" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_cpu1.txt"
        cp "${RL_TRACE_DIR}/${prefix}_metadata.json" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_metadata.json"
    fi
}

run_one_benchmark() {
    local bench="$1"

    echo
    echo "============================================================"
    echo "[${bench}] Start"
    echo "============================================================"

    run_drrun_once "${bench}"

    for cores in ${CORES_LIST}; do
        run_drcachesim_for_core_count "${bench}" "${cores}"
    done

    echo "[${bench}] Done"
}

check_path "${DRRUN}"
check_path "${DR_BUILD}"
check_path "${DRCACHESIM}"
check_path "${PROCESSOR}"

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
