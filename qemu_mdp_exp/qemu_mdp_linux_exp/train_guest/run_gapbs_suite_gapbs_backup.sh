#!/bin/bash
set -euo pipefail

# Prefer environment variables from current_job.env.
# Fall back to positional arguments for backward compatibility.
TAG="${TAG:-${1:-test}}"
SCALE="${SCALE:-${2:-18}}"
OMP_THREADS="${OMP_THREADS:-${3:-4}}"

RESULT_ROOT="/mnt/hostshare/results_cem/${TAG}"
mkdir -p "${RESULT_ROOT}"

SERIAL_DEV="/dev/ttyS0"

serial_log() {
    local msg="$*"
    # This goes to host-side qemu-serial-*.log through QEMU -serial file:...
    echo "$msg" > "${SERIAL_DEV}" 2>/dev/null || true
    # This also goes to autorun_console.log for debugging.
    echo "$msg"
}

serial_log "[MDP] run_gapbs_suite.sh"
serial_log "[MDP] TAG=${TAG}"
serial_log "[MDP] SCALE=${SCALE}"
serial_log "[MDP] OMP_THREADS=${OMP_THREADS}"

if [ -n "${MDP_WEIGHTS:-}" ]; then
    serial_log "[MDP] applying runtime weights"
    if [ ! -e /proc/mdp_numa_weights ]; then
        serial_log "[MDP][ERROR] /proc/mdp_numa_weights does not exist"
        exit 1
    fi
    echo "${MDP_WEIGHTS}" > /proc/mdp_numa_weights
    serial_log "[MDP] current runtime weights:"
    cat /proc/mdp_numa_weights || true
else
    serial_log "[MDP][WARN] MDP_WEIGHTS is empty; using existing kernel weights"
fi

serial_log "[MDP] kernel cmdline:"
cat /proc/cmdline || true

serial_log "[MDP] FINAL weights before GAPBS:"
if [ -e /proc/mdp_numa_weights ]; then
    cat /proc/mdp_numa_weights || true
else
    serial_log "[MDP][ERROR] /proc/mdp_numa_weights does not exist"
fi

serial_log "[MDP] recent MDP dmesg:"
dmesg | grep "MDP_NUMA" | tail -20 || true

cd /root/mdp_exp

BENCHES=(bc bfs cc cc_sv pr pr_spmv sssp tc)

for BENCH in "${BENCHES[@]}"; do
    TRIALS=1
    if [ "${BENCH}" = "pr" ] || [ "${BENCH}" = "pr_spmv" ]; then
        TRIALS=5
    fi

    TIME_FILE="${RESULT_ROOT}/${TAG}_${BENCH}_time.txt"

    echo "===== Running ${BENCH} scale=${SCALE} trials=${TRIALS} tag=${TAG} ====="

    # Official host-side timer starts when the host receives this marker.
    serial_log "HOST_BENCH_START tag=${TAG} bench=${BENCH} scale=${SCALE} trials=${TRIALS}"

    set +e
    /root/mdp_exp/run_gapbs_collect_v2.py \
      --tag "${TAG}_${BENCH}" \
      --mode 1 \
      --interval 1 \
      --out "${RESULT_ROOT}/${TAG}_${BENCH}_state.jsonl" \
      --summary "${RESULT_ROOT}/${TAG}_${BENCH}_summary.json" \
      --bench-log "${RESULT_ROOT}/${TAG}_${BENCH}_bench.log" \
      --cmd "/usr/bin/time -f 'real_sec=%e user_sec=%U sys_sec=%S maxrss_kb=%M minor_faults=%R major_faults=%F voluntary_cs=%w involuntary_cs=%c' -o ${TIME_FILE} env OMP_NUM_THREADS=${OMP_THREADS} /root/mdp_exp/run_gapbs_env.sh /mnt/hostshare/shared_gapbs/gapbs/${BENCH} -g ${SCALE} -n ${TRIALS}"
    RC=$?
    set -e

    # Official host-side timer stops when the host receives this marker.
    serial_log "HOST_BENCH_END tag=${TAG} bench=${BENCH} rc=${RC}"

    # Auxiliary profiling only. This is NOT the official runtime.
    if [ -f "${TIME_FILE}" ]; then
        PROFILE="$(tr '\n' ' ' < "${TIME_FILE}")"
        serial_log "GUEST_PROFILE tag=${TAG} bench=${BENCH} ${PROFILE}"
    else
        serial_log "GUEST_PROFILE tag=${TAG} bench=${BENCH} missing_time_file=1"
    fi

done

# Keep old guest-side JSON for debugging/backward compatibility only.
# cem_kernel_train_host_timing.py will NOT use this guest JSON as the official reward.
python3 - <<PY
import json, math, pathlib

root = pathlib.Path("${RESULT_ROOT}")
tag = "${TAG}"
benches = ["bc", "bfs", "cc", "cc_sv", "pr", "pr_spmv", "sssp", "tc"]
runtimes = {}
failed = []
profiles = {}

for b in benches:
    f = root / f"{tag}_{b}_summary.json"
    try:
        d = json.load(open(f))
        if d.get("returncode") != 0:
            failed.append(b)
        runtimes[b] = float(d.get("runtime_sec", 999999))
    except Exception:
        failed.append(b)
        runtimes[b] = 999999.0

    tf = root / f"{tag}_{b}_time.txt"
    if tf.exists():
        profiles[b] = tf.read_text().strip()

geomean = math.exp(sum(math.log(max(runtimes[b], 1e-9)) for b in benches) / len(benches))
suite = {
    "tag": tag,
    "note": "Guest-side runtime only; official score is host-side serial marker timing.",
    "benchmarks": benches,
    "runtimes": runtimes,
    "guest_profiles": profiles,
    "failed": sorted(set(failed)),
    "runtime_geomean": geomean,
    "reward": -geomean,
}
json.dump(suite, open(root / f"{tag}_suite_summary.json", "w"), indent=2)
print(json.dumps(suite, indent=2))
PY

serial_log "[MDP] saving final kernel dmesg logs"
dmesg > "${RESULT_ROOT}/${TAG}_dmesg_full.log" || true
dmesg | grep "MDP_NUMA" > "${RESULT_ROOT}/${TAG}_dmesg_mdp.log" || true
dmesg | grep "MDP_NUMA_INFER_WEIGHTS" > "${RESULT_ROOT}/${TAG}_infer_weights.log" || true

serial_log "[MDP] final MDP inference weight log:"
cat "${RESULT_ROOT}/${TAG}_infer_weights.log" || true
