import numpy as np
from collections import Counter

print("Step 1/4: Reading raw trace and detecting thread IDs...")

input_file = "final_rl_sequence.txt"

raw_timeline = []
all_pages = []
tid_counter = Counter()

# 1. Read the 3-column file: TID tick page
with open(input_file, "r") as f:
    for line in f:
        try:
            tid, tick, page = map(int, line.split())
            raw_timeline.append([tick, tid, page])  # [tick, tid, page]
            all_pages.append(page)
            tid_counter[tid] += 1
        except ValueError:
            continue

if not raw_timeline:
    raise RuntimeError(f"No valid trace lines found in {input_file}")

# 2. Detect TIDs
detected_tids = sorted(tid_counter.keys())

if len(detected_tids) != 2:
    print("\nDetected TID counts:")
    for tid, cnt in tid_counter.most_common():
        print(f"  TID {tid}: {cnt:,} LLC misses")
    raise RuntimeError(
        f"Expected exactly 2 different TIDs, but found {len(detected_tids)}. "
        "Please clean final_rl_sequence.txt or filter the trace first."
    )

# Assign CPU0/CPU1 by first appearance in the trace, not by numeric order.
# This preserves the original idea: the thread that appears first is master/CPU0.
first_seen_order = []
seen = set()
for tick, tid, page in raw_timeline:
    if tid not in seen:
        seen.add(tid)
        first_seen_order.append(tid)
    if len(first_seen_order) == 2:
        break

cpu0_id = first_seen_order[0]
cpu1_id = first_seen_order[1]

print(f"-> Detected CPU 0 / master TID : {cpu0_id}")
print(f"-> Detected CPU 1 / worker TID : {cpu1_id}")
print(f"-> CPU 0 raw LLC misses        : {tid_counter[cpu0_id]:,}")
print(f"-> CPU 1 raw LLC misses        : {tid_counter[cpu1_id]:,}")

print("Step 2/4: Synchronizing independent per-thread clocks...")

# 3. Find synchronization offset.
# Calculate max tick CPU0 reached before CPU1 first appears.
cpu0_boot_ticks = []
for tick, tid, page in raw_timeline:
    if tid == cpu1_id:
        break
    if tid == cpu0_id:
        cpu0_boot_ticks.append(tick)

sync_offset = max(cpu0_boot_ticks) if cpu0_boot_ticks else 0
print(f"-> Calculated CPU 1 Clock Offset: +{sync_offset:,} ticks")

# 4. Apply offset to CPU1's local clock
for i in range(len(raw_timeline)):
    if raw_timeline[i][1] == cpu1_id:
        raw_timeline[i][0] += sync_offset

print("Step 3/4: Sorting globally by synchronized ticks...")

# Sort by synchronized tick.
# Tie-breaker keeps CPU0 before CPU1 when tick is equal.
raw_timeline.sort(key=lambda x: (x[0], 0 if x[1] == cpu0_id else 1))

print("Step 4/4: Squashing memory pages and building padded RL arrays...")

# 5. Squash page IDs to dense IDs
unique_pages = sorted(set(all_pages))
squash_map = {old: new for new, old in enumerate(unique_pages)}

raw_cpu0 = []
raw_cpu1 = []

# 6. Build padded parallel arrays
for tick, tid, page in raw_timeline:
    squashed_page = squash_map[page]

    if tid == cpu0_id:
        raw_cpu0.append(squashed_page)
        raw_cpu1.append(-1)
    elif tid == cpu1_id:
        raw_cpu0.append(-1)
        raw_cpu1.append(squashed_page)
    else:
        # Should never happen because we verified exactly 2 TIDs.
        continue

# 7. Save final AI-ready arrays
np.savetxt("padded_cpu0.txt", raw_cpu0, fmt="%d")
np.savetxt("padded_cpu1.txt", raw_cpu1, fmt="%d")

# ==========================================
# METRICS SUMMARY
# ==========================================
active_0 = sum(1 for p in raw_cpu0 if p != -1)
active_1 = sum(1 for p in raw_cpu1 if p != -1)

print("\n" + "=" * 50)
print(" FINAL TRACE METRICS")
print("=" * 50)
print(f"Input File            : {input_file}")
print(f"Detected CPU0 TID     : {cpu0_id}")
print(f"Detected CPU1 TID     : {cpu1_id}")
print(f"Total Sequence Length : {len(raw_cpu0):,} Time Steps")
print(f"Squashed Unique Pages : {len(unique_pages):,} Pages\n")
print(f"CPU 0 (Master Thread) : {active_0:,} LLC Misses")
print(f"CPU 1 (Worker Thread) : {active_1:,} LLC Misses")
print(f"CPU 1 Clock Offset    : +{sync_offset:,} ticks")
print("=" * 50 + "\n")