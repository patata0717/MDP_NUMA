import numpy as np
from collections import Counter

print("Step 1: Reading trace and detecting hardware thread IDs...")

input_file = "final_rl_sequence.txt"

all_accesses = []
all_pages = []
tid_counter = Counter()

# 1. Read the trace exactly in file order
# Expected format:
#   TID tick page
with open(input_file, "r") as f:
    for line in f:
        try:
            tid, tick, page = map(int, line.split())
            all_accesses.append((tid, tick, page))
            all_pages.append(page)
            tid_counter[tid] += 1
        except ValueError:
            continue

if not all_accesses:
    raise RuntimeError(f"No valid trace lines found in {input_file}")

# 2. Detect exactly two TIDs
detected_tids = sorted(tid_counter.keys())

if len(detected_tids) != 2:
    print("\nDetected TID counts:")
    for tid, cnt in tid_counter.most_common():
        print(f"  TID {tid}: {cnt:,} LLC misses")

    raise RuntimeError(
        f"Expected exactly 2 different TIDs, but found {len(detected_tids)}. "
        "Please remove old appended traces or filter final_rl_sequence.txt first."
    )

# Assign CPU0/CPU1 by first appearance in file order.
# This preserves your original assumption:
#   first active TID  -> CPU0/master
#   second active TID -> CPU1/worker
first_seen_order = []
seen = set()

for tid, tick, page in all_accesses:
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

print("\nStep 2: Squashing memory pages to dense page IDs...")

# 3. Squash pages deterministically.
# sorted() makes page ID mapping stable across runs.
unique_pages = sorted(set(all_pages))
squash_map = {old: new for new, old in enumerate(unique_pages)}

print(f"-> Unique raw pages     : {len(unique_pages):,}")
print(f"-> Dense page ID range  : 0 ~ {len(unique_pages) - 1:,}")

print("\nStep 3: Grouping contiguous hardware chunks...")

# 4. Group into contiguous file clumps
clumps = []
current_tid = None
current_clump = []

for tid, tick, page in all_accesses:
    if tid != current_tid:
        if current_clump:
            clumps.append((current_tid, current_clump))

        current_tid = tid
        current_clump = []

    current_clump.append((tick, squash_map[page]))

if current_clump:
    clumps.append((current_tid, current_clump))

print(f"-> Total clumps: {len(clumps):,}")

print("\nStep 4: Building strictly CPU0-bound timeline...")

final_cpu0 = []
final_cpu1 = []

cpu0_buffer = []

# 5. Process clumps and map CPU1 into CPU0's timeline
for tid, clump in clumps:
    if tid == cpu0_id:
        # Accumulate CPU0 accesses until a CPU1 clump appears.
        cpu0_buffer.extend(clump)

    elif tid == cpu1_id:
        if not cpu0_buffer:
            # CPU1 appeared before any CPU0 clump.
            # This should be rare, but avoid crashing.
            # We append CPU1 accesses as CPU1-active slots.
            for _, p in clump:
                final_cpu0.append(-1)
                final_cpu1.append(p)
            continue

        # Calculate CPU1 instruction span to estimate the parallel region.
        cpu1_instr_delta = clump[-1][0] - clump[0][0]

        # The last part of CPU0 buffer is treated as parallel with CPU1.
        parallel_threshold = cpu0_buffer[-1][0] - cpu1_instr_delta

        seq_cpu0 = []
        par_cpu0 = []

        for t, p in cpu0_buffer:
            if t < parallel_threshold:
                seq_cpu0.append(p)
            else:
                par_cpu0.append(p)

        # 5.1 Output CPU0 sequential phase.
        # CPU0 active, CPU1 asleep.
        for p in seq_cpu0:
            final_cpu0.append(p)
            final_cpu1.append(-1)

        # 5.2 Distribute CPU1 clump into CPU0 parallel phase.
        par_cpu1_pages = [p for _, p in clump]

        N = len(par_cpu0)
        M = len(par_cpu1_pages)

        if N > 0:
            # CPU0 keeps its exact parallel sequence.
            for p in par_cpu0:
                final_cpu0.append(p)

            # CPU1 pages are injected proportionally into the same N slots.
            cpu1_block = [-1] * N

            for i, p in enumerate(par_cpu1_pages):
                # Proportional target slot.
                idx = int((i / max(1, M)) * N)

                # Collision handling: search forward first.
                while idx < N and cpu1_block[idx] != -1:
                    idx += 1

                # If pushed beyond the end, search backward.
                if idx >= N:
                    idx = int((i / max(1, M)) * N) - 1
                    while idx >= 0 and cpu1_block[idx] != -1:
                        idx -= 1

                if 0 <= idx < N:
                    cpu1_block[idx] = p

            final_cpu1.extend(cpu1_block)

        else:
            # If CPU0 parallel part is empty, append CPU1 as its own active slots.
            for p in par_cpu1_pages:
                final_cpu0.append(-1)
                final_cpu1.append(p)

        # Clear CPU0 buffer for the next OpenMP iteration.
        cpu0_buffer = []

    else:
        # Should never happen because we already verified exactly two TIDs.
        raise RuntimeError(f"Unexpected TID {tid}")

# 6. Output any trailing CPU0-only sequential data
if cpu0_buffer:
    for _, p in cpu0_buffer:
        final_cpu0.append(p)
        final_cpu1.append(-1)

# Sanity check
if len(final_cpu0) != len(final_cpu1):
    raise RuntimeError(
        f"Output length mismatch: CPU0={len(final_cpu0)}, CPU1={len(final_cpu1)}"
    )

print("\nStep 5: Saving final AI-ready environment arrays...")

np.savetxt("master_cpu0.txt", final_cpu0, fmt="%d")
np.savetxt("master_cpu1.txt", final_cpu1, fmt="%d")

# ==========================================
# METRICS VERIFICATION
# ==========================================
active_0 = sum(1 for p in final_cpu0 if p != -1)
active_1 = sum(1 for p in final_cpu1 if p != -1)
pads_0 = sum(1 for p in final_cpu0 if p == -1)
pads_1 = sum(1 for p in final_cpu1 if p == -1)

print("\nSUCCESS!")
print("=" * 50)
print(f"Input File            : {input_file}")
print(f"Detected CPU0 TID     : {cpu0_id}")
print(f"Detected CPU1 TID     : {cpu1_id}")
print(f"Total Array Length    : {len(final_cpu0):,} steps")
print(f"Squashed Unique Pages : {len(unique_pages):,}")
print()
print(f"CPU 0 -1 Pads         : {pads_0:,}")
print(f"CPU 1 -1 Pads         : {pads_1:,}")
print(f"CPU 0 Active Misses   : {active_0:,}")
print(f"CPU 1 Active Misses   : {active_1:,}")
print("=" * 50)