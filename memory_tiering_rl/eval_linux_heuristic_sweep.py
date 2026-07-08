#!/usr/bin/env python3
"""
eval_linux_heuristic_sweep.py

Evaluate Linux-inspired memory-tiering heuristics on GAPBS traces.
No PPO training. No PPO comparison.

Purpose:
  - Figure out a reasonable Linux-like heuristic baseline in this simulator.
  - Sweep hot/cold thresholds, high watermark, promotion rate limit, and
    demotion policy.
  - Monitor latency, migration count, ping-pong, UPI busy, and resource busy.

This script imports the environment and trace loader from:
  memory_tiering_multipattern_ppo.py

Expected traces:
  trace/<bench>_10_cpu0.txt
  trace/<bench>_10_cpu1.txt

Example:
  python eval_linux_heuristic_sweep.py \
    --trace-dir trace \
    --benchmarks bc bfs cc cc_sv pr pr_spmv sssp tc \
    --graph-scale 10 \
    --capacity-per-node 120 \
    --episode-len 1024 \
    --hot-thresholds 0.005 0.01 0.02 0.05 0.1 \
    --cold-thresholds 0.0 0.001 0.005 0.01 \
    --watermarks 0.70 0.80 0.90 0.95 \
    --promote-limits 64 128 256 -1 \
    --demotion-policies next_tier slowest_tier
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
from collections import deque
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple

import numpy as np

from memory_tiering_multipattern_ppo import (
    PageAccessPattern,
    load_patterns,
    EnvConfig,
    MultiPatternMemoryTieringEnv,
)


# ============================================================
# Topology model
# ============================================================

# Smaller tier id is faster.
# node0: CPU0 DRAM
# node1: CPU1 DRAM
# node2: CPU0 CXL
# node3: PMEM
# node4: CPU1 CXL
# node5: CPU1 CXL
NODE_TIER_LEVEL = [0, 0, 1, 2, 1, 1]
CPU_LOCAL_DRAM = {0: 0, 1: 1}

# Linux-like next-tier demotion chain:
#   DRAM -> next lower tier CXL
#   CXL  -> next lower tier PMEM
# This is closer to Linux memory_tiers.c than direct DRAM->PMEM.
NEXT_TIER_TARGETS = {
    0: [2],
    1: [4, 5],
    2: [3],
    4: [3],
    5: [3],
}

# Alternative experiment:
#   send demotion candidates directly to the slowest tier.
# This matches the hypothesis "coldest pages should go to PMEM".
SLOWEST_TIER_TARGETS = {
    0: [3],
    1: [3],
    2: [3],
    4: [3],
    5: [3],
}


@dataclass
class LinuxHeuristicConfig:
    hot_threshold: float
    cold_threshold: float
    high_watermark: float
    promote_limit: int
    promote_window: int
    fast_free_enough_ratio: float
    demotion_policy: str


def make_env(args: argparse.Namespace, pattern: PageAccessPattern, seed: int):
    cfg = EnvConfig(
        patterns=[pattern],
        capacity_per_node=args.capacity_per_node,
        episode_len=args.episode_len,
        feature_set="full",
        seed=seed,
        random_start=False,
        random_pattern=False,
        topk=args.topk,
        hot_threshold=args.env_hot_threshold,
        cold_threshold=args.env_cold_threshold,
        latency_norm=args.latency_norm,
        min_benefit=args.min_benefit,
        enable_swap_admission=False,
        pingpong_window=args.pingpong_window,
        upi_busy_reward_penalty=0.0,
        resource_busy_reward_penalty=0.0,
    )
    return MultiPatternMemoryTieringEnv(cfg)


def action_id_for_pair(env: MultiPatternMemoryTieringEnv, src: int, dst: int) -> Optional[int]:
    try:
        return env.action_pairs.index((src, dst))
    except ValueError:
        return None


def cleanup_rate_window(step_id: int, history: Deque[int], window: int) -> None:
    while history and step_id - history[0] >= window:
        history.popleft()


def promotion_allowed(step_id: int, history: Deque[int], cfg: LinuxHeuristicConfig) -> bool:
    if cfg.promote_limit < 0:
        return True
    cleanup_rate_window(step_id, history, cfg.promote_window)
    return len(history) < cfg.promote_limit


def choose_best_valid_target(
    env: MultiPatternMemoryTieringEnv,
    mask: np.ndarray,
    src: int,
    targets: Sequence[int],
) -> Optional[Tuple[int, int, int, float]]:
    """Return (action, dst, page, score) for the best valid dst."""
    best = None
    for dst in targets:
        action = action_id_for_pair(env, src, dst)
        if action is None or not mask[action]:
            continue
        page, score = env._best_page(src, dst)
        if page < 0:
            continue

        # Prefer target with more free capacity; tie-break by score.
        wl = np.bincount(env.loc, minlength=env.n_nodes)
        free_ratio = (env.cap[dst] - wl[dst]) / float(env.cap[dst])
        rank = (float(free_ratio), float(score))
        if best is None or rank > best[0]:
            best = (rank, action, dst, page, float(score))

    if best is None:
        return None
    _, action, dst, page, score = best
    return action, dst, page, score


def select_linux_action(
    env: MultiPatternMemoryTieringEnv,
    cfg: LinuxHeuristicConfig,
    promotion_history: Deque[int],
) -> Tuple[int, str]:
    mask = env.action_masks()
    wl = np.bincount(env.loc, minlength=env.n_nodes)

    # ------------------------------------------------------------
    # 1. Promote recently accessed/hot slow-tier pages to CPU-local DRAM.
    # ------------------------------------------------------------
    if promotion_allowed(env.step_id, promotion_history, cfg):
        promotion_candidates: List[Tuple[float, int, str]] = []

        for src in range(env.n_nodes):
            if NODE_TIER_LEVEL[src] <= 0:
                continue

            for cpu_id, dst in CPU_LOCAL_DRAM.items():
                if NODE_TIER_LEVEL[dst] >= NODE_TIER_LEVEL[src]:
                    continue

                action = action_id_for_pair(env, src, dst)
                if action is None or not mask[action]:
                    continue

                page, score = env._best_page(src, dst)
                if page < 0 or score <= 0.0:
                    continue

                cpu_hot = float(env.ewma0[page] if cpu_id == 0 else env.ewma1[page])
                total_hot = float(env.ewma0[page] + env.ewma1[page])

                dst_free_ratio = (env.cap[dst] - wl[dst]) / float(env.cap[dst])
                fast_has_enough_free = dst_free_ratio >= cfg.fast_free_enough_ratio

                # Linux behavior:
                # if fast memory has enough free space, recently accessed slow
                # pages can be promoted without hot threshold; otherwise compare
                # against hot threshold/rate limit.
                if fast_has_enough_free:
                    recently_accessed = total_hot > 0.0
                    if not recently_accessed:
                        continue
                else:
                    if max(cpu_hot, total_hot) < cfg.hot_threshold:
                        continue

                tier_jump = NODE_TIER_LEVEL[src] - NODE_TIER_LEVEL[dst]
                priority = float(score) + 10.0 * max(cpu_hot, total_hot) + 2.0 * tier_jump
                promotion_candidates.append((priority, action, f"promote:{src}->{dst}:page{page}"))

        if promotion_candidates:
            promotion_candidates.sort(key=lambda x: x[0], reverse=True)
            return int(promotion_candidates[0][1]), promotion_candidates[0][2]

    # ------------------------------------------------------------
    # 2. Demote cold pages when a tier is above high watermark.
    # ------------------------------------------------------------
    if cfg.demotion_policy == "next_tier":
        target_map = NEXT_TIER_TARGETS
    elif cfg.demotion_policy == "slowest_tier":
        target_map = SLOWEST_TIER_TARGETS
    else:
        raise ValueError(f"Unknown demotion_policy={cfg.demotion_policy}")

    demotion_candidates: List[Tuple[float, int, str]] = []

    for src, targets in target_map.items():
        if src >= env.n_nodes:
            continue

        used_ratio = wl[src] / float(env.cap[src])
        if used_ratio < cfg.high_watermark:
            continue

        result = choose_best_valid_target(env, mask, src, targets)
        if result is None:
            continue

        action, dst, page, score = result
        total_hot = float(env.ewma0[page] + env.ewma1[page])

        # If pressure is extreme, allow demotion even if the page is not below
        # cold threshold. Otherwise require cold page.
        if total_hot > cfg.cold_threshold and used_ratio < 0.98:
            continue

        tier_jump = NODE_TIER_LEVEL[dst] - NODE_TIER_LEVEL[src]
        # Lower hotness is better; pressure and larger tier jump increase priority.
        priority = -total_hot + used_ratio + 0.05 * tier_jump + 0.01 * float(score)
        demotion_candidates.append((priority, action, f"demote:{src}->{dst}:page{page}"))

    if demotion_candidates:
        demotion_candidates.sort(key=lambda x: x[0], reverse=True)
        return int(demotion_candidates[0][1]), demotion_candidates[0][2]

    return env.idle_action, "idle"


def eval_no_migration(args: argparse.Namespace, pattern: PageAccessPattern, seed: int) -> Dict[str, float]:
    env = make_env(args, pattern, seed)
    obs, _ = env.reset(seed=seed)
    done = False
    while not done:
        obs, reward, terminated, truncated, info = env.step(env.idle_action)
        done = terminated or truncated
    return env.get_metrics()


def eval_linux_heuristic(
    args: argparse.Namespace,
    pattern: PageAccessPattern,
    cfg: LinuxHeuristicConfig,
    seed: int,
) -> Dict[str, float]:
    env = make_env(args, pattern, seed)
    obs, _ = env.reset(seed=seed)
    done = False
    promotion_history: Deque[int] = deque()

    promote_count = 0
    demote_count = 0
    idle_decision_count = 0

    while not done:
        action, reason = select_linux_action(env, cfg, promotion_history)

        if reason.startswith("promote"):
            promotion_history.append(env.step_id)
            promote_count += 1
        elif reason.startswith("demote"):
            demote_count += 1
        else:
            idle_decision_count += 1

        obs, reward, terminated, truncated, info = env.step(action)
        done = terminated or truncated

    m = env.get_metrics()
    m["linux_promote_count"] = float(promote_count)
    m["linux_demote_count"] = float(demote_count)
    m["linux_idle_decision_count"] = float(idle_decision_count)
    return m


def mean_metrics(metrics: List[Dict[str, float]]) -> Dict[str, float]:
    if not metrics:
        return {}
    keys = sorted(metrics[0].keys())
    out = {}
    for k in keys:
        out[k] = float(np.mean([float(m.get(k, 0.0)) for m in metrics]))
    return out


def improvement_percent(reference_latency: float, test_latency: float) -> float:
    if reference_latency == 0:
        return 0.0
    return 100.0 * (reference_latency - test_latency) / reference_latency


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Sweep Linux-like memory-tiering heuristic thresholds.")
    p.add_argument("--trace-dir", default="trace")
    p.add_argument("--benchmarks", nargs="+", required=True)
    p.add_argument("--graph-scale", type=int, default=10)
    p.add_argument("--capacity-per-node", type=int, default=120)
    p.add_argument("--episode-len", type=int, default=1024)
    p.add_argument("--seed", type=int, default=0)

    # Environment knobs.
    p.add_argument("--topk", type=int, default=5)
    p.add_argument("--env-hot-threshold", type=float, default=0.05)
    p.add_argument("--env-cold-threshold", type=float, default=0.005)
    p.add_argument("--latency-norm", type=float, default=40.0)
    p.add_argument("--min-benefit", type=float, default=-1.0e30)
    p.add_argument("--pingpong-window", type=int, default=32)

    # Linux heuristic sweep knobs.
    p.add_argument("--hot-thresholds", nargs="+", type=float, default=[0.005, 0.01, 0.02, 0.05, 0.1])
    p.add_argument("--cold-thresholds", nargs="+", type=float, default=[0.0, 0.001, 0.005, 0.01])
    p.add_argument("--watermarks", nargs="+", type=float, default=[0.70, 0.80, 0.90, 0.95])
    p.add_argument("--promote-limits", nargs="+", type=int, default=[64, 128, 256, -1])
    p.add_argument("--promote-window", type=int, default=1024)
    p.add_argument("--fast-free-enough-ratios", nargs="+", type=float, default=[0.0625])
    p.add_argument("--demotion-policies", nargs="+", choices=["next_tier", "slowest_tier"], default=["next_tier", "slowest_tier"])

    p.add_argument("--out-csv", default="results/linux_heuristic_sweep.csv")
    p.add_argument("--out-md", default="results/linux_heuristic_sweep_summary.md")
    p.add_argument("--out-json", default="results/linux_heuristic_sweep.json")
    return p


def main() -> None:
    args = build_parser().parse_args()
    patterns = load_patterns(args.trace_dir, args.benchmarks, args.graph_scale, alpha=0.2)

    max_pages = max(p.num_pages for p in patterns)
    if max_pages > args.capacity_per_node * 6:
        new_cap = (max_pages + 5) // 6 + 1
        print(f"[WARN] max_pages={max_pages} exceeds capacity; using capacity_per_node={new_cap}")
        args.capacity_per_node = int(new_cap)

    Path(args.out_csv).parent.mkdir(parents=True, exist_ok=True)

    # Compute no-migration once for context.
    no_mig_by_pattern = {}
    no_mig_metrics = []
    for ptn in patterns:
        m = eval_no_migration(args, ptn, args.seed)
        no_mig_by_pattern[ptn.name] = m
        no_mig_metrics.append(m)
    no_mig_mean = mean_metrics(no_mig_metrics)

    rows: List[Dict[str, Any]] = []
    all_json: Dict[str, Any] = {
        "experiment": vars(args),
        "patterns": [p.metadata() for p in patterns],
        "no_migration_mean": no_mig_mean,
        "configs": [],
    }

    combos = list(itertools.product(
        args.hot_thresholds,
        args.cold_thresholds,
        args.watermarks,
        args.promote_limits,
        args.fast_free_enough_ratios,
        args.demotion_policies,
    ))

    print("=" * 80)
    print("Linux-like heuristic threshold sweep")
    print(f"patterns: {[p.name for p in patterns]}")
    print(f"configs : {len(combos)}")
    print("=" * 80)

    for idx, (hot_th, cold_th, watermark, promote_limit, free_ratio, demotion_policy) in enumerate(combos):
        cfg = LinuxHeuristicConfig(
            hot_threshold=hot_th,
            cold_threshold=cold_th,
            high_watermark=watermark,
            promote_limit=promote_limit,
            promote_window=args.promote_window,
            fast_free_enough_ratio=free_ratio,
            demotion_policy=demotion_policy,
        )

        per_pattern: Dict[str, Dict[str, float]] = {}
        metrics_list = []

        for ptn in patterns:
            m = eval_linux_heuristic(args, ptn, cfg, args.seed)
            per_pattern[ptn.name] = m
            metrics_list.append(m)

        mean = mean_metrics(metrics_list)
        vs_no_mig = improvement_percent(no_mig_mean["avg_latency"], mean["avg_latency"])

        row = {
            "config_id": idx,
            "hot_threshold": hot_th,
            "cold_threshold": cold_th,
            "high_watermark": watermark,
            "promote_limit": promote_limit,
            "promote_window": args.promote_window,
            "fast_free_enough_ratio": free_ratio,
            "demotion_policy": demotion_policy,
            "mean_avg_latency": mean.get("avg_latency"),
            "mean_vs_no_migration": vs_no_mig,
            "mean_migration_count": mean.get("migration_count"),
            "mean_pingpong_per_migration": mean.get("pingpong_per_migration"),
            "mean_upi_busy_ratio": mean.get("upi_busy_ratio"),
            "mean_resource_busy_ratio": mean.get("resource_busy_ratio"),
            "mean_promote_count": mean.get("linux_promote_count"),
            "mean_demote_count": mean.get("linux_demote_count"),
        }

        for ptn_name, m in per_pattern.items():
            row[f"{ptn_name}_lat"] = m.get("avg_latency")
            row[f"{ptn_name}_mig"] = m.get("migration_count")
            row[f"{ptn_name}_pingpong"] = m.get("pingpong_per_migration")
            row[f"{ptn_name}_upi"] = m.get("upi_busy_ratio")

        rows.append(row)
        all_json["configs"].append({
            "config_id": idx,
            "config": asdict(cfg),
            "mean": mean,
            "vs_no_migration": vs_no_mig,
            "per_pattern": per_pattern,
        })

        print(
            f"[{idx+1:4d}/{len(combos)}] "
            f"lat={mean['avg_latency']:.4f}, "
            f"vs_no_mig={vs_no_mig:.2f}%, "
            f"mig={mean['migration_count']:.1f}, "
            f"pp={mean['pingpong_per_migration']:.4f}, "
            f"upi={mean['upi_busy_ratio']:.4f}, "
            f"policy={demotion_policy}, "
            f"hot={hot_th}, cold={cold_th}, wm={watermark}, limit={promote_limit}"
        )

    # Write CSV.
    fieldnames: List[str] = []
    for r in rows:
        for k in r:
            if k not in fieldnames:
                fieldnames.append(k)

    with open(args.out_csv, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    # Sort and write markdown summary.
    rows_by_latency = sorted(rows, key=lambda r: float(r["mean_avg_latency"]))
    rows_by_stable = sorted(
        rows,
        key=lambda r: (
            float(r["mean_avg_latency"]),
            float(r["mean_pingpong_per_migration"]),
            float(r["mean_upi_busy_ratio"]),
        ),
    )

    md: List[str] = []
    md.append("# Linux-like Heuristic Threshold Sweep\n")
    md.append("This sweep evaluates only the Linux-inspired heuristic. PPO is not involved.\n")
    md.append(f"No-migration mean latency: `{no_mig_mean['avg_latency']:.4f}`\n")
    md.append("## Best 20 by mean latency\n")
    md.append("| rank | config | policy | hot | cold | watermark | limit | latency | vs no-mig % | migrations | pingpong | UPI busy |")
    md.append("|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for rank, r in enumerate(rows_by_latency[:20], start=1):
        md.append(
            f"| {rank} | {r['config_id']} | {r['demotion_policy']} | "
            f"{r['hot_threshold']} | {r['cold_threshold']} | {r['high_watermark']} | {r['promote_limit']} | "
            f"{float(r['mean_avg_latency']):.4f} | {float(r['mean_vs_no_migration']):.2f} | "
            f"{float(r['mean_migration_count']):.1f} | {float(r['mean_pingpong_per_migration']):.4f} | "
            f"{float(r['mean_upi_busy_ratio']):.4f} |"
        )

    md.append("\n## Best 20 by latency + stability tie-break\n")
    md.append("| rank | config | policy | hot | cold | watermark | limit | latency | pingpong | UPI busy |")
    md.append("|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|")
    for rank, r in enumerate(rows_by_stable[:20], start=1):
        md.append(
            f"| {rank} | {r['config_id']} | {r['demotion_policy']} | "
            f"{r['hot_threshold']} | {r['cold_threshold']} | {r['high_watermark']} | {r['promote_limit']} | "
            f"{float(r['mean_avg_latency']):.4f} | "
            f"{float(r['mean_pingpong_per_migration']):.4f} | "
            f"{float(r['mean_upi_busy_ratio']):.4f} |"
        )

    Path(args.out_md).write_text("\n".join(md))
    Path(args.out_json).write_text(json.dumps(all_json, indent=2))

    print("=" * 80)
    print(f"Wrote CSV : {args.out_csv}")
    print(f"Wrote MD  : {args.out_md}")
    print(f"Wrote JSON: {args.out_json}")
    print("=" * 80)


if __name__ == "__main__":
    main()
