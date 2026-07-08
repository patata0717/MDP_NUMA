#!/usr/bin/env python3
import argparse
import csv
import re
import statistics
from collections import Counter, defaultdict

PREFIX_RE = re.compile(
    r"^\s*(?P<ftrace_task>.*)-(?P<ftrace_pid>\d+)\s+"
    r"\[(?P<ftrace_cpu>\d+)\]\s+"
    r"(?P<flags>\S+)\s+"
    r"(?P<ftrace_time_s>\d+\.\d+):\s+"
    r"(?P<func>[^:]+):\s+"
    r"(?P<msg>.*)$"
)

EVENTS = ("MDP_SCAN", "MDP_FAULT_LOOKUP", "MDP_NUMA")

COLUMNS = [
    "event",
    "ftrace_task",
    "ftrace_pid",
    "ftrace_cpu",
    "ftrace_time_s",
    "func",

    "pid",
    "comm",
    "cpu",
    "cpu_nid",

    "where",
    "mode",
    "src",
    "linux_target",
    "action",
    "dst",
    "safe",
    "free_dst_q8",

    "addr",
    "pfn",
    "page_nid",
    "ts_ns",

    "fault_pfn",
    "scan_to_fault_ns",
]

def parse_kv_message(msg):
    parts = msg.strip().split()
    if not parts:
        return None, {}

    event = parts[0]
    if event not in EVENTS:
        return None, {}

    kv = {}
    for tok in parts[1:]:
        if "=" not in tok:
            continue
        k, v = tok.split("=", 1)
        kv[k] = v

    return event, kv

def percentile(sorted_vals, p):
    if not sorted_vals:
        return None
    idx = int(len(sorted_vals) * p)
    if idx >= len(sorted_vals):
        idx = len(sorted_vals) - 1
    return sorted_vals[idx]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("trace", help="input ftrace log")
    ap.add_argument("-o", "--output", required=True, help="output csv path")
    ap.add_argument("--summary", default=None, help="optional summary txt path")
    args = ap.parse_args()

    counts = Counter()
    skipped_mdp_lines = 0
    scan_to_fault_by_event = defaultdict(list)
    action_counts = Counter()
    linux_target_counts = Counter()
    dst_counts = Counter()
    comm_counts = Counter()

    with open(args.trace, "r", errors="ignore") as fin, \
         open(args.output, "w", newline="") as fout:

        writer = csv.DictWriter(fout, fieldnames=COLUMNS)
        writer.writeheader()

        for line in fin:
            if not any(e in line for e in EVENTS):
                continue

            m = PREFIX_RE.match(line)
            if not m:
                skipped_mdp_lines += 1
                continue

            msg = m.group("msg")
            event, kv = parse_kv_message(msg)
            if event is None:
                skipped_mdp_lines += 1
                continue

            row = {c: "" for c in COLUMNS}

            row["event"] = event
            row["ftrace_task"] = m.group("ftrace_task").strip()
            row["ftrace_pid"] = m.group("ftrace_pid")
            row["ftrace_cpu"] = m.group("ftrace_cpu")
            row["ftrace_time_s"] = m.group("ftrace_time_s")
            row["func"] = m.group("func").strip()

            for k, v in kv.items():
                if k in row:
                    row[k] = v

            writer.writerow(row)

            counts[event] += 1

            comm = kv.get("comm")
            if comm:
                comm_counts[comm] += 1

            if event == "MDP_NUMA":
                action_counts[kv.get("action", "")] += 1
                linux_target_counts[kv.get("linux_target", "")] += 1
                dst_counts[kv.get("dst", "")] += 1

            if "scan_to_fault_ns" in kv:
                try:
                    v = int(kv["scan_to_fault_ns"])
                    if v > 0:
                        scan_to_fault_by_event[event].append(v)
                except ValueError:
                    pass

    summary_lines = []
    summary_lines.append("== event counts ==")
    for e in EVENTS:
        summary_lines.append(f"{e}: {counts[e]}")
    summary_lines.append(f"skipped_mdp_lines: {skipped_mdp_lines}")
    summary_lines.append("")

    summary_lines.append("== non-zero scan_to_fault_ns ==")
    for e in EVENTS:
        vals = scan_to_fault_by_event[e]
        total = counts[e]
        hit_rate = (len(vals) / total * 100.0) if total else 0.0
        summary_lines.append(f"{e}: {len(vals)} / {total} = {hit_rate:.2f}%")

        if vals:
            vals.sort()
            summary_lines.append(f"  min_ns  = {vals[0]}")
            summary_lines.append(f"  p50_ns  = {percentile(vals, 0.50)}")
            summary_lines.append(f"  p90_ns  = {percentile(vals, 0.90)}")
            summary_lines.append(f"  p99_ns  = {percentile(vals, 0.99)}")
            summary_lines.append(f"  max_ns  = {vals[-1]}")
            summary_lines.append(f"  mean_ns = {int(statistics.mean(vals))}")
    summary_lines.append("")

    summary_lines.append("== top comm ==")
    for k, v in comm_counts.most_common(20):
        summary_lines.append(f"{k}: {v}")
    summary_lines.append("")

    summary_lines.append("== MDP_NUMA action counts ==")
    for k, v in sorted(action_counts.items(), key=lambda x: str(x[0])):
        summary_lines.append(f"action={k}: {v}")
    summary_lines.append("")

    summary_lines.append("== MDP_NUMA linux_target counts ==")
    for k, v in sorted(linux_target_counts.items(), key=lambda x: str(x[0])):
        summary_lines.append(f"linux_target={k}: {v}")
    summary_lines.append("")

    summary_lines.append("== MDP_NUMA dst counts ==")
    for k, v in sorted(dst_counts.items(), key=lambda x: str(x[0])):
        summary_lines.append(f"dst={k}: {v}")

    summary_text = "\n".join(summary_lines)

    print(summary_text)

    if args.summary:
        with open(args.summary, "w") as f:
            f.write(summary_text + "\n")

if __name__ == "__main__":
    main()
