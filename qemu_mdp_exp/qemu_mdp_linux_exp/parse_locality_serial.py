#!/usr/bin/env python3
import argparse
import csv
import re
from pathlib import Path

def parse_kv(line):
    out = {}
    for m in re.finditer(r'([A-Za-z0-9_]+)=([^ ]+)', line):
        out[m.group(1)] = m.group(2)
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--policy", required=True)
    ap.add_argument("--topology", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    rows = []

    with open(args.input, "r", errors="ignore") as f:
        for line in f:
            if "LOCALITY_SAMPLE " not in line:
                continue

            kv = parse_kv(line)

            rows.append({
                "policy": args.policy,
                "topology": args.topology,
                "bench": kv.get("bench", ""),
                "phase": kv.get("phase", ""),
                "point": kv.get("point", ""),
                "cpu": kv.get("cpu", ""),
                "cpu_nid": kv.get("cpu_nid", ""),
                "samples": kv.get("samples", ""),
                "local": kv.get("local", ""),
                "remote": kv.get("remote", ""),
                "unknown": kv.get("unknown", ""),
                "local_ratio": kv.get("local_ratio", ""),
                "remote_ratio": kv.get("remote_ratio", ""),
                "avg_dist": kv.get("avg_dist", ""),
                "tier0": kv.get("tier0", ""),
                "tier1": kv.get("tier1", ""),
                "tier2": kv.get("tier2", ""),
            })

    fields = [
        "policy", "topology", "bench", "phase", "point",
        "cpu", "cpu_nid", "samples",
        "local", "remote", "unknown",
        "local_ratio", "remote_ratio", "avg_dist",
        "tier0", "tier1", "tier2",
    ]

    Path(args.output).parent.mkdir(parents=True, exist_ok=True)

    with open(args.output, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    print("[OK] wrote {} rows to {}".format(len(rows), args.output))

if __name__ == "__main__":
    main()
