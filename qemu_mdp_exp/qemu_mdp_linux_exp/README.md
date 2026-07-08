# QEMU Linux MDP Memory-Tiering Experiment

This package gives you a runnable QEMU/Linux experiment skeleton.

It does **not** run QEMU inside ChatGPT. Run the scripts on your host machine / vlsilab.

## Default QEMU NUMA topology

```text
node0: CPU0-1 + DRAM-like memory, 2G
node1: CPU2-3 + DRAM-like memory, 2G
node2: memory-only CXL-like node, 1G
node3: memory-only PMEM-like node, 1G
```

Distance matrix:

```text
      n0  n1  n2  n3
n0    10  21  17  32
n1    21  10  28  32
n2    17  28  10  28
n3    32  32  28  10
```

## Flow

```text
host/01_download_linux.sh
host/02_config_build_kernel.sh
host/03_run_qemu_numa.sh
    ↓ QEMU guest
guest/run_collect_workload.sh
guest/collect_mdp_signals.py
    ↓ mdp_signal_log.jsonl
guest/mdp_infer_from_signals.py
    ↓ loads model.pt and prints MDP action
```

## Important limitation

Vanilla Linux gives useful NUMA counters and topology information, but it does **not** expose exact per-page `scan_to_fault_time` to userspace.

Vanilla signal available:

```text
node count
CPU list per node
node distance matrix
node meminfo
/proc/vmstat numa counters
```

Exact signal needing kernel instrumentation:

```text
scan_to_fault_time per page
faulting CPU
page node
selected migration target
```

See:

```text
kernel_instrumentation/README_scan_to_fault_time.md
```
