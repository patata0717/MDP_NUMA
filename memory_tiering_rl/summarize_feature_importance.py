#!/usr/bin/env python3
"""Summarize feature ablation importance from results/results_index.csv."""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Dict, Iterable, List, Optional, Tuple


PROJECT_ROOT = Path(__file__).resolve().parent
RESULTS_DIR = PROJECT_ROOT / "results"
RESULTS_INDEX = RESULTS_DIR / "results_index.csv"
SUMMARY_CSV = RESULTS_DIR / "feature_importance_summary.csv"
SUMMARY_MD = RESULTS_DIR / "feature_importance_summary.md"

REMOVED_GROUPS = {
    "no_capacity": "capacity",
    "no_hotness_sum": "hotness_sum",
    "no_topk": "topk",
    "no_hotcold_count": "hotcold_count",
    "no_node_timer": "node_timer",
    "no_domain": "domain",
    "no_tier": "tier_type",
}

SUMMARY_FIELDS = [
    "testcase",
    "feature_set",
    "feature_removed",
    "matched_runs",
    "latency_increase",
    "relative_drop",
    "pingpong_increase",
    "upi_busy_change",
    "avg_valid_change",
    "importance",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Summarize feature importance from ablation runs.")
    parser.add_argument("--results-index", type=Path, default=RESULTS_INDEX)
    parser.add_argument("--out-csv", type=Path, default=SUMMARY_CSV)
    parser.add_argument("--out-md", type=Path, default=SUMMARY_MD)
    return parser.parse_args()


def to_float(row: Dict[str, str], key: str) -> Optional[float]:
    value = row.get(key, "")
    if value == "" or value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def read_rows(path: Path) -> List[Dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def row_key(row: Dict[str, str]) -> Tuple[str, str]:
    testcase = row.get("testcase") or row.get("preset") or "custom"
    seed = row.get("seed") or ""
    return testcase, seed


def classify(latency_increase: float, relative_drop: float) -> str:
    if latency_increase <= 0 and relative_drop <= 0:
        return "low"
    if relative_drop >= 0.05:
        return "high"
    if relative_drop >= 0.01:
        return "medium"
    return "low"


def avg(values: Iterable[float]) -> float:
    values = list(values)
    return mean(values) if values else 0.0


def build_summary(rows: List[Dict[str, str]]) -> List[Dict[str, object]]:
    full_by_key: Dict[Tuple[str, str], Dict[str, str]] = {}
    ablations: Dict[Tuple[str, str], List[Dict[str, str]]] = defaultdict(list)

    for row in rows:
        feature_set = row.get("feature_set") or "full"
        key = row_key(row)
        if feature_set == "full":
            full_by_key[key] = row
        elif feature_set in REMOVED_GROUPS:
            ablations[key].append(row)

    grouped: Dict[Tuple[str, str], List[Dict[str, object]]] = defaultdict(list)
    for key, full in full_by_key.items():
        full_latency = to_float(full, "avg_latency")
        if full_latency is None:
            continue
        for row in ablations.get(key, []):
            feature_set = row.get("feature_set", "")
            latency = to_float(row, "avg_latency")
            if latency is None:
                continue
            latency_increase = latency - full_latency
            relative_drop = latency_increase / full_latency if full_latency else 0.0
            grouped[(key[0], feature_set)].append(
                {
                    "latency_increase": latency_increase,
                    "relative_drop": relative_drop,
                    "pingpong_increase": (to_float(row, "pingpong_per_migration") or 0.0)
                    - (to_float(full, "pingpong_per_migration") or 0.0),
                    "upi_busy_change": (to_float(row, "upi_busy_ratio") or 0.0)
                    - (to_float(full, "upi_busy_ratio") or 0.0),
                    "avg_valid_change": (to_float(row, "avg_valid_actions") or 0.0)
                    - (to_float(full, "avg_valid_actions") or 0.0),
                }
            )

    summary: List[Dict[str, object]] = []
    for (testcase, feature_set), items in sorted(grouped.items()):
        latency_increase = avg(item["latency_increase"] for item in items)
        relative_drop = avg(item["relative_drop"] for item in items)
        summary.append(
            {
                "testcase": testcase,
                "feature_set": feature_set,
                "feature_removed": REMOVED_GROUPS[feature_set],
                "matched_runs": len(items),
                "latency_increase": latency_increase,
                "relative_drop": relative_drop,
                "pingpong_increase": avg(item["pingpong_increase"] for item in items),
                "upi_busy_change": avg(item["upi_busy_change"] for item in items),
                "avg_valid_change": avg(item["avg_valid_change"] for item in items),
                "importance": classify(latency_increase, relative_drop),
            }
        )
    return summary


def write_csv(path: Path, summary: List[Dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=SUMMARY_FIELDS)
        writer.writeheader()
        writer.writerows(summary)


def fmt(value: object) -> str:
    if isinstance(value, float):
        return f"{value:.6f}"
    return str(value)


def write_markdown(path: Path, summary: List[Dict[str, object]]) -> None:
    lines = [
        "# Feature Importance Summary",
        "",
        "Importance is computed against matching `full` runs with the same testcase and seed.",
        "`relative_drop = (avg_latency_without_group - avg_latency_full) / avg_latency_full`.",
        "",
        "| testcase | feature removed | latency increase | relative drop | pingpong increase | UPI busy change | avg valid change | importance | matched runs |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |",
    ]
    for row in summary:
        lines.append(
            "| {testcase} | {feature_removed} | {latency_increase} | {relative_drop} | "
            "{pingpong_increase} | {upi_busy_change} | {avg_valid_change} | {importance} | {matched_runs} |".format(
                **{k: fmt(v) for k, v in row.items()}
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    args = parse_args()
    rows = read_rows(args.results_index)
    summary = build_summary(rows)
    write_csv(args.out_csv, summary)
    write_markdown(args.out_md, summary)
    print(f"Wrote {args.out_csv}")
    print(f"Wrote {args.out_md}")


if __name__ == "__main__":
    main()
