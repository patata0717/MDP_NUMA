#!/usr/bin/env python3
"""Run a feature ablation matrix through run_experiment.py."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import List


PROJECT_ROOT = Path(__file__).resolve().parent
RUN_EXPERIMENT = PROJECT_ROOT / "run_experiment.py"
DEFAULT_FEATURE_SETS = ["full", "no_capacity", "no_topk", "no_node_timer", "no_tier", "minimal_a"]
DEFAULT_SEEDS = [0, 1, 2]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run feature ablation experiments.")
    parser.add_argument("--preset", choices=["small", "large", "custom"], default="small")
    parser.add_argument("--cpu0", default="cpu0_small.txt")
    parser.add_argument("--cpu1", default="cpu1_small.txt")
    parser.add_argument("--timesteps", type=int, default=1_000_000)
    parser.add_argument("--episode-len", type=int, default=120)
    parser.add_argument("--capacity-per-node", type=int, default=None)
    parser.add_argument("--feature-set", action="append", dest="feature_sets", default=None)
    parser.add_argument("--seed", action="append", dest="seeds", type=int, default=None)
    parser.add_argument("--name-prefix", default="feature_ablation")
    parser.add_argument("--only-migrations-vis", action="store_true")
    parser.add_argument("--skip-vis", action="store_true", default=True,
                        help="Skip visualization by default for ablation batches.")
    parser.add_argument("--with-vis", action="store_false", dest="skip_vis",
                        help="Render visualization for each ablation run.")
    return parser.parse_args()


def build_command(args: argparse.Namespace, feature_set: str, seed: int) -> List[str]:
    name = f"{args.name_prefix}_{args.preset}_{feature_set}_seed{seed}"
    cmd = [
        sys.executable,
        str(RUN_EXPERIMENT),
        "--name",
        name,
        "--preset",
        args.preset,
        "--cpu0",
        args.cpu0,
        "--cpu1",
        args.cpu1,
        "--timesteps",
        str(args.timesteps),
        "--seed",
        str(seed),
        "--feature-set",
        feature_set,
    ]
    if args.episode_len is not None:
        cmd.extend(["--episode-len", str(args.episode_len)])
    if args.capacity_per_node is not None:
        cmd.extend(["--capacity-per-node", str(args.capacity_per_node)])
    if args.only_migrations_vis:
        cmd.append("--only-migrations-vis")
    if args.skip_vis:
        cmd.append("--skip-vis")
    return cmd


def main() -> None:
    args = parse_args()
    feature_sets = args.feature_sets or DEFAULT_FEATURE_SETS
    seeds = args.seeds or DEFAULT_SEEDS

    for feature_set in feature_sets:
        for seed in seeds:
            cmd = build_command(args, feature_set, seed)
            print("$ " + " ".join(cmd), flush=True)
            subprocess.run(cmd, cwd=PROJECT_ROOT, check=True)

    summary_cmd = [sys.executable, str(PROJECT_ROOT / "summarize_feature_importance.py")]
    print("$ " + " ".join(summary_cmd), flush=True)
    subprocess.run(summary_cmd, cwd=PROJECT_ROOT, check=True)


if __name__ == "__main__":
    main()
