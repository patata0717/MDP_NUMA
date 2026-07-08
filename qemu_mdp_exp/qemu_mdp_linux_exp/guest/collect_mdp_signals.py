#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from typing import Dict, List, Any

NODE_ROOT = Path("/sys/devices/system/node")


def read_text(path: Path, default: str = "") -> str:
    try:
        return path.read_text().strip()
    except Exception:
        return default


def list_nodes() -> List[int]:
    out = []
    for p in NODE_ROOT.glob("node[0-9]*"):
        m = re.match(r"node(\d+)", p.name)
        if m:
            out.append(int(m.group(1)))
    return sorted(out)


def parse_meminfo_node(path: Path) -> Dict[str, int]:
    out = {}
    for line in read_text(path).splitlines():
        m = re.match(r"Node\s+\d+\s+(\w+):\s+(\d+)\s+kB", line.strip())
        if m:
            out[m.group(1)] = int(m.group(2))
    return out


def parse_vmstat() -> Dict[str, int]:
    out = {}
    for line in read_text(Path("/proc/vmstat")).splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        k, v = parts
        if k.startswith(("numa_", "pgmigrate_", "compact_")):
            try:
                out[k] = int(v)
            except ValueError:
                pass
    return out


def read_numa_state(prev_vmstat: Dict[str, int] | None = None) -> Dict[str, Any]:
    nodes = list_nodes()
    node_info = {}
    distances = {}

    for nid in nodes:
        ndir = NODE_ROOT / f"node{nid}"
        cpulist = read_text(ndir / "cpulist")
        dist_text = read_text(ndir / "distance")
        distance = [int(x) for x in dist_text.split()] if dist_text else []
        meminfo = parse_meminfo_node(ndir / "meminfo")

        node_info[str(nid)] = {
            "cpulist": cpulist,
            "has_cpu": bool(cpulist),
            "meminfo_kb": meminfo,
        }
        distances[str(nid)] = distance

    vmstat = parse_vmstat()
    delta = {}
    if prev_vmstat is not None:
        for k, v in vmstat.items():
            delta[k] = v - int(prev_vmstat.get(k, 0))

    return {
        "time_sec": time.time(),
        "nodes": nodes,
        "node_info": node_info,
        "distance": distances,
        "vmstat": vmstat,
        "vmstat_delta": delta,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="mdp_signal_log.jsonl")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--samples", type=int, default=30)
    args = ap.parse_args()

    prev = None
    out_path = Path(args.out)

    with out_path.open("w") as f:
        for i in range(args.samples):
            sample = read_numa_state(prev)
            prev = sample["vmstat"]
            sample["sample_id"] = i
            f.write(json.dumps(sample) + "\n")
            f.flush()

            d = sample["vmstat_delta"]
            print(
                f"[sample {i}] nodes={sample['nodes']} "
                f"pte_updates_delta={d.get('numa_pte_updates', 0)} "
                f"hint_faults_delta={d.get('numa_hint_faults', 0)} "
                f"migrated_delta={d.get('numa_pages_migrated', 0)}"
            )
            time.sleep(args.interval)

    print(f"[done] wrote {out_path}")


if __name__ == "__main__":
    main()
