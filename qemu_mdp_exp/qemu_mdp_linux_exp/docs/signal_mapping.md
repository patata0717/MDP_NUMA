# Signal mapping: Linux/QEMU -> MDP state

| MDP field | Linux source | Vanilla available? | Notes |
|---|---|---:|---|
| node count | `/sys/devices/system/node/node*` | yes | NUMA nodes visible in guest |
| CPU list per node | `/sys/devices/system/node/node*/cpulist` | yes | CPU-domain mapping |
| SLIT distance | `/sys/devices/system/node/node*/distance` | yes | QEMU `-numa dist` appears here |
| node capacity/free | `/sys/devices/system/node/node*/meminfo` | yes | used/free ratio |
| tier type | manual QEMU config / HMAT if available | partial | for this setup: node0/1 DRAM, node2 CXL-like, node3 PMEM-like |
| UPI/cross-domain | derived from CPU-domain mapping | yes | memory-only nodes treated as shared/cross-domain |
| PTE scan counter | `/proc/vmstat` `numa_pte_updates` | yes | aggregate only |
| hint fault counter | `/proc/vmstat` `numa_hint_faults` | yes | aggregate only |
| migrated pages | `/proc/vmstat` `numa_pages_migrated` | yes | aggregate only |
| scan_to_fault_time | kernel instrumentation | no | required for final exact training |
| per-page hotness | kernel instrumentation / DAMON | no/partial | final should use scan_to_fault_time |
| bandwidth <= 10% | kernel MDP runtime budget | needs implementation | use as action mask |
| node_timer / UPI_timer | MDP runtime bookkeeping | needs implementation | not Linux default |

## Final event needed for training

```json
{
  "time_ns": 123456,
  "pid": 1000,
  "cpu": 2,
  "cpu_node": 1,
  "page_node": 3,
  "address": "0x7f...",
  "pfn": 12345,
  "scan_to_fault_time_ns": 1000000,
  "was_migrated": true,
  "dst_node": 1
}
```
