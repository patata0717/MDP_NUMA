#!/usr/bin/env bash
set -euo pipefail

WORKLOAD="${1:-}"
SAMPLES="${SAMPLES:-60}"
INTERVAL="${INTERVAL:-1}"

if [[ -z "${WORKLOAD}" ]]; then
    echo "[ERROR] Usage: bash run_collect_workload.sh \"./your_workload args\"" >&2
    exit 1
fi

echo "[setup] enable automatic NUMA balancing"
echo 1 > /proc/sys/kernel/numa_balancing || true
cat /proc/sys/kernel/numa_balancing || true

echo "[info] NUMA topology"
numactl -H | tee numactl_H.txt || true
cat /sys/devices/system/node/node*/distance || true

echo "[info] vmstat before"
grep numa /proc/vmstat | tee vmstat_before.txt || true

echo "[collect] start collector"
python3 collect_mdp_signals.py --out mdp_signal_log.jsonl --interval "${INTERVAL}" --samples "${SAMPLES}" &
COLLECT_PID=$!

sleep 1

echo "[workload] ${WORKLOAD}"
bash -lc "${WORKLOAD}" | tee workload.log || true

echo "[collect] wait collector"
wait "${COLLECT_PID}" || true

echo "[info] vmstat after"
grep numa /proc/vmstat | tee vmstat_after.txt || true

echo "[done] wrote mdp_signal_log.jsonl"
