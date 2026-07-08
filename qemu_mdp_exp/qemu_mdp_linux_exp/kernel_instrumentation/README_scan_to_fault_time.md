# Kernel instrumentation for scan_to_fault_time

Vanilla Linux does not expose exact per-page `scan_to_fault_time` to userspace.

It exposes aggregate counters:

```text
/proc/vmstat:
  numa_pte_updates
  numa_hint_faults
  numa_hint_faults_local
  numa_pages_migrated
```

For exact MDP training we need instrumentation around:

```text
task_numa_work() / change_prot_numa()   # scan side
do_numa_page()                          # hint-fault side
```

## Event to collect

For every NUMA hint fault, collect:

```text
fault_time_ns
scan_time_ns
scan_to_fault_time_ns = fault_time_ns - scan_time_ns
faulting CPU
faulting CPU node
current page node
address or PFN
migration result
```

## Implementation plan

1. Add a small hash table keyed by PFN or sampled virtual address.
2. In the scan path, record `scan_time_ns`.
3. In `do_numa_page()`, lookup the scan timestamp.
4. Emit record to tracepoint/debugfs ring buffer.
5. Userspace collector reads the event stream and builds MDP state.

This is required because `/proc/vmstat` only gives aggregate `numa_hint_faults`, not the per-page latency that our MDP should learn from.
