#!/usr/bin/env bash
# run_gapbs_rl_trace_per_core_omp.sh
#
# Generate GAPBS RL traces for different CPU/thread counts.
#
# For each benchmark and each core count C in CORES_LIST:
#   1. Set OMP_NUM_THREADS=C
#   2. Run drrun offline tracing with the same command form:
#        drrun -t drcachesim -offline -- ./bench -g <scale> -n <iters>
#   3. Rename trace directory to <bench>_<scale>_c<C>_trace
#   4. Run drcachesim -cores C
#   5. Split final_rl_sequence.txt into C CPU streams:
#        <bench>_<scale>_c<C>_cpu0.txt
#        ...
#        <bench>_<scale>_c<C>_cpu<C-1>.txt
#
# This avoids the wrong behavior of using one 4-thread trace and slicing it
# into 1/2/3-core traces. A c1 trace is generated from OMP_NUM_THREADS=1,
# c2 from OMP_NUM_THREADS=2, and so on.
#
# Usage:
#   cd ~/LINUX/gapbs
#   cp /mnt/data/process_trace_to_n_cpus.py .
#   chmod +x run_gapbs_rl_trace_per_core_omp.sh
#   ./run_gapbs_rl_trace_per_core_omp.sh
#
# Selected benchmarks:
#   ./run_gapbs_rl_trace_per_core_omp.sh bc pr
#
# tcsh override examples:
#   env CORES_LIST="1 2 3 4" ./run_gapbs_rl_trace_per_core_omp.sh pr
#   env GRAPH_SCALE=12 NUM_ITERS=1 CORES_LIST="1 2 4" ./run_gapbs_rl_trace_per_core_omp.sh bc

set -euo pipefail

GRAPH_SCALE="${GRAPH_SCALE:-10}"
NUM_ITERS="${NUM_ITERS:-1}"
CORES_LIST="${CORES_LIST:-1 2 3 4}"
LL_SIZE="${LL_SIZE:-8M}"

GAPBS_ROOT="${GAPBS_ROOT:-$(pwd)}"
DRRUN="${DRRUN:-${GAPBS_ROOT}/DynamoRIO-Linux-9.0.1/bin64/drrun}"
DR_BUILD="${DR_BUILD:-${GAPBS_ROOT}/DR_Source/build}"
DRCACHESIM="${DRCACHESIM:-${DR_BUILD}/clients/bin64/drcachesim}"
PROCESSOR="${PROCESSOR:-${GAPBS_ROOT}/process_trace_to_n_cpus.py}"

RL_TRACE_DIR="${RL_TRACE_DIR:-${GAPBS_ROOT}/../memory_tiering_rl/trace}"

# If 1, fail when fewer active CPU streams than requested are generated.
REQUIRE_ACTIVE_CORES="${REQUIRE_ACTIVE_CORES:-1}"

# OMP settings applied for every C.
OMP_DYNAMIC_VALUE="${OMP_DYNAMIC_VALUE:-FALSE}"
OMP_PROC_BIND_VALUE="${OMP_PROC_BIND_VALUE:-TRUE}"
OMP_PLACES_VALUE="${OMP_PLACES_VALUE:-cores}"
OMP_MAX_ACTIVE_LEVELS_VALUE="${OMP_MAX_ACTIVE_LEVELS_VALUE:-1}"
OMP_DISPLAY_ENV_VALUE="${OMP_DISPLAY_ENV_VALUE:-FALSE}"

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
    echo " GAPBS RL trace batch: per-core OMP trace generation"
    echo "============================================================"
    echo "GAPBS_ROOT            = ${GAPBS_ROOT}"
    echo "DRRUN                 = ${DRRUN}"
    echo "DR_BUILD              = ${DR_BUILD}"
    echo "DRCACHESIM            = ${DRCACHESIM}"
    echo "PROCESSOR             = ${PROCESSOR}"
    echo "RL_TRACE_DIR          = ${RL_TRACE_DIR}"
    echo "GRAPH_SCALE           = ${GRAPH_SCALE}"
    echo "NUM_ITERS             = ${NUM_ITERS}"
    echo "LL_SIZE               = ${LL_SIZE}"
    echo "CORES_LIST            = ${CORES_LIST}"
    echo "REQUIRE_ACTIVE_CORES  = ${REQUIRE_ACTIVE_CORES}"
    echo "OMP_DYNAMIC           = ${OMP_DYNAMIC_VALUE}"
    echo "OMP_PROC_BIND         = ${OMP_PROC_BIND_VALUE}"
    echo "OMP_PLACES            = ${OMP_PLACES_VALUE}"
    echo "OMP_MAX_ACTIVE_LEVELS = ${OMP_MAX_ACTIVE_LEVELS_VALUE}"
    echo "OMP_DISPLAY_ENV       = ${OMP_DISPLAY_ENV_VALUE}"
    echo "============================================================"
}

apply_omp_env_for_cores() {
    local cores="$1"

    export OMP_NUM_THREADS="${cores}"
    export OMP_DYNAMIC="${OMP_DYNAMIC_VALUE}"
    export OMP_PROC_BIND="${OMP_PROC_BIND_VALUE}"
    export OMP_PLACES="${OMP_PLACES_VALUE}"
    export OMP_MAX_ACTIVE_LEVELS="${OMP_MAX_ACTIVE_LEVELS_VALUE}"
    export OMP_DISPLAY_ENV="${OMP_DISPLAY_ENV_VALUE}"

    # Avoid old affinity variables silently restricting OpenMP to fewer CPUs.
    unset GOMP_CPU_AFFINITY || true
    unset KMP_AFFINITY || true
    unset KMP_HW_SUBSET || true
}

run_drrun_for_core_count() {
    local bench="$1"
    local cores="$2"

    local args="${BENCH_ARGS[$bench]:-"-g ${GRAPH_SCALE} -n ${NUM_ITERS}"}"
    local bench_bin="${GAPBS_ROOT}/${bench}"
    local trace_name="${bench}_${GRAPH_SCALE}_c${cores}_trace"
    local trace_dir="${GAPBS_ROOT}/${trace_name}"
    local log_dir="${GAPBS_ROOT}/trace_logs/${bench}/c${cores}"

    mkdir -p "${log_dir}"
    check_path "${bench_bin}"

    apply_omp_env_for_cores "${cores}"

    echo
    echo "------------------------------------------------------------"
    echo "[${bench} c${cores}] OMP environment for drrun"
    echo "------------------------------------------------------------"
    echo "OMP_NUM_THREADS       = ${OMP_NUM_THREADS}"
    echo "OMP_DYNAMIC           = ${OMP_DYNAMIC}"
    echo "OMP_PROC_BIND         = ${OMP_PROC_BIND}"
    echo "OMP_PLACES            = ${OMP_PLACES}"
    echo "OMP_MAX_ACTIVE_LEVELS = ${OMP_MAX_ACTIVE_LEVELS}"
    echo "OMP_DISPLAY_ENV       = ${OMP_DISPLAY_ENV}"

    echo "[${bench} c${cores}] Remove old trace dir and drmemtrace leftovers"
    rm -rf "${trace_dir}"
    rm -rf "${GAPBS_ROOT}/drmemtrace.${bench}."*.dir 2>/dev/null || true

    echo "[${bench} c${cores}] Run drrun offline tracing"
    (
        cd "${GAPBS_ROOT}"
        "${DRRUN}" -t drcachesim -offline -- "./${bench}" ${args}
    ) > "${log_dir}/01_drrun.log" 2>&1

    local new_dir
    new_dir="$(find_new_trace_dir "${bench}")"
    if [[ -z "${new_dir}" ]]; then
        echo "[${bench} c${cores}] drrun log tail:"
        tail -n 120 "${log_dir}/01_drrun.log" || true
        die "[${bench} c${cores}] Could not find drmemtrace.${bench}.*.dir"
    fi

    echo "[${bench} c${cores}] Move ${new_dir} -> ${trace_dir}"
    mv "${new_dir}" "${trace_dir}"
}

run_drcachesim_and_process() {
    local bench="$1"
    local cores="$2"

    local trace_name="${bench}_${GRAPH_SCALE}_c${cores}_trace"
    local prefix="${bench}_${GRAPH_SCALE}_c${cores}"
    local log_dir="${GAPBS_ROOT}/trace_logs/${bench}/c${cores}"

    mkdir -p "${log_dir}"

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

    echo "[${bench} c${cores}] drcachesim core summary:"
    grep -E "^Core #[0-9]+ \(" "${log_dir}/02_drcachesim.log" || true

    echo "[${bench} c${cores}] processor summary:"
    tail -n 50 "${log_dir}/03_process.log" || true

    if [[ "${REQUIRE_ACTIVE_CORES}" == "1" ]]; then
        python - "${RL_TRACE_DIR}/${prefix}_metadata.json" "${cores}" <<'PY'
import json
import sys

metadata_path = sys.argv[1]
cores = int(sys.argv[2])

with open(metadata_path) as f:
    m = json.load(f)

active = m.get("active_misses_per_cpu", [])
missing = [i for i, cnt in enumerate(active) if int(cnt) == 0]

if len(active) != cores:
    raise SystemExit(f"[ERROR] metadata active_misses_per_cpu length {len(active)} != cores {cores}")

if missing:
    raise SystemExit(
        f"[ERROR] Missing active traces for CPUs {missing}. "
        f"active_misses_per_cpu={active}. "
        f"Check OMP_NUM_THREADS, CPU affinity, or benchmark parallelism."
    )
PY
    fi

    # Backward compatibility for old 2-core trainer.
    if [[ "${cores}" == "2" ]]; then
        cp "${RL_TRACE_DIR}/${prefix}_cpu0.txt" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_cpu0.txt"
        cp "${RL_TRACE_DIR}/${prefix}_cpu1.txt" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_cpu1.txt"
        cp "${RL_TRACE_DIR}/${prefix}_metadata.json" "${RL_TRACE_DIR}/${bench}_${GRAPH_SCALE}_metadata.json"
    fi
}

run_one_core_count() {
    local bench="$1"
    local cores="$2"

    run_drrun_for_core_count "${bench}" "${cores}"
    run_drcachesim_and_process "${bench}" "${cores}"
}

run_one_benchmark() {
    local bench="$1"

    echo
    echo "============================================================"
    echo "[${bench}] Start"
    echo "============================================================"

    for cores in ${CORES_LIST}; do
        run_one_core_count "${bench}" "${cores}"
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
