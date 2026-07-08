#!/usr/bin/env python3
"""
memory_tiering_multipattern_ppo.py

Train one Maskable PPO policy on multiple GAPBS page-access patterns.

This is the multi-pattern version of the previous feature-ablation trainer.

Key idea:
  - One PPO model.
  - Same node-level action space: IDLE + src_node -> dst_node.
  - Same feature-set ablation:
      full
      no_capacity
      no_node_timer
      no_topk
      no_hotcold_count
      no_tier
  - Same reward strategies:
      natural reward:     -access_latency / latency_norm
      optional UPI cost:  -upi_busy_reward_penalty when UPI is busy
      optional node cost: -resource_busy_reward_penalty when any node timer is busy
  - Different access pattern:
      env.reset() randomly chooses one benchmark trace from the trace pool.

Expected trace files:
  trace/<bench>_10_cpu0.txt
  trace/<bench>_10_cpu1.txt

Example:
  python memory_tiering_multipattern_ppo.py \
    --trace-dir trace \
    --benchmarks bc bfs cc cc_sv pr pr_spmv sssp tc \
    --graph-scale 10 \
    --feature-set full \
    --timesteps 2000000 \
    --seed 0 \
    --upi-busy-reward-penalty 0.005 \
    --model-out experiments/gapbs_multipattern_2m/upi005/full/seed0/model \
    --eval-json experiments/gapbs_multipattern_2m/upi005/full/seed0/eval.json
"""

from __future__ import annotations

import argparse
import json
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple

import gymnasium as gym
import numpy as np
from gymnasium import spaces
from sb3_contrib import MaskablePPO


# ============================================================
# Feature sets
# ============================================================

ALL_FEATURES = [
    "used_ratio",
    "free_ratio",
    "hotness_cpu0_sum",
    "hotness_cpu1_sum",
    "hotness_cpu0_topk",
    "hotness_cpu1_topk",
    "cold_page_count",
    "hot_page_count",
    "node_timer",
    "is_cpu0_domain",
    "is_cpu1_domain",
    "tier_type",
]

FEATURE_SETS: Dict[str, List[str]] = {
    "full": ALL_FEATURES,
    "no_capacity": [
        f for f in ALL_FEATURES
        if f not in ("used_ratio", "free_ratio")
    ],
    "no_node_timer": [
        f for f in ALL_FEATURES
        if f != "node_timer"
    ],
    "no_topk": [
        f for f in ALL_FEATURES
        if f not in ("hotness_cpu0_topk", "hotness_cpu1_topk")
    ],
    "no_hotcold_count": [
        f for f in ALL_FEATURES
        if f not in ("cold_page_count", "hot_page_count")
    ],
    "no_tier": [
        f for f in ALL_FEATURES
        if f != "tier_type"
    ],
}

TIER_TO_ID = {"DRAM": 0, "CXL": 1, "PMEM": 2}
NODE_TIERS = ["DRAM", "DRAM", "CXL", "PMEM", "CXL", "CXL"]


# ============================================================
# Trace pattern
# ============================================================

class PageAccessPattern:
    def __init__(self, name: str, cpu0_path: str, cpu1_path: str, alpha: float):
        self.name = name
        self.cpu0_path = str(cpu0_path)
        self.cpu1_path = str(cpu1_path)
        self.alpha = float(alpha)

        self.cpu0 = np.loadtxt(self.cpu0_path, dtype=np.int64)
        self.cpu1 = np.loadtxt(self.cpu1_path, dtype=np.int64)

        if self.cpu0.ndim == 0:
            self.cpu0 = np.array([int(self.cpu0)], dtype=np.int64)
        if self.cpu1.ndim == 0:
            self.cpu1 = np.array([int(self.cpu1)], dtype=np.int64)

        if len(self.cpu0) != len(self.cpu1):
            raise ValueError(
                f"Trace length mismatch for {name}: "
                f"{len(self.cpu0)} vs {len(self.cpu1)}"
            )

        mx0 = int(np.max(self.cpu0)) if len(self.cpu0) else -1
        mx1 = int(np.max(self.cpu1)) if len(self.cpu1) else -1
        self.num_pages = max(mx0, mx1) + 1
        if self.num_pages <= 0:
            raise ValueError(f"Trace {name} has no valid page ids")

        self.seq_len = len(self.cpu0)
        self.ewma0 = np.zeros(self.num_pages, dtype=np.float32)
        self.ewma1 = np.zeros(self.num_pages, dtype=np.float32)
        self.idx = 0

    def reset(self, start_idx: int = 0) -> Tuple[np.ndarray, np.ndarray]:
        self.idx = int(start_idx) % self.seq_len
        self.ewma0.fill(0.0)
        self.ewma1.fill(0.0)
        return self.update()

    def current_access(self) -> Tuple[int, int]:
        i = self.idx % self.seq_len
        return int(self.cpu0[i]), int(self.cpu1[i])

    def update(self) -> Tuple[np.ndarray, np.ndarray]:
        self.ewma0 *= (1.0 - self.alpha)
        self.ewma1 *= (1.0 - self.alpha)

        p0, p1 = self.current_access()
        if p0 != -1 and 0 <= p0 < self.num_pages:
            self.ewma0[p0] += self.alpha
        if p1 != -1 and 0 <= p1 < self.num_pages:
            self.ewma1[p1] += self.alpha

        self.idx += 1
        return self.ewma0.copy(), self.ewma1.copy()

    def metadata(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "cpu0_path": self.cpu0_path,
            "cpu1_path": self.cpu1_path,
            "seq_len": self.seq_len,
            "num_pages": self.num_pages,
            "cpu0_active": int(np.sum(self.cpu0 != -1)),
            "cpu1_active": int(np.sum(self.cpu1 != -1)),
        }


def load_patterns(
    trace_dir: str,
    benchmarks: Sequence[str],
    graph_scale: int,
    alpha: float,
) -> List[PageAccessPattern]:
    patterns: List[PageAccessPattern] = []
    trace_dir_p = Path(trace_dir)

    for bench in benchmarks:
        cpu0 = trace_dir_p / f"{bench}_{graph_scale}_cpu0.txt"
        cpu1 = trace_dir_p / f"{bench}_{graph_scale}_cpu1.txt"
        if not cpu0.exists():
            raise FileNotFoundError(cpu0)
        if not cpu1.exists():
            raise FileNotFoundError(cpu1)

        patterns.append(PageAccessPattern(bench, str(cpu0), str(cpu1), alpha=alpha))

    return patterns


# ============================================================
# Environment
# ============================================================

@dataclass
class EnvConfig:
    patterns: List[PageAccessPattern]
    capacity_per_node: int
    episode_len: int
    feature_set: str = "full"
    seed: int = 0
    random_start: bool = True
    random_pattern: bool = True

    topk: int = 5
    hot_threshold: float = 0.05
    cold_threshold: float = 0.005
    latency_norm: float = 40.0
    min_benefit: float = -1.0e30
    enable_swap_admission: bool = False
    pingpong_window: int = 32

    upi_busy_reward_penalty: float = 0.0
    resource_busy_reward_penalty: float = 0.0


class MultiPatternMemoryTieringEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(self, cfg: EnvConfig):
        super().__init__()
        if cfg.feature_set not in FEATURE_SETS:
            raise ValueError(f"Unknown feature set: {cfg.feature_set}")
        if not cfg.patterns:
            raise ValueError("At least one pattern is required")

        self.cfg = cfg
        self.patterns = cfg.patterns
        self.feature_names = FEATURE_SETS[cfg.feature_set]
        self.rng = np.random.default_rng(cfg.seed)

        self.n_nodes = 6
        self.cap = np.array([cfg.capacity_per_node] * self.n_nodes, dtype=np.int64)

        max_pages = max(p.num_pages for p in self.patterns)
        if max_pages > int(np.sum(self.cap)):
            raise ValueError(
                f"max pattern pages={max_pages} exceeds total capacity={int(np.sum(self.cap))}. "
                f"Increase --capacity-per-node."
            )

        self.slit = np.array([
            [10, 21, 17, 25, 28, 28],
            [21, 10, 28, 36, 17, 17],
            [17, 28, 10, 21, 36, 36],
            [25, 36, 21, 10, 45, 45],
            [28, 17, 36, 45, 10, 21],
            [28, 17, 36, 45, 21, 10],
        ], dtype=np.float32)

        self.cpu0_nodes = {0, 2, 3}
        self.cpu1_nodes = {1, 4, 5}

        # Actions: ordered src->dst pairs plus IDLE.
        self.action_pairs: List[Tuple[int, int]] = []
        for src in range(self.n_nodes):
            for dst in range(self.n_nodes):
                if src != dst:
                    self.action_pairs.append((src, dst))
        self.idle_action = len(self.action_pairs)
        self.action_space = spaces.Discrete(self.idle_action + 1)

        self.per_node_dim = self._per_node_dim()
        self.observation_space = spaces.Box(
            low=-np.inf,
            high=np.inf,
            shape=(self.n_nodes * self.per_node_dim,),
            dtype=np.float32,
        )

        # Runtime fields initialized by reset().
        self.pattern: PageAccessPattern = self.patterns[0]
        self.num_pages = self.pattern.num_pages
        self.loc = np.zeros(self.num_pages, dtype=np.int64)
        self.ewma0 = np.zeros(self.num_pages, dtype=np.float32)
        self.ewma1 = np.zeros(self.num_pages, dtype=np.float32)
        self.node_timer = np.zeros(self.n_nodes, dtype=np.int64)
        self.upi_timer = 0
        self.step_id = 0

        self.total_latency = 0.0
        self.total_reward = 0.0
        self.cpu0_latency_sum = 0.0
        self.cpu1_latency_sum = 0.0
        self.cpu0_active_count = 0
        self.cpu1_active_count = 0

        self.migration_count = 0
        self.swap_count = 0
        self.idle_count = 0
        self.invalid_count = 0
        self.pingpong_count = 0
        self.resource_busy_steps = 0
        self.upi_busy_steps = 0
        self.valid_action_sum = 0
        self.masked_action_sum = 0
        self.recent_moves: Deque[Tuple[int, int, int, int]] = deque(maxlen=cfg.pingpong_window)

    def _per_node_dim(self) -> int:
        dim = 0
        for f in self.feature_names:
            dim += 3 if f == "tier_type" else 1
        return dim

    def _tier_onehot(self, node: int) -> List[float]:
        out = [0.0, 0.0, 0.0]
        out[TIER_TO_ID[NODE_TIERS[node]]] = 1.0
        return out

    def _node_pages(self, node: int) -> np.ndarray:
        return np.where(self.loc == node)[0]

    def _obs(self) -> np.ndarray:
        wl = np.bincount(self.loc, minlength=self.n_nodes).astype(np.float32)
        total_hot = self.ewma0 + self.ewma1
        obs: List[float] = []

        for node in range(self.n_nodes):
            pages = self._node_pages(node)
            cap = float(self.cap[node])
            used = float(wl[node])
            free = cap - used

            if len(pages) > 0:
                h0 = self.ewma0[pages]
                h1 = self.ewma1[pages]
                ht = total_hot[pages]
                k = min(self.cfg.topk, len(pages))
                h0_topk = float(np.sum(np.sort(h0)[-k:])) if k > 0 else 0.0
                h1_topk = float(np.sum(np.sort(h1)[-k:])) if k > 0 else 0.0
                h0_sum = float(np.sum(h0))
                h1_sum = float(np.sum(h1))
                cold_count = float(np.sum(ht <= self.cfg.cold_threshold))
                hot_count = float(np.sum(ht >= self.cfg.hot_threshold))
            else:
                h0_sum = h1_sum = h0_topk = h1_topk = 0.0
                cold_count = hot_count = 0.0

            for f in self.feature_names:
                if f == "used_ratio":
                    obs.append(used / cap)
                elif f == "free_ratio":
                    obs.append(free / cap)
                elif f == "hotness_cpu0_sum":
                    obs.append(h0_sum)
                elif f == "hotness_cpu1_sum":
                    obs.append(h1_sum)
                elif f == "hotness_cpu0_topk":
                    obs.append(h0_topk)
                elif f == "hotness_cpu1_topk":
                    obs.append(h1_topk)
                elif f == "cold_page_count":
                    obs.append(cold_count / cap)
                elif f == "hot_page_count":
                    obs.append(hot_count / cap)
                elif f == "node_timer":
                    obs.append(float(self.node_timer[node]) / 3.0)
                elif f == "is_cpu0_domain":
                    obs.append(1.0 if node in self.cpu0_nodes else 0.0)
                elif f == "is_cpu1_domain":
                    obs.append(1.0 if node in self.cpu1_nodes else 0.0)
                elif f == "tier_type":
                    obs.extend(self._tier_onehot(node))
                else:
                    raise RuntimeError(f"Unknown feature: {f}")

        return np.asarray(obs, dtype=np.float32)

    def _choose_pattern(self) -> PageAccessPattern:
        if not self.cfg.random_pattern or len(self.patterns) == 1:
            return self.patterns[0]
        idx = int(self.rng.integers(0, len(self.patterns)))
        return self.patterns[idx]

    def reset(self, *, seed: Optional[int] = None, options: Optional[dict] = None):
        super().reset(seed=seed)
        if seed is not None:
            self.rng = np.random.default_rng(seed)

        self.pattern = self._choose_pattern()
        self.num_pages = self.pattern.num_pages

        max_start = max(1, self.pattern.seq_len - self.cfg.episode_len)
        start = int(self.rng.integers(0, max_start)) if self.cfg.random_start else 0
        self.ewma0, self.ewma1 = self.pattern.reset(start)

        slots = np.repeat(np.arange(self.n_nodes), self.cap)
        self.rng.shuffle(slots)
        self.loc = slots[:self.num_pages].astype(np.int64)

        self.node_timer = np.zeros(self.n_nodes, dtype=np.int64)
        self.upi_timer = 0
        self.step_id = 0

        self.total_latency = 0.0
        self.total_reward = 0.0
        self.cpu0_latency_sum = 0.0
        self.cpu1_latency_sum = 0.0
        self.cpu0_active_count = 0
        self.cpu1_active_count = 0

        self.migration_count = 0
        self.swap_count = 0
        self.idle_count = 0
        self.invalid_count = 0
        self.pingpong_count = 0
        self.resource_busy_steps = 0
        self.upi_busy_steps = 0
        self.valid_action_sum = 0
        self.masked_action_sum = 0
        self.recent_moves.clear()

        return self._obs(), {"pattern": self.pattern.name}

    def _crosses_upi(self, src: int, dst: int) -> bool:
        return (
            (src in self.cpu0_nodes and dst in self.cpu1_nodes)
            or (src in self.cpu1_nodes and dst in self.cpu0_nodes)
        )

    def _duration(self, src: int, dst: int) -> int:
        return int(self.slit[src, dst] // 20)

    def _candidate_score(self, page: int, dst: int) -> float:
        src = int(self.loc[page])
        return float(
            self.ewma0[page] * (self.slit[0, src] - self.slit[0, dst])
            + self.ewma1[page] * (self.slit[1, src] - self.slit[1, dst])
        )

    def _best_page(self, src: int, dst: int) -> Tuple[int, float]:
        pages = self._node_pages(src)
        if len(pages) == 0:
            return -1, -np.inf
        best_p = -1
        best_s = -np.inf
        for p in pages:
            s = self._candidate_score(int(p), dst)
            if s > best_s:
                best_s = s
                best_p = int(p)
        return best_p, float(best_s)

    def _victim_page(self, dst: int, src: int) -> Tuple[int, float]:
        pages = self._node_pages(dst)
        if len(pages) == 0:
            return -1, -np.inf
        best_p = -1
        best_s = -np.inf
        for p in pages:
            s = self._candidate_score(int(p), src)
            if s > best_s:
                best_s = s
                best_p = int(p)
        return best_p, float(best_s)

    def _action_pair(self, action: int) -> Optional[Tuple[int, int]]:
        if action == self.idle_action:
            return None
        if 0 <= action < self.idle_action:
            return self.action_pairs[action]
        return None

    def summarize_action(self, action: int) -> Dict[str, Any]:
        pair = self._action_pair(action)
        if pair is None:
            return {
                "action_type": "IDLE",
                "src": -1,
                "dst": -1,
                "page": -1,
                "victim": -1,
                "is_swap": False,
                "score": 0.0,
                "duration": 0,
                "crosses_upi": False,
                "valid": True,
            }

        src, dst = pair
        wl = np.bincount(self.loc, minlength=self.n_nodes)
        page, score = self._best_page(src, dst)
        victim = -1
        is_swap = False
        total_score = score

        if page >= 0 and wl[dst] >= self.cap[dst]:
            if self.cfg.enable_swap_admission:
                victim, victim_score = self._victim_page(dst, src)
                if victim >= 0:
                    is_swap = True
                    total_score = score + victim_score
                else:
                    total_score = -np.inf
            else:
                total_score = -np.inf

        valid = bool(page >= 0 and total_score >= self.cfg.min_benefit)
        return {
            "action_type": "SWAP" if is_swap else "MOVE",
            "src": src,
            "dst": dst,
            "page": page,
            "victim": victim,
            "is_swap": is_swap,
            "score": float(total_score),
            "duration": self._duration(src, dst),
            "crosses_upi": self._crosses_upi(src, dst),
            "valid": valid,
        }

    def action_masks(self) -> np.ndarray:
        mask = np.zeros(self.action_space.n, dtype=bool)
        mask[self.idle_action] = True

        wl = np.bincount(self.loc, minlength=self.n_nodes)

        for a, (src, dst) in enumerate(self.action_pairs):
            if wl[src] <= 0:
                continue
            if self.node_timer[src] > 0 or self.node_timer[dst] > 0:
                continue
            if self._crosses_upi(src, dst) and self.upi_timer > 0:
                continue

            dst_full = wl[dst] >= self.cap[dst]
            if dst_full and not self.cfg.enable_swap_admission:
                continue

            page, score = self._best_page(src, dst)
            if page < 0:
                continue

            if dst_full and self.cfg.enable_swap_admission:
                victim, victim_score = self._victim_page(dst, src)
                if victim < 0:
                    continue
                score += victim_score

            if score < self.cfg.min_benefit:
                continue

            mask[a] = True

        return mask

    def _access_latency(self) -> Tuple[float, float, float]:
        p0, p1 = self.pattern.current_access()
        lat0 = 0.0
        lat1 = 0.0

        if p0 != -1 and 0 <= p0 < self.num_pages:
            lat0 = float(self.slit[0, self.loc[p0]])
        if p1 != -1 and 0 <= p1 < self.num_pages:
            lat1 = float(self.slit[1, self.loc[p1]])

        return lat0 + lat1, lat0, lat1

    def _record_move(self, page: int, src: int, dst: int) -> None:
        for prev_step, prev_page, prev_src, prev_dst in self.recent_moves:
            if prev_page == page and prev_src == dst and prev_dst == src:
                if self.step_id - prev_step <= self.cfg.pingpong_window:
                    self.pingpong_count += 1
                    break
        self.recent_moves.append((self.step_id, page, src, dst))

    def _apply_timer(self, src: int, dst: int) -> None:
        duration = self._duration(src, dst)
        if duration <= 0:
            return
        timer_value = duration + 1
        self.node_timer[src] = max(self.node_timer[src], timer_value)
        self.node_timer[dst] = max(self.node_timer[dst], timer_value)
        if self._crosses_upi(src, dst):
            self.upi_timer = max(self.upi_timer, timer_value)

    def _decrement_timers(self) -> None:
        self.node_timer = np.maximum(0, self.node_timer - 1)
        self.upi_timer = max(0, self.upi_timer - 1)

    def step(self, action: int):
        mask = self.action_masks()
        self.valid_action_sum += int(np.sum(mask))
        self.masked_action_sum += int(len(mask) - np.sum(mask))

        resource_busy_before = bool(np.any(self.node_timer > 0))
        upi_busy_before = bool(self.upi_timer > 0)

        if resource_busy_before:
            self.resource_busy_steps += 1
        if upi_busy_before:
            self.upi_busy_steps += 1

        latency, lat0, lat1 = self._access_latency()
        reward = -latency / self.cfg.latency_norm
        if upi_busy_before:
            reward -= self.cfg.upi_busy_reward_penalty
        if resource_busy_before:
            reward -= self.cfg.resource_busy_reward_penalty

        preview = self.summarize_action(int(action))

        if int(action) == self.idle_action:
            self.idle_count += 1
        elif int(action) < 0 or int(action) >= len(mask) or (not mask[int(action)]) or (not preview["valid"]):
            self.invalid_count += 1
            self.idle_count += 1
        else:
            src = int(preview["src"])
            dst = int(preview["dst"])
            page = int(preview["page"])

            if preview["is_swap"]:
                victim = int(preview["victim"])
                self.loc[page] = dst
                self.loc[victim] = src
                self._record_move(page, src, dst)
                self._record_move(victim, dst, src)
                self.migration_count += 2
                self.swap_count += 1
            else:
                self.loc[page] = dst
                self._record_move(page, src, dst)
                self.migration_count += 1

            self._apply_timer(src, dst)

        self._decrement_timers()
        self.ewma0, self.ewma1 = self.pattern.update()

        p0, p1 = self.pattern.current_access()
        if lat0 > 0:
            self.cpu0_latency_sum += lat0
            self.cpu0_active_count += 1
        if lat1 > 0:
            self.cpu1_latency_sum += lat1
            self.cpu1_active_count += 1

        self.step_id += 1
        self.total_latency += latency
        self.total_reward += reward

        terminated = False
        truncated = self.step_id >= self.cfg.episode_len

        info = {
            "pattern": self.pattern.name,
            "access_latency": latency,
            "cpu0_latency": lat0,
            "cpu1_latency": lat1,
            "preview": preview,
            "valid_action_count": int(np.sum(mask)),
        }
        return self._obs(), float(reward), terminated, truncated, info

    def get_metrics(self) -> Dict[str, float]:
        steps = max(1, self.step_id)
        migrations = max(1, self.migration_count)
        return {
            "avg_latency": float(self.total_latency / steps),
            "total_latency": float(self.total_latency),
            "total_reward": float(self.total_reward),
            "cpu0_avg_latency": float(self.cpu0_latency_sum / max(1, self.cpu0_active_count)),
            "cpu1_avg_latency": float(self.cpu1_latency_sum / max(1, self.cpu1_active_count)),
            "cpu0_active_count": float(self.cpu0_active_count),
            "cpu1_active_count": float(self.cpu1_active_count),
            "migration_count": float(self.migration_count),
            "swap_count": float(self.swap_count),
            "idle_ratio": float(self.idle_count / steps),
            "invalid_count": float(self.invalid_count),
            "pingpong_count": float(self.pingpong_count),
            "pingpong_per_migration": float(self.pingpong_count / migrations),
            "resource_busy_ratio": float(self.resource_busy_steps / steps),
            "upi_busy_ratio": float(self.upi_busy_steps / steps),
            "avg_valid_actions": float(self.valid_action_sum / steps),
            "avg_masked_actions": float(self.masked_action_sum / steps),
        }


# ============================================================
# Evaluation helpers
# ============================================================

def make_env(args: argparse.Namespace, patterns: List[PageAccessPattern], random_pattern: bool, random_start: bool, seed: int):
    cfg = EnvConfig(
        patterns=patterns,
        capacity_per_node=args.capacity_per_node,
        episode_len=args.episode_len,
        feature_set=args.feature_set,
        seed=seed,
        random_start=random_start,
        random_pattern=random_pattern,
        topk=args.topk,
        hot_threshold=args.hot_threshold,
        cold_threshold=args.cold_threshold,
        latency_norm=args.latency_norm,
        min_benefit=args.min_benefit,
        enable_swap_admission=args.enable_swap_admission,
        pingpong_window=args.pingpong_window,
        upi_busy_reward_penalty=args.upi_busy_reward_penalty,
        resource_busy_reward_penalty=args.resource_busy_reward_penalty,
    )
    return MultiPatternMemoryTieringEnv(cfg)


def eval_idle(args: argparse.Namespace, pattern: PageAccessPattern, seed: int) -> Dict[str, float]:
    env = make_env(args, [pattern], random_pattern=False, random_start=False, seed=seed)
    obs, _ = env.reset(seed=seed)
    done = False
    while not done:
        obs, reward, terminated, truncated, info = env.step(env.idle_action)
        done = terminated or truncated
    return env.get_metrics()


def eval_greedy(args: argparse.Namespace, pattern: PageAccessPattern, seed: int) -> Dict[str, float]:
    env = make_env(args, [pattern], random_pattern=False, random_start=False, seed=seed)
    obs, _ = env.reset(seed=seed)
    done = False
    while not done:
        mask = env.action_masks()
        best_action = env.idle_action
        best_score = 0.0
        for a in range(env.idle_action):
            if not mask[a]:
                continue
            preview = env.summarize_action(a)
            if preview["score"] > best_score:
                best_score = float(preview["score"])
                best_action = a
        obs, reward, terminated, truncated, info = env.step(best_action)
        done = terminated or truncated
    return env.get_metrics()


def eval_ppo(model: MaskablePPO, args: argparse.Namespace, pattern: PageAccessPattern, seed: int) -> Dict[str, float]:
    env = make_env(args, [pattern], random_pattern=False, random_start=False, seed=seed)
    obs, _ = env.reset(seed=seed)
    done = False
    while not done:
        mask = env.action_masks()
        action, _ = model.predict(obs, deterministic=True, action_masks=mask)
        obs, reward, terminated, truncated, info = env.step(int(action))
        done = terminated or truncated
    return env.get_metrics()


def improvement_percent(reference_latency: float, test_latency: float) -> float:
    if reference_latency == 0:
        return 0.0
    return 100.0 * (reference_latency - test_latency) / reference_latency


def mean_metrics(metrics_list: List[Dict[str, float]]) -> Dict[str, float]:
    if not metrics_list:
        return {}
    keys = sorted(metrics_list[0].keys())
    out: Dict[str, float] = {}
    for k in keys:
        vals = [float(m.get(k, 0.0)) for m in metrics_list]
        out[k] = float(np.mean(vals))
    return out


# ============================================================
# CLI
# ============================================================

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Train Maskable PPO on multiple GAPBS memory traces.")
    p.add_argument("--trace-dir", default="trace")
    p.add_argument("--benchmarks", nargs="+", required=True)
    p.add_argument("--graph-scale", type=int, default=10)

    p.add_argument("--capacity-per-node", type=int, default=120)
    p.add_argument("--episode-len", type=int, default=1024)
    p.add_argument("--feature-set", choices=sorted(FEATURE_SETS), default="full")
    p.add_argument("--timesteps", type=int, default=2_000_000)
    p.add_argument("--seed", type=int, default=0)

    p.add_argument("--alpha", type=float, default=0.2)
    p.add_argument("--topk", type=int, default=5)
    p.add_argument("--hot-threshold", type=float, default=0.05)
    p.add_argument("--cold-threshold", type=float, default=0.005)
    p.add_argument("--latency-norm", type=float, default=40.0)
    p.add_argument("--min-benefit", type=float, default=-1.0e30)
    p.add_argument("--pingpong-window", type=int, default=32)
    p.add_argument("--enable-swap-admission", action="store_true")

    p.add_argument("--upi-busy-reward-penalty", type=float, default=0.0)
    p.add_argument("--resource-busy-reward-penalty", type=float, default=0.0)

    p.add_argument("--learning-rate", type=float, default=3e-4)
    p.add_argument("--gamma", type=float, default=0.995)
    p.add_argument("--ent-coef", type=float, default=0.001)
    p.add_argument("--n-steps", type=int, default=1024)
    p.add_argument("--batch-size", type=int, default=256)

    p.add_argument("--tensorboard-log", default="./logs_multipattern")
    p.add_argument("--model-out", default="memory_tiering_multipattern_ppo")
    p.add_argument("--eval-json", default="eval_multipattern.json")
    return p


def main() -> None:
    args = build_parser().parse_args()

    patterns = load_patterns(
        trace_dir=args.trace_dir,
        benchmarks=args.benchmarks,
        graph_scale=args.graph_scale,
        alpha=args.alpha,
    )

    max_pages = max(p.num_pages for p in patterns)
    if max_pages > args.capacity_per_node * 6:
        new_cap = (max_pages + 5) // 6 + 1
        print(
            f"[WARN] max_pages={max_pages} exceeds total capacity={args.capacity_per_node * 6}; "
            f"using capacity_per_node={new_cap}"
        )
        args.capacity_per_node = int(new_cap)

    print("=" * 80)
    print("Multi-pattern Memory Tiering PPO")
    print("=" * 80)
    print(f"trace_dir              : {args.trace_dir}")
    print(f"benchmarks             : {args.benchmarks}")
    print(f"graph_scale            : {args.graph_scale}")
    print(f"capacity_per_node      : {args.capacity_per_node}")
    print(f"episode_len            : {args.episode_len}")
    print(f"feature_set            : {args.feature_set}")
    print(f"features               : {FEATURE_SETS[args.feature_set]}")
    print(f"timesteps              : {args.timesteps}")
    print(f"seed                   : {args.seed}")
    print(f"upi_busy_penalty       : {args.upi_busy_reward_penalty}")
    print(f"resource_busy_penalty  : {args.resource_busy_reward_penalty}")
    print("-" * 80)
    for ptn in patterns:
        print(
            f"pattern {ptn.name:8s}: len={ptn.seq_len:8d}, "
            f"pages={ptn.num_pages:5d}, "
            f"cpu0_active={int(np.sum(ptn.cpu0 != -1)):8d}, "
            f"cpu1_active={int(np.sum(ptn.cpu1 != -1)):8d}"
        )
    print("=" * 80)

    env = make_env(args, patterns, random_pattern=True, random_start=True, seed=args.seed)

    model = MaskablePPO(
        "MlpPolicy",
        env,
        verbose=1,
        tensorboard_log=args.tensorboard_log,
        learning_rate=args.learning_rate,
        gamma=args.gamma,
        ent_coef=args.ent_coef,
        n_steps=args.n_steps,
        batch_size=args.batch_size,
        seed=args.seed,
    )

    model.learn(total_timesteps=args.timesteps)
    model.save(args.model_out)
    print(f"\nSaved model to {args.model_out}.zip")

    per_pattern: Dict[str, Dict[str, Any]] = {}
    ppo_metrics_all = []
    no_mig_all = []
    greedy_all = []

    for pattern in patterns:
        no_mig = eval_idle(args, pattern, seed=args.seed)
        greedy = eval_greedy(args, pattern, seed=args.seed)
        ppo = eval_ppo(model, args, pattern, seed=args.seed)

        vs_no_mig = improvement_percent(no_mig["avg_latency"], ppo["avg_latency"])
        vs_greedy = improvement_percent(greedy["avg_latency"], ppo["avg_latency"])

        per_pattern[pattern.name] = {
            "pattern_metadata": pattern.metadata(),
            "no_migration_baseline": no_mig,
            "greedy_benefit_baseline": greedy,
            "ppo_deterministic_evaluation": ppo,
            "improvement_summary": {
                "vs_no_migration_avg_latency": vs_no_mig,
                "vs_greedy_avg_latency": vs_greedy,
            },
        }

        ppo_metrics_all.append(ppo)
        no_mig_all.append(no_mig)
        greedy_all.append(greedy)

        print("\n" + "-" * 80)
        print(f"[Evaluation: {pattern.name}]")
        print(f"  PPO avg_latency       : {ppo['avg_latency']:.6f}")
        print(f"  no_migration latency  : {no_mig['avg_latency']:.6f}")
        print(f"  greedy latency        : {greedy['avg_latency']:.6f}")
        print(f"  vs no migration       : {vs_no_mig:.2f}%")
        print(f"  vs greedy             : {vs_greedy:.2f}%")
        print(f"  migrations            : {ppo['migration_count']:.0f}")
        print(f"  pingpong/migration    : {ppo['pingpong_per_migration']:.6f}")
        print(f"  UPI busy ratio        : {ppo['upi_busy_ratio']:.6f}")

    aggregate_ppo = mean_metrics(ppo_metrics_all)
    aggregate_no_mig = mean_metrics(no_mig_all)
    aggregate_greedy = mean_metrics(greedy_all)

    aggregate = {
        "no_migration_baseline_mean": aggregate_no_mig,
        "greedy_benefit_baseline_mean": aggregate_greedy,
        "ppo_deterministic_evaluation_mean": aggregate_ppo,
        "improvement_summary_mean": {
            "vs_no_migration_avg_latency": improvement_percent(
                aggregate_no_mig.get("avg_latency", 0.0),
                aggregate_ppo.get("avg_latency", 0.0),
            ),
            "vs_greedy_avg_latency": improvement_percent(
                aggregate_greedy.get("avg_latency", 0.0),
                aggregate_ppo.get("avg_latency", 0.0),
            ),
        },
    }

    out = {
        "experiment": {
            "trace_dir": args.trace_dir,
            "benchmarks": args.benchmarks,
            "graph_scale": args.graph_scale,
            "capacity_per_node": args.capacity_per_node,
            "episode_len": args.episode_len,
            "feature_set": args.feature_set,
            "features": FEATURE_SETS[args.feature_set],
            "timesteps": args.timesteps,
            "seed": args.seed,
            "alpha": args.alpha,
            "topk": args.topk,
            "hot_threshold": args.hot_threshold,
            "cold_threshold": args.cold_threshold,
            "min_benefit": args.min_benefit,
            "enable_swap_admission": args.enable_swap_admission,
            "upi_busy_reward_penalty": args.upi_busy_reward_penalty,
            "resource_busy_reward_penalty": args.resource_busy_reward_penalty,
            "learning_rate": args.learning_rate,
            "gamma": args.gamma,
            "ent_coef": args.ent_coef,
            "n_steps": args.n_steps,
            "batch_size": args.batch_size,
        },
        "aggregate": aggregate,
        "per_pattern": per_pattern,
    }

    Path(args.eval_json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.eval_json).write_text(json.dumps(out, indent=2))
    print(f"\nWrote {args.eval_json}")
    print("\n[Aggregate mean]")
    print(f"  PPO avg latency       : {aggregate_ppo.get('avg_latency', 0):.6f}")
    print(f"  vs no migration       : {aggregate['improvement_summary_mean']['vs_no_migration_avg_latency']:.2f}%")
    print(f"  vs greedy             : {aggregate['improvement_summary_mean']['vs_greedy_avg_latency']:.2f}%")
    print(f"  pingpong/migration    : {aggregate_ppo.get('pingpong_per_migration', 0):.6f}")
    print(f"  UPI busy ratio        : {aggregate_ppo.get('upi_busy_ratio', 0):.6f}")


if __name__ == "__main__":
    main()
