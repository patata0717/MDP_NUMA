#!/usr/bin/env python3
"""
process_trace_to_n_cpus.py

Convert final_rl_sequence.txt:

    TID tick page

into N per-CPU page-access streams:

    <prefix>_cpu0.txt
    <prefix>_cpu1.txt
    ...
    <prefix>_cpu<N-1>.txt

For every LLC-miss event, exactly one CPU stream contains the squashed page id,
and all other CPU streams contain -1.

Example:
    python process_trace_to_n_cpus.py \
        --input DR_Source/build/final_rl_sequence.txt \
        --cores 4 \
        --out-dir ../memory_tiering_rl/trace \
        --prefix bc_10_c4

Output:
    bc_10_c4_cpu0.txt
    bc_10_c4_cpu1.txt
    bc_10_c4_cpu2.txt
    bc_10_c4_cpu3.txt
    bc_10_c4_metadata.json
    bc_10_c4_tid_counts.txt

TID selection:
    default --tid-policy top:
        select the top N TIDs by LLC-miss count, then order them by first appearance.
    --tid-policy first:
        select the first N TIDs by first appearance.

If fewer than N TIDs are found, this script still writes N cpu files. Missing CPUs
are filled with all -1 entries.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Split final_rl_sequence.txt into N CPU streams.")
    p.add_argument("--input", default="final_rl_sequence.txt")
    p.add_argument("--cores", type=int, required=True)
    p.add_argument("--out-dir", default=".")
    p.add_argument("--prefix", required=True)
    p.add_argument(
        "--tid-policy",
        choices=["top", "first"],
        default="top",
        help="Select top-N TIDs by miss count or first-N TIDs by first appearance.",
    )
    p.add_argument(
        "--no-squash",
        action="store_true",
        help="Keep original page ids instead of squashing to dense ids.",
    )
    return p.parse_args()


def read_trace(path: Path) -> Tuple[List[Tuple[int, int, int]], Counter, Dict[int, int]]:
    events = []
    tid_counter = Counter()
    first_seen = {}

    with path.open("r") as f:
        for line_no, line in enumerate(f, start=1):
            parts = line.split()
            if len(parts) != 3:
                continue
            try:
                tid, tick, page = map(int, parts)
            except ValueError:
                continue

            events.append((tid, tick, page))
            tid_counter[tid] += 1
            if tid not in first_seen:
                first_seen[tid] = line_no

    return events, tid_counter, first_seen


def select_tids(
    tid_counter: Counter,
    first_seen: Dict[int, int],
    cores: int,
    policy: str,
) -> List[int]:
    if policy == "top":
        selected = [tid for tid, _ in tid_counter.most_common(cores)]
        selected.sort(key=lambda tid: first_seen[tid])
        return selected

    if policy == "first":
        return sorted(tid_counter.keys(), key=lambda tid: first_seen[tid])[:cores]

    raise ValueError(f"Unknown tid policy: {policy}")


def synchronize_ticks(
    events: List[Tuple[int, int, int]],
    selected_tids: List[int],
    tid_to_cpu: Dict[int, int],
) -> List[Tuple[int, int, int, int]]:
    """
    Convert independent per-thread ticks into an approximate global timeline.

    Returns:
        list of (adjusted_tick, cpu_idx, tid, page)

    Method:
        In file order, when a selected TID first appears, assign it an offset equal
        to the maximum adjusted tick seen so far. This preserves the original chunk
        ordering while allowing later chunks from different TIDs to interleave after
        sorting by adjusted_tick.
    """
    selected_set = set(selected_tids)
    offsets: Dict[int, int] = {}
    max_adjusted_so_far = 0
    adjusted_events: List[Tuple[int, int, int, int]] = []

    for tid, tick, page in events:
        if tid not in selected_set:
            continue

        if tid not in offsets:
            offsets[tid] = max_adjusted_so_far

        adjusted_tick = tick + offsets[tid]
        cpu_idx = tid_to_cpu[tid]
        adjusted_events.append((adjusted_tick, cpu_idx, tid, page))

        if adjusted_tick > max_adjusted_so_far:
            max_adjusted_so_far = adjusted_tick

    adjusted_events.sort(key=lambda x: (x[0], x[1]))
    return adjusted_events


def main() -> None:
    args = parse_args()

    if args.cores < 1:
        raise ValueError("--cores must be >= 1")

    input_path = Path(args.input)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    events, tid_counter, first_seen = read_trace(input_path)

    if not events:
        raise RuntimeError(f"No valid trace lines found in {input_path}")

    selected_tids = select_tids(tid_counter, first_seen, args.cores, args.tid_policy)
    tid_to_cpu = {tid: idx for idx, tid in enumerate(selected_tids)}

    adjusted_events = synchronize_ticks(events, selected_tids, tid_to_cpu)

    if not adjusted_events:
        raise RuntimeError(
            f"No events remain after selecting TIDs. input={input_path}, cores={args.cores}"
        )

    all_pages = [page for _, _, _, page in adjusted_events]
    if args.no_squash:
        squash_map = None
        squashed_pages = all_pages
        unique_pages = sorted(set(all_pages))
    else:
        unique_pages = sorted(set(all_pages))
        squash_map = {old: new for new, old in enumerate(unique_pages)}
        squashed_pages = [squash_map[p] for p in all_pages]

    streams: List[List[int]] = [[] for _ in range(args.cores)]

    for event_idx, (adjusted_tick, cpu_idx, tid, page) in enumerate(adjusted_events):
        page_id = squashed_pages[event_idx]

        for i in range(args.cores):
            streams[i].append(-1)
        streams[cpu_idx][-1] = int(page_id)

    # If fewer TIDs than cores exist, missing CPU streams are already all -1.
    for cpu_idx in range(args.cores):
        out_path = out_dir / f"{args.prefix}_cpu{cpu_idx}.txt"
        np.savetxt(out_path, np.asarray(streams[cpu_idx], dtype=np.int64), fmt="%d")

    # TID counts.
    tid_count_path = out_dir / f"{args.prefix}_tid_counts.txt"
    with tid_count_path.open("w") as f:
        for tid, cnt in tid_counter.most_common():
            selected = "selected" if tid in selected_tids else "ignored"
            cpu = tid_to_cpu.get(tid, -1)
            f.write(f"{tid} {cnt} {selected} cpu{cpu}\n")

    active_counts = [
        int(sum(1 for p in streams[cpu_idx] if p != -1))
        for cpu_idx in range(args.cores)
    ]

    metadata = {
        "input_file": str(input_path),
        "prefix": args.prefix,
        "cores": args.cores,
        "tid_policy": args.tid_policy,
        "all_tid_counts": [{"tid": int(tid), "count": int(cnt)} for tid, cnt in tid_counter.most_common()],
        "selected_tids": [int(tid) for tid in selected_tids],
        "tid_to_cpu": {str(int(tid)): int(cpu) for tid, cpu in tid_to_cpu.items()},
        "sequence_length": int(len(streams[0])),
        "unique_pages": int(len(unique_pages)),
        "page_id_mode": "raw" if args.no_squash else "squashed_dense",
        "active_misses_per_cpu": active_counts,
        "missing_cpu_streams": [
            int(i) for i, count in enumerate(active_counts) if count == 0
        ],
        "output_files": [
            str(out_dir / f"{args.prefix}_cpu{cpu_idx}.txt")
            for cpu_idx in range(args.cores)
        ],
    }

    metadata_path = out_dir / f"{args.prefix}_metadata.json"
    metadata_path.write_text(json.dumps(metadata, indent=2))

    print("=" * 70)
    print("TRACE SPLIT SUMMARY")
    print("=" * 70)
    print(f"Input file       : {input_path}")
    print(f"Output prefix    : {args.prefix}")
    print(f"Cores requested  : {args.cores}")
    print(f"TID policy       : {args.tid_policy}")
    print(f"Selected TIDs    : {selected_tids}")
    print(f"Sequence length  : {len(streams[0]):,}")
    print(f"Unique pages     : {len(unique_pages):,}")
    for cpu_idx, count in enumerate(active_counts):
        tid = selected_tids[cpu_idx] if cpu_idx < len(selected_tids) else None
        print(f"CPU{cpu_idx:<2d} TID={str(tid):>8s} active_misses={count:,}")
    print(f"Metadata         : {metadata_path}")
    print("=" * 70)


if __name__ == "__main__":
    main()
