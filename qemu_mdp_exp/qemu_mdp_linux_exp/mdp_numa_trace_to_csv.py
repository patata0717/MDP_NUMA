#!/usr/bin/env python3
import argparse
import csv
import re
import statistics
from collections import Counter

# Example prefix:
# bc-500 [000] ...1. 137.061250: mdp_numa_log_decision: MDP_NUMA ...
PREFIX_RE = re.compile(
    r"^\s*(?P<ftrace_task>.+)-(?P<ftrace_pid>\d+)\s+"
    r"\[(?P<ftrace_cpu>\d+)\]\s+"
    r"(?P<ftrace_flags>\S+)\s+"
    r"(?P<ftrace_time_s>\d+\.\d+):\s+"
    r"(?P<func>[^:]+):\s+"
    r"(?P<msg>.*)$"
)

COLUMNS = [
    "ftrace_time_s",
    "ftrace_cpu",
    "ftrace_task",
    "ftrace_pid",
    "func",

    "where",
    "mode",
    "pid",
    "comm",
    "src",
    "cpu_nid",
    "linux_target",
    "action",
    "dst",
    "safe",
    "free_dst_q8",
    "scan_to_fault_ns",

    "scan_to_fault_us",
    "scan_to_fault_ms",
]

def parse_kv(msg):
    if "MDP_NUMA" not in msg:
        return None

    # Keep only text after MDP_NUMA
    msg = msg[msg.find("MDP_NUMA"):]
    parts = msg.split()

    if not parts or parts[0] != "MDP_NUMA":
        return None

    kv = {}
    for tok in parts[1:]:
        if "=" not in tok:
            continue
        k, v = tok.split("=", 1)
        kv[k] = v

    return kv

def to_int_or_empty(v):
    if v is None or v == "":
        return ""
    try:
        return int(v)
    except ValueError:
        return v

def percentile(vals, p):
    if not vals:
        return None
    idx = int(len(vals) * p)
    if idx >= len(vals):
        idx = len(vals) - 1
    return vals[idx]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("trace", help="input ftrace log")
    ap.add_argument("-o", "--output", required=True, help="output csv")
    ap.add_argument("--summary", default=None, help="optional summary txt")
    args = ap.parse_args()

    action_count = Counter()
    linux_target_count = Counter()
    dst_count = Counter()
    comm_count = Counter()
    mode_count = Counter()
    where_count = Counter()

    scan_vals = []
    total = 0
    parsed = 0
    skipped = 0

    with open(args.output, "w", newline="") as fout:
        writer = csv.DictWriter(fout, fieldnames=COLUMNS)
        writer.writeheader()

        with open(args.trace, "r", errors="ignore") as fin:
            for line in fin:
                total += 1

                if "MDP_NUMA" not in line:
                    continue

                m = PREFIX_RE.match(line)
                if not m:
                    skipped += 1
                    continue

                kv = parse_kv(m.group("msg"))
                if kv is None:
                    skipped += 1
                    continue

                row = {c: "" for c in COLUMNS}

                row["ftrace_time_s"] = m.group("ftrace_time_s")
                row["ftrace_cpu"] = m.group("ftrace_cpu")
                row["ftrace_task"] = m.group("ftrace_task").strip()
                row["ftrace_pid"] = m.group("ftrace_pid")
                row["func"] = m.group("func").strip()

                for k in [
                    "where", "mode", "pid", "comm", "src", "cpu_nid",
                    "linux_target", "action", "dst", "safe",
                    "free_dst_q8", "scan_to_fault_ns"
                ]:
                    row[k] = kv.get(k, "")

                ns_s = kv.get("scan_to_fault_ns", "")
                try:
                    ns = int(ns_s)
                    row["scan_to_fault_us"] = ns / 1000.0
                    row["scan_to_fault_ms"] = ns / 1000000.0
                    if ns > 0:
                        scan_vals.append(ns)
                except ValueError:
                    pass

                writer.writerow(row)
                parsed += 1

                action_count[kv.get("action", "")] += 1
                linux_target_count[kv.get("linux_target", "")] += 1
                dst_count[kv.get("dst", "")] += 1
                comm_count[kv.get("comm", "")] += 1
                mode_count[kv.get("mode", "")] += 1
                where_count[kv.get("where", "")] += 1

    summary = []
    summary.append("== MDP_NUMA CSV summary ==")
    summary.append(f"input_lines_total = {total}")
    summary.append(f"mdp_numa_rows = {parsed}")
    summary.append(f"skipped_mdp_numa_lines = {skipped}")
    summary.append("")

    summary.append("== scan_to_fault_ns ==")
    summary.append(f"nonzero_count = {len(scan_vals)}")
    if parsed:
        summary.append(f"nonzero_rate = {len(scan_vals) / parsed * 100.0:.2f}%")

    if scan_vals:
        scan_vals.sort()
        summary.append(f"min_ns = {scan_vals[0]}")
        summary.append(f"p50_ns = {percentile(scan_vals, 0.50)}")
        summary.append(f"p90_ns = {percentile(scan_vals, 0.90)}")
        summary.append(f"p99_ns = {percentile(scan_vals, 0.99)}")
        summary.append(f"max_ns = {scan_vals[-1]}")
        summary.append(f"mean_ns = {int(statistics.mean(scan_vals))}")
    summary.append("")

    summary.append("== action counts ==")
    for k, v in sorted(action_count.items(), key=lambda x: str(x[0])):
        summary.append(f"action={k}: {v}")
    summary.append("")

    summary.append("== linux_target counts ==")
    for k, v in sorted(linux_target_count.items(), key=lambda x: str(x[0])):
        summary.append(f"linux_target={k}: {v}")
    summary.append("")

    summary.append("== dst counts ==")
    for k, v in sorted(dst_count.items(), key=lambda x: str(x[0])):
        summary.append(f"dst={k}: {v}")
    summary.append("")

    summary.append("== comm counts top20 ==")
    for k, v in comm_count.most_common(20):
        summary.append(f"{k}: {v}")

    summary_text = "\n".join(summary)
    print(summary_text)

    if args.summary:
        with open(args.summary, "w") as f:
            f.write(summary_text + "\n")

if __name__ == "__main__":
    main()
