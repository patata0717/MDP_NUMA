#!/bin/bash
set -euo pipefail

TAG="${TAG:-${1:-dynamic_test}}"
SCALE="${SCALE:-${2:-20}}"
OMP_THREADS="${OMP_THREADS:-${3:-4}}"

RESULT_ROOT="/mnt/hostshare/results_cem/${TAG}"
mkdir -p "${RESULT_ROOT}"

serial_log() {
    local msg="$*"

    set +e
    printf '%s\n' "$msg" > /dev/console 2>/dev/null
    printf '%s\n' "$msg" > /dev/ttyS0 2>/dev/null
    set -e

    printf '%s\n' "$msg"
}

echo "[DYN] run_dynamic_suite.sh"
echo "[DYN] TAG=${TAG}"
echo "[DYN] SCALE=${SCALE}"
echo "[DYN] OMP_THREADS=${OMP_THREADS}"

if [ -n "${MDP_WEIGHTS:-}" ]; then
    echo "[DYN] applying runtime weights"
    if [ -e /proc/mdp_numa_weights ]; then
        echo "${MDP_WEIGHTS}" > /proc/mdp_numa_weights
        echo "[DYN] current runtime weights:"
        cat /proc/mdp_numa_weights
    else
        echo "[DYN][WARN] /proc/mdp_numa_weights does not exist"
    fi
else
    echo "[DYN][WARN] MDP_WEIGHTS is empty; using existing kernel weights"
fi

echo "[DYN] kernel cmdline:"
cat /proc/cmdline


CMD_TIERS="$(cat /proc/cmdline | tr ' ' '\n' | sed -n 's/^mdp_numa_tiers=//p' | tail -1)"
if [ -z "${CMD_TIERS}" ]; then
    CMD_TIERS="0,0,1,2"
fi
export DYN_NODE_TIERS="${DYN_NODE_TIERS:-${CMD_TIERS}}"
echo "[DYN] DYN_NODE_TIERS=${DYN_NODE_TIERS}"

echo "[DYN] recent MDP dmesg:"
set +e
dmesg | grep "MDP_NUMA" | tail -20
set -e

BIN="/mnt/hostshare/shared_gapbs/dynamic_workloads/dynamic_numa_workload"

if [ ! -x "${BIN}" ]; then
    echo "[DYN][ERROR] missing executable ${BIN}"
    exit 1
fi

DYN_PHASE_MB="${DYN_PHASE_MB:-1024}"
DYN_RESIZE_MB="${DYN_RESIZE_MB:-2048}"
DYN_CPU_MB="${DYN_CPU_MB:-1024}"
DYN_ITERS="${DYN_ITERS:-8}"
DYN_CPU0="${DYN_CPU0:-0}"
DYN_CPU1="${DYN_CPU1:-2}"

BENCHES=(phase_switch working_set_resize cpu_shift)

for BENCH in "${BENCHES[@]}"; do
    case "${BENCH}" in
        phase_switch)
            MB="${DYN_PHASE_MB}"
            ;;
        working_set_resize)
            MB="${DYN_RESIZE_MB}"
            ;;
        cpu_shift)
            MB="${DYN_CPU_MB}"
            ;;
        *)
            MB="1024"
            ;;
    esac

    TIME_FILE="${RESULT_ROOT}/${TAG}_${BENCH}_time.txt"

    echo "===== Running dynamic ${BENCH} MB=${MB} iters=${DYN_ITERS} tag=${TAG} ====="

    serial_log "HOST_BENCH_START tag=${TAG} bench=${BENCH} scale=${SCALE} mb=${MB} iters=${DYN_ITERS}"

    set +e
    /usr/bin/time -f 'real_sec=%e user_sec=%U sys_sec=%S maxrss_kb=%M minor_faults=%R major_faults=%F voluntary_cs=%w involuntary_cs=%c' \
        -o "${TIME_FILE}" \
        env OMP_NUM_THREADS="${OMP_THREADS}" \
        "${BIN}" "${BENCH}" "${MB}" "${DYN_ITERS}" "${DYN_CPU0}" "${DYN_CPU1}" \
        > "${RESULT_ROOT}/${TAG}_${BENCH}_bench.log" 2>&1
    RC=$?
    set -e

    serial_log "HOST_BENCH_END tag=${TAG} bench=${BENCH} rc=${RC}"

    if [ -f "${TIME_FILE}" ]; then
        PROFILE="$(tr '\n' ' ' < "${TIME_FILE}")"
        serial_log "GUEST_PROFILE tag=${TAG} bench=${BENCH} ${PROFILE}"
    else
        serial_log "GUEST_PROFILE tag=${TAG} bench=${BENCH} missing_time_file=1"
    fi
done

echo "[DYN] saving final kernel dmesg logs"

set +e
dmesg > "${RESULT_ROOT}/${TAG}_dmesg_full.log"
dmesg | grep "MDP_NUMA" > "${RESULT_ROOT}/${TAG}_dmesg_mdp.log"
dmesg | grep "MDP_NUMA_INFER_WEIGHTS" > "${RESULT_ROOT}/${TAG}_infer_weights.log"
set -e

echo "[DYN] done"
