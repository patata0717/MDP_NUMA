"""
Node-level PPO memory-tiering environment.

Main idea:
  - PPO action chooses a directed node pair: src_node -> dst_node, or IDLE.
  - The environment chooses the actual page using a deterministic benefit selector.
  - Therefore the action space does NOT grow with num_pages.
  - Migration has no exact reward penalty by default. Its main cost is resource occupancy:
    source node, destination node, and UPI are blocked for N future steps.
  - N is derived from the SLIT table by floor(SLIT / 20):
    SLIT 0..19 -> 0 future blocked steps, 20..39 -> 1, 40..59 -> 2.

Input files:
  cpu0.txt, cpu1.txt
  Each file should contain one page id per time step. Use -1 for idle.

Install:
  pip install gymnasium stable-baselines3 sb3-contrib numpy

Run large trace:
  python memory_tiering_node_ppo_jam.py --preset large --cpu0 cpu0.txt --cpu1 cpu1.txt --timesteps 2000000

Run small trace:
  python memory_tiering_node_ppo_jam.py --preset small --cpu0 cpu0_small.txt --cpu1 cpu1_small.txt --timesteps 200000
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import gymnasium as gym
import numpy as np
from gymnasium import spaces
from sb3_contrib import MaskablePPO
from stable_baselines3.common.callbacks import BaseCallback
from stable_baselines3.common.monitor import Monitor


@dataclass
class MoveChoice:
    """The concrete page operation selected by the deterministic selector."""

    valid: bool
    src: int
    dst: int
    page: Optional[int] = None
    victim: Optional[int] = None
    score: float = -1.0e30
    is_swap: bool = False


FEATURE_SETS: Dict[str, Sequence[str]] = {
    "full": (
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
        "tier_dram",
        "tier_cxl",
        "tier_pmem",
    ),
    "no_capacity": (
        "hotness_cpu0_sum",
        "hotness_cpu1_sum",
        "hotness_cpu0_topk",
        "hotness_cpu1_topk",
        "cold_page_count",
        "hot_page_count",
        "node_timer",
        "is_cpu0_domain",
        "is_cpu1_domain",
        "tier_dram",
        "tier_cxl",
        "tier_pmem",
    ),
    "no_hotness_sum": (
        "used_ratio",
        "free_ratio",
        "hotness_cpu0_topk",
        "hotness_cpu1_topk",
        "cold_page_count",
        "hot_page_count",
        "node_timer",
        "is_cpu0_domain",
        "is_cpu1_domain",
        "tier_dram",
        "tier_cxl",
        "tier_pmem",
    ),
    "no_topk": (
        "used_ratio",
        "free_ratio",
        "hotness_cpu0_sum",
        "hotness_cpu1_sum",
        "cold_page_count",
        "hot_page_count",
        "node_timer",
        "is_cpu0_domain",
        "is_cpu1_domain",
        "tier_dram",
        "tier_cxl",
        "tier_pmem",
    ),
    "no_hotcold_count": (
        "used_ratio",
        "free_ratio",
        "hotness_cpu0_sum",
        "hotness_cpu1_sum",
        "hotness_cpu0_topk",
        "hotness_cpu1_topk",
        "node_timer",
        "is_cpu0_domain",
        "is_cpu1_domain",
        "tier_dram",
        "tier_cxl",
        "tier_pmem",
    ),
    "no_node_timer": (
        "used_ratio",
        "free_ratio",
        "hotness_cpu0_sum",
        "hotness_cpu1_sum",
        "hotness_cpu0_topk",
        "hotness_cpu1_topk",
        "cold_page_count",
        "hot_page_count",
        "is_cpu0_domain",
        "is_cpu1_domain",
        "tier_dram",
        "tier_cxl",
        "tier_pmem",
    ),
    "no_domain": (
        "used_ratio",
        "free_ratio",
        "hotness_cpu0_sum",
        "hotness_cpu1_sum",
        "hotness_cpu0_topk",
        "hotness_cpu1_topk",
        "cold_page_count",
        "hot_page_count",
        "node_timer",
        "tier_dram",
        "tier_cxl",
        "tier_pmem",
    ),
    "no_tier": (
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
    ),
    "minimal_a": (
        "used_ratio",
        "free_ratio",
        "hotness_cpu0_topk",
        "hotness_cpu1_topk",
        "node_timer",
        "tier_dram",
        "tier_cxl",
        "tier_pmem",
    ),
    "minimal_b": (
        "used_ratio",
        "free_ratio",
        "hotness_cpu0_sum",
        "hotness_cpu1_sum",
        "node_timer",
        "tier_dram",
        "tier_cxl",
        "tier_pmem",
    ),
    "minimal_c": (
        "used_ratio",
        "free_ratio",
        "hotness_cpu0_topk",
        "hotness_cpu1_topk",
        "cold_page_count",
        "hot_page_count",
        "node_timer",
        "is_cpu0_domain",
        "is_cpu1_domain",
    ),
}


class PageAccessTrace:
    """Loads two CPU page-access traces and maintains EWMA hotness."""

    def __init__(
        self,
        cpu0_path: str,
        cpu1_path: str,
        num_pages: Optional[int] = None,
        alpha: float = 0.02,
        auto_zero_base: bool = True,
    ):
        self.cpu0_trace = np.loadtxt(cpu0_path, dtype=int)
        self.cpu1_trace = np.loadtxt(cpu1_path, dtype=int)

        if self.cpu0_trace.ndim == 0:
            self.cpu0_trace = self.cpu0_trace.reshape(1)
        if self.cpu1_trace.ndim == 0:
            self.cpu1_trace = self.cpu1_trace.reshape(1)

        if len(self.cpu0_trace) != len(self.cpu1_trace):
            raise ValueError(
                f"Trace length mismatch: cpu0={len(self.cpu0_trace)}, cpu1={len(self.cpu1_trace)}"
            )

        # If the trace is encoded as 1..N instead of 0..N-1, convert it.
        if auto_zero_base:
            all_valid = np.concatenate(
                [self.cpu0_trace[self.cpu0_trace >= 0], self.cpu1_trace[self.cpu1_trace >= 0]]
            )
            if all_valid.size > 0:
                min_id = int(np.min(all_valid))
                max_id = int(np.max(all_valid))
                if num_pages is not None and min_id == 1 and max_id <= num_pages:
                    self.cpu0_trace = np.where(self.cpu0_trace >= 0, self.cpu0_trace - 1, -1)
                    self.cpu1_trace = np.where(self.cpu1_trace >= 0, self.cpu1_trace - 1, -1)

        all_valid = np.concatenate(
            [self.cpu0_trace[self.cpu0_trace >= 0], self.cpu1_trace[self.cpu1_trace >= 0]]
        )
        inferred_pages = int(np.max(all_valid)) + 1 if all_valid.size > 0 else 1
        self.num_pages = int(num_pages) if num_pages is not None else inferred_pages
        if inferred_pages > self.num_pages:
            raise ValueError(
                f"Trace contains page id {inferred_pages - 1}, but num_pages={self.num_pages}. "
                "Increase --total-pages or check whether your trace is 1-based."
            )

        self.alpha = float(alpha)
        self.seq_len = len(self.cpu0_trace)
        self.ewma_cpu0 = np.zeros(self.num_pages, dtype=np.float32)
        self.ewma_cpu1 = np.zeros(self.num_pages, dtype=np.float32)
        self.step_idx = 0

    def reset(self, start_idx: int = 0) -> Tuple[np.ndarray, np.ndarray]:
        self.ewma_cpu0.fill(0.0)
        self.ewma_cpu1.fill(0.0)
        self.step_idx = int(start_idx) % self.seq_len
        return self.ewma_cpu0.copy(), self.ewma_cpu1.copy()

    def current_access(self) -> Tuple[int, int]:
        idx = self.step_idx % self.seq_len
        return int(self.cpu0_trace[idx]), int(self.cpu1_trace[idx])

    def advance_ewma(self) -> Tuple[np.ndarray, np.ndarray]:
        self.ewma_cpu0 *= 1.0 - self.alpha
        self.ewma_cpu1 *= 1.0 - self.alpha

        p0, p1 = self.current_access()
        if 0 <= p0 < self.num_pages:
            self.ewma_cpu0[p0] += self.alpha
        if 0 <= p1 < self.num_pages:
            self.ewma_cpu1[p1] += self.alpha

        self.step_idx += 1
        return self.ewma_cpu0.copy(), self.ewma_cpu1.copy()


class NodeLevelMemoryTieringEnv(gym.Env):
    """
    Node-level memory-tiering MDP.

    Action encoding:
      0: IDLE
      1..: directed node pair src -> dst

    If dst has free capacity:
      Move the best page from src to dst.

    If dst is full:
      Swap the best page in src with the least-harmful victim in dst.
      This is what lets PPO learn promotion even when fast memory is full.
    """

    metadata = {"render_modes": []}

    def __init__(
        self,
        cpu0_path: str = "cpu0.txt",
        cpu1_path: str = "cpu1.txt",
        num_pages: Optional[int] = None,
        capacities: Optional[List[int]] = None,
        alpha: float = 0.02,
        episode_len: Optional[int] = None,
        random_start: bool = True,
        cooldown_steps: int = 0,
        min_net_benefit: float = 0.0,
        transfer_penalty_scale: float = 0.0,
        latency_norm: float = 40.0,
        timer_norm: float = 4.0,
        feature_set: str = "full",
        seed: Optional[int] = None,
    ):
        super().__init__()
        self.rng = np.random.default_rng(seed)

        self.trace = PageAccessTrace(
            cpu0_path=cpu0_path,
            cpu1_path=cpu1_path,
            num_pages=num_pages,
            alpha=alpha,
            auto_zero_base=True,
        )
        self.num_pages = self.trace.num_pages

        # Default topology: 2 CPUs and 6 NUMA nodes.
        # Node 0: CPU0 DRAM, Node 1: CPU1 DRAM,
        # Node 2: CPU0 CXL,  Node 3: CPU0 PMEM,
        # Node 4: CPU1 CXL,  Node 5: CPU1 CXL/PMEM-like.
        self.slit = np.array(
            [
                [10, 21, 17, 25, 28, 28],
                [21, 10, 28, 36, 17, 17],
                [17, 28, 10, 21, 36, 36],
                [25, 36, 21, 10, 45, 45],
                [28, 17, 36, 45, 10, 21],
                [28, 17, 36, 45, 21, 10],
            ],
            dtype=np.float32,
        )
        self.n_nodes = int(self.slit.shape[0])
        self.cpu0_nodes = {0, 2, 3}
        self.cpu1_nodes = {1, 4, 5}

        if capacities is None:
            capacities = [120, 120, 120, 120, 120, 120]
        self.capacities = np.asarray(capacities, dtype=np.int32)
        if len(self.capacities) != self.n_nodes:
            raise ValueError("capacities length must match number of NUMA nodes")
        if self.num_pages > int(np.sum(self.capacities)):
            raise ValueError(
                f"Cannot fit {self.num_pages} pages into {int(np.sum(self.capacities))} slots"
            )

        self.episode_len = int(episode_len) if episode_len is not None else self.trace.seq_len
        self.random_start = bool(random_start)
        self.cooldown_steps = int(cooldown_steps)
        self.min_net_benefit = float(min_net_benefit)
        # Default is 0: migration is NOT directly penalized in reward/selector.
        # Its cost appears through node_timers/upi_timer resource blocking.
        # You can set this to a tiny value, e.g. 0.001, only for numerical tie-breaking.
        self.transfer_penalty_scale = float(transfer_penalty_scale)
        self.latency_norm = float(latency_norm)
        self.timer_norm = float(timer_norm)
        if feature_set not in FEATURE_SETS:
            raise ValueError(f"Unknown feature_set={feature_set!r}; choose one of {sorted(FEATURE_SETS)}")
        self.feature_set = feature_set
        self.enabled_node_features = tuple(FEATURE_SETS[feature_set])
        self.topk_pages = 3
        self.hot_page_threshold = float(alpha)
        self.cold_page_threshold = float(alpha) * 0.25

        self.pair_actions: List[Tuple[int, int]] = [
            (s, d) for s in range(self.n_nodes) for d in range(self.n_nodes) if s != d
        ]
        self.idle_action = 0
        self.action_space = spaces.Discrete(1 + len(self.pair_actions))

        # Observation = selected node-level indicators only. Action, reward,
        # masks, capacity, and timer dynamics are independent of this list.
        self.node_feature_dim = len(self.enabled_node_features)
        obs_dim = self.n_nodes * self.node_feature_dim
        self.observation_space = spaces.Box(
            low=-10.0, high=10.0, shape=(obs_dim,), dtype=np.float32
        )

        # Runtime state.
        self.current_locations = np.zeros(self.num_pages, dtype=np.int32)
        self.ewma_cpu0 = np.zeros(self.num_pages, dtype=np.float32)
        self.ewma_cpu1 = np.zeros(self.num_pages, dtype=np.float32)
        self.node_timers = np.zeros(self.n_nodes, dtype=np.int32)
        self.upi_timer = 0
        self.cooldown = np.zeros(self.num_pages, dtype=np.int32)
        self.current_step = 0

        # Metrics.
        self.total_latency = 0.0
        self.total_reward = 0.0
        self.migration_count = 0
        self.swap_count = 0
        self.idle_count = 0
        self.invalid_count = 0
        self.pingpong_count = 0
        self.prev_node_before_last_move = np.full(self.num_pages, -1, dtype=np.int32)
        self.last_mig_step = np.full(self.num_pages, -10**9, dtype=np.int32)
        self.pingpong_window = 32
        self.resource_busy_steps = 0
        self.upi_busy_steps = 0
        self.valid_action_accum = 0.0
        self.masked_action_accum = 0.0

    def _crosses_upi(self, src: int, dst: int) -> bool:
        return (src in self.cpu0_nodes and dst in self.cpu1_nodes) or (
            src in self.cpu1_nodes and dst in self.cpu0_nodes
        )

    def _migration_duration(self, src: int, dst: int) -> int:
        """Return how many FUTURE steps the migration blocks resources.

        User-intended semantics:
          SLIT 0..19  -> 0 blocked future steps
          SLIT 20..39 -> 1 blocked future step
          SLIT 40..59 -> 2 blocked future steps

        Examples from the project discussion:
          SLIT 11 => 0, so the next step sees UPI/node resources clean.
          SLIT 21 => 1, so the next step still sees UPI/node resources blocked.
        """
        distance = int(self.slit[src, dst])
        return max(0, distance // 20)

    def _path_available(self, src: int, dst: int) -> bool:
        if src == dst:
            return False
        if self.node_timers[src] > 0 or self.node_timers[dst] > 0:
            return False
        if self._crosses_upi(src, dst) and self.upi_timer > 0:
            return False
        return True

    def _move_benefit_without_cost(self, page: int, dst: int) -> float:
        cur = int(self.current_locations[page])
        if cur == dst:
            return -1.0e30
        saved0 = float(self.ewma_cpu0[page]) * (float(self.slit[0, cur]) - float(self.slit[0, dst]))
        saved1 = float(self.ewma_cpu1[page]) * (float(self.slit[1, cur]) - float(self.slit[1, dst]))
        return saved0 + saved1

    def _tiny_transfer_penalty(self, src: int, dst: int) -> float:
        # Default is exactly 0. This keeps the reward physical interpretation clean:
        # migration hurts only by blocking future node/UPI resources.
        if self.transfer_penalty_scale <= 0.0:
            return 0.0
        duration = self._migration_duration(src, dst)
        return self.transfer_penalty_scale * duration

    def _move_score(self, page: int, dst: int) -> float:
        # Selector score. By default this is pure immediate access-latency saving.
        # No exact migration penalty is subtracted unless --transfer-penalty-scale is nonzero.
        src = int(self.current_locations[page])
        return self._move_benefit_without_cost(page, dst) - self._tiny_transfer_penalty(src, dst)

    def _best_page_from_src_to_dst(self, src: int, dst: int) -> Tuple[Optional[int], float, int]:
        candidates = np.where((self.current_locations == src) & (self.cooldown == 0))[0]
        if candidates.size == 0:
            return None, -1.0e30, 0

        scores = np.array([self._move_score(int(p), dst) for p in candidates], dtype=np.float32)
        best_idx = int(np.argmax(scores))
        return int(candidates[best_idx]), float(scores[best_idx]), int(candidates.size)

    def _select_best_candidate(
        self, src: int, dst: int, require_positive: bool = True
    ) -> MoveChoice:
        if not self._path_available(src, dst):
            return MoveChoice(False, src, dst)

        wls = np.bincount(self.current_locations, minlength=self.n_nodes)
        page, page_score, _ = self._best_page_from_src_to_dst(src, dst)
        if page is None:
            return MoveChoice(False, src, dst)

        # Direct move if dst has space.
        if wls[dst] < self.capacities[dst]:
            valid = (page_score > self.min_net_benefit) if require_positive else True
            return MoveChoice(valid, src, dst, page=page, score=page_score, is_swap=False)

        # If dst is full, do a swap-like admission:
        # best src page goes to dst, least harmful dst victim goes back to src.
        victim, victim_score, _ = self._best_page_from_src_to_dst(dst, src)
        if victim is None:
            return MoveChoice(False, src, dst)

        total_score = page_score + victim_score
        valid = (total_score > self.min_net_benefit) if require_positive else True
        return MoveChoice(
            valid, src, dst, page=page, victim=victim, score=total_score, is_swap=True
        )

    def _build_obs(self) -> np.ndarray:
        wls = np.bincount(self.current_locations, minlength=self.n_nodes).astype(np.float32)
        node_features: List[float] = []

        for n in range(self.n_nodes):
            pages = np.where(self.current_locations == n)[0]
            if pages.size == 0:
                sum0 = sum1 = topk0 = topk1 = 0.0
                cold_count = hot_count = 0.0
            else:
                h0 = self.ewma_cpu0[pages]
                h1 = self.ewma_cpu1[pages]
                sum0 = float(np.sum(h0))
                sum1 = float(np.sum(h1))
                topk = min(self.topk_pages, int(pages.size))
                topk0 = float(np.sum(np.sort(h0)[-topk:]))
                topk1 = float(np.sum(np.sort(h1)[-topk:]))
                page_hotness = np.maximum(h0, h1)
                cold_count = float(np.sum(page_hotness <= self.cold_page_threshold))
                hot_count = float(np.sum(page_hotness >= self.hot_page_threshold))

            cap = float(max(1, self.capacities[n]))
            values = {
                "used_ratio": float(wls[n] / cap),
                "free_ratio": float((cap - wls[n]) / cap),
                "hotness_cpu0_sum": sum0,
                "hotness_cpu1_sum": sum1,
                "hotness_cpu0_topk": topk0,
                "hotness_cpu1_topk": topk1,
                "cold_page_count": cold_count / cap,
                "hot_page_count": hot_count / cap,
                "node_timer": float(self.node_timers[n]) / self.timer_norm,
                "is_cpu0_domain": 1.0 if n in self.cpu0_nodes else 0.0,
                "is_cpu1_domain": 1.0 if n in self.cpu1_nodes else 0.0,
                "tier_dram": 1.0 if n in (0, 1) else 0.0,
                "tier_cxl": 1.0 if n in (2, 4, 5) else 0.0,
                "tier_pmem": 1.0 if n == 3 else 0.0,
            }
            node_features.extend(values[name] for name in self.enabled_node_features)

        obs = np.asarray(node_features, dtype=np.float32)
        return np.clip(obs, -10.0, 10.0)

    def action_masks(self) -> np.ndarray:
        mask = np.zeros(self.action_space.n, dtype=bool)
        mask[self.idle_action] = True
        for i, (src, dst) in enumerate(self.pair_actions, start=1):
            choice = self._select_best_candidate(src, dst, require_positive=True)
            mask[i] = choice.valid
        return mask

    def reset(self, seed: Optional[int] = None, options: Optional[dict] = None):
        super().reset(seed=seed)
        if seed is not None:
            self.rng = np.random.default_rng(seed)

        if self.random_start and self.trace.seq_len > self.episode_len + 1:
            start_idx = int(self.rng.integers(0, self.trace.seq_len - self.episode_len))
        else:
            start_idx = 0
        self.ewma_cpu0, self.ewma_cpu1 = self.trace.reset(start_idx=start_idx)

        available_slots = np.repeat(np.arange(self.n_nodes, dtype=np.int32), self.capacities)
        self.rng.shuffle(available_slots)
        self.current_locations = available_slots[: self.num_pages].copy()

        self.node_timers.fill(0)
        self.upi_timer = 0
        self.cooldown.fill(0)
        self.current_step = 0

        self.total_latency = 0.0
        self.total_reward = 0.0
        self.migration_count = 0
        self.swap_count = 0
        self.idle_count = 0
        self.invalid_count = 0
        self.pingpong_count = 0
        self.resource_busy_steps = 0
        self.upi_busy_steps = 0
        self.valid_action_accum = 0.0
        self.masked_action_accum = 0.0
        self.prev_node_before_last_move.fill(-1)
        self.last_mig_step.fill(-10**9)

        obs = self._build_obs()
        return obs, {}

    def _record_pingpong(self, page: int, old: int, new: int) -> None:
        if (
            self.prev_node_before_last_move[page] == new
            and self.current_step - int(self.last_mig_step[page]) <= self.pingpong_window
        ):
            self.pingpong_count += 1
        self.prev_node_before_last_move[page] = old
        self.last_mig_step[page] = self.current_step

    def _apply_one_move(self, page: int, dst: int) -> float:
        old = int(self.current_locations[page])
        if old == dst:
            return 0.0

        # duration means how many FUTURE decisions should see this resource busy.
        # Since timers are decremented once at the end of step(), store duration+1
        # only when duration > 0. If duration == 0, the next step is clean.
        duration = self._migration_duration(old, dst)
        timer_value = duration + 1 if duration > 0 else 0
        tiny_penalty = self._tiny_transfer_penalty(old, dst)

        self.current_locations[page] = dst
        if self.cooldown_steps > 0:
            self.cooldown[page] = self.cooldown_steps
        if timer_value > 0:
            self.node_timers[old] = max(int(self.node_timers[old]), timer_value)
            self.node_timers[dst] = max(int(self.node_timers[dst]), timer_value)
            if self._crosses_upi(old, dst):
                self.upi_timer = max(int(self.upi_timer), timer_value)

        self.migration_count += 1
        self._record_pingpong(page, old, dst)
        return tiny_penalty

    def _current_access_latency(self) -> float:
        p0, p1 = self.trace.current_access()
        lat0 = 0.0
        lat1 = 0.0
        if 0 <= p0 < self.num_pages:
            lat0 = float(self.slit[0, int(self.current_locations[p0])])
        if 0 <= p1 < self.num_pages:
            lat1 = float(self.slit[1, int(self.current_locations[p1])])
        return lat0 + lat1

    def step(self, action: int):
        action = int(action)
        migration_cost = 0.0
        selected: Optional[MoveChoice] = None

        if action == self.idle_action:
            self.idle_count += 1
        else:
            src, dst = self.pair_actions[action - 1]
            selected = self._select_best_candidate(src, dst, require_positive=False)
            if not selected.valid:
                self.invalid_count += 1
            else:
                if selected.page is not None:
                    migration_cost += self._apply_one_move(selected.page, dst)
                if selected.is_swap and selected.victim is not None:
                    migration_cost += self._apply_one_move(selected.victim, src)
                    self.swap_count += 1

        access_latency = self._current_access_latency()
        # Main reward: access latency only. migration_cost is normally zero.
        # Resource blocking is the real migration cost because it masks future actions.
        reward = -(access_latency / self.latency_norm) - migration_cost

        self.total_latency += access_latency
        self.total_reward += reward

        # Advance trace/hotness after measuring the current timeslice.
        self.ewma_cpu0, self.ewma_cpu1 = self.trace.advance_ewma()
        self.current_step += 1

        # Timers and cooldowns affect future actions. Because _apply_one_move stores
        # duration+1 when duration > 0, after this decrement the next obs/mask sees
        # exactly duration remaining blocked future steps.
        self.node_timers = np.maximum(0, self.node_timers - 1)
        self.upi_timer = max(0, int(self.upi_timer) - 1)
        self.cooldown = np.maximum(0, self.cooldown - 1)

        # Track the resources visible to the next decision, after timer update.
        if np.any(self.node_timers > 0) or self.upi_timer > 0:
            self.resource_busy_steps += 1
        if self.upi_timer > 0:
            self.upi_busy_steps += 1

        raw_mask = self.action_masks()
        self.valid_action_accum += float(np.sum(raw_mask))
        self.masked_action_accum += float(self.action_space.n - np.sum(raw_mask))

        terminated = False
        truncated = self.current_step >= self.episode_len
        obs = self._build_obs()

        info = {
            "access_latency": access_latency,
            "migration_cost": migration_cost,
            "migration_count": self.migration_count,
            "swap_count": self.swap_count,
            "idle_count": self.idle_count,
            "invalid_count": self.invalid_count,
            "pingpong_count": self.pingpong_count,
            "action_score": selected.score if selected is not None else 0.0,
            "is_swap": selected.is_swap if selected is not None else False,
        }
        if truncated:
            info["episode_summary"] = self.get_metrics()

        return obs, float(reward), terminated, truncated, info

    def get_metrics(self) -> Dict[str, float]:
        steps = max(1, self.current_step)
        return {
            "avg_latency": self.total_latency / steps,
            "total_latency": self.total_latency,
            "total_reward": self.total_reward,
            "migration_count": float(self.migration_count),
            "swap_count": float(self.swap_count),
            "idle_ratio": self.idle_count / steps,
            "invalid_count": float(self.invalid_count),
            "pingpong_count": float(self.pingpong_count),
            "pingpong_per_migration": self.pingpong_count / max(1, self.migration_count),
            "resource_busy_ratio": self.resource_busy_steps / steps,
            "upi_busy_ratio": self.upi_busy_steps / steps,
            "avg_valid_actions": self.valid_action_accum / steps,
            "avg_masked_actions": self.masked_action_accum / steps,
        }

    def summarize_action(self, action: int) -> Dict[str, object]:
        """Return a preview of what the current action would do before step()."""
        action = int(action)
        if action == self.idle_action:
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

        src, dst = self.pair_actions[action - 1]
        choice = self._select_best_candidate(src, dst, require_positive=False)
        return {
            "action_type": "SWAP" if choice.is_swap else "MOVE",
            "src": src,
            "dst": dst,
            "page": -1 if choice.page is None else int(choice.page),
            "victim": -1 if choice.victim is None else int(choice.victim),
            "is_swap": bool(choice.is_swap),
            "score": float(choice.score),
            "duration": int(self._migration_duration(src, dst)) if choice.valid else 0,
            "crosses_upi": bool(self._crosses_upi(src, dst)),
            "valid": bool(choice.valid),
        }



class MetricsCallback(BaseCallback):
    """Periodically prints custom environment metrics from Monitor infos."""

    def __init__(self, print_freq: int = 20_000, verbose: int = 0):
        super().__init__(verbose)
        self.print_freq = int(print_freq)

    def _on_step(self) -> bool:
        if self.num_timesteps % self.print_freq == 0:
            infos = self.locals.get("infos", [])
            for info in infos:
                if "episode_summary" in info:
                    s = info["episode_summary"]
                    print(
                        f"[step {self.num_timesteps}] "
                        f"avg_lat={s['avg_latency']:.3f}, "
                        f"mig={s['migration_count']:.0f}, "
                        f"swap={s['swap_count']:.0f}, "
                        f"idle={s['idle_ratio']:.2f}, "
                        f"pingpong/mig={s['pingpong_per_migration']:.3f}, "
                        f"busy={s['resource_busy_ratio']:.2f}, "
                        f"valid_act={s['avg_valid_actions']:.1f}"
                    )
        return True


def make_env(args: argparse.Namespace, random_start: bool = True) -> NodeLevelMemoryTieringEnv:
    return NodeLevelMemoryTieringEnv(
        cpu0_path=args.cpu0,
        cpu1_path=args.cpu1,
        num_pages=args.total_pages,
        capacities=args.capacities,
        alpha=args.alpha,
        episode_len=args.episode_len,
        random_start=random_start,
        cooldown_steps=args.cooldown,
        min_net_benefit=args.min_benefit,
        transfer_penalty_scale=args.transfer_penalty_scale,
        latency_norm=args.latency_norm,
        feature_set=args.feature_set,
        seed=args.seed,
    )


def run_no_migration_baseline(args: argparse.Namespace) -> Dict[str, float]:
    env = make_env(args, random_start=False)
    obs, _ = env.reset(seed=args.seed)
    done = False
    while not done:
        obs, reward, terminated, truncated, info = env.step(env.idle_action)
        done = terminated or truncated
    return env.get_metrics()


def run_greedy_baseline(args: argparse.Namespace) -> Dict[str, float]:
    env = make_env(args, random_start=False)
    obs, _ = env.reset(seed=args.seed)
    done = False
    while not done:
        mask = env.action_masks()
        best_action = env.idle_action
        best_score = -1.0e30
        for a in np.where(mask)[0]:
            if a == env.idle_action:
                continue
            src, dst = env.pair_actions[int(a) - 1]
            choice = env._select_best_candidate(src, dst, require_positive=True)
            if choice.valid and choice.score > best_score:
                best_score = choice.score
                best_action = int(a)
        obs, reward, terminated, truncated, info = env.step(best_action)
        done = terminated or truncated
    return env.get_metrics()


def evaluate_model(model: MaskablePPO, args: argparse.Namespace) -> Dict[str, float]:
    env = make_env(args, random_start=False)
    obs, _ = env.reset(seed=args.seed)
    done = False
    while not done:
        action, _ = model.predict(obs, deterministic=True, action_masks=env.action_masks())
        obs, reward, terminated, truncated, info = env.step(int(action))
        done = terminated or truncated
    return env.get_metrics()


def trace_policy(
    model: MaskablePPO,
    args: argparse.Namespace,
    csv_path: str,
    log_path: str,
    deterministic: bool = True,
) -> Dict[str, float]:
    """Run one evaluation episode and dump the concrete migration trace."""
    env = make_env(args, random_start=False)
    obs, _ = env.reset(seed=args.seed)

    with open(csv_path, "w", newline="") as csv_f, open(log_path, "w") as log_f:
        fieldnames = [
            "step",
            "trace_idx",
            "cpu0_access",
            "cpu1_access",
            "action_id",
            "action_type",
            "src",
            "dst",
            "page",
            "victim",
            "is_swap",
            "score",
            "duration",
            "crosses_upi",
            "valid",
            "access_latency",
            "reward",
            "node_timers_before",
            "upi_timer_before",
            "node_timers_after",
            "upi_timer_after",
            "waterlevels_after",
            "migration_count_total",
            "swap_count_total",
            "pingpong_count_total",
            "valid_action_count",
        ]
        writer = csv.DictWriter(csv_f, fieldnames=fieldnames)
        writer.writeheader()

        done = False
        while not done:
            mask = env.action_masks()
            action, _ = model.predict(obs, deterministic=deterministic, action_masks=mask)
            action = int(action)

            p0, p1 = env.trace.current_access()
            trace_idx = env.trace.step_idx % env.trace.seq_len
            preview = env.summarize_action(action)
            node_timers_before = env.node_timers.copy()
            upi_timer_before = int(env.upi_timer)

            obs, reward, terminated, truncated, info = env.step(action)
            done = terminated or truncated

            waterlevels = np.bincount(env.current_locations, minlength=env.n_nodes)
            row = {
                "step": env.current_step - 1,
                "trace_idx": trace_idx,
                "cpu0_access": p0,
                "cpu1_access": p1,
                "action_id": action,
                **preview,
                "access_latency": float(info.get("access_latency", 0.0)),
                "reward": float(reward),
                "node_timers_before": " ".join(map(str, node_timers_before.tolist())),
                "upi_timer_before": upi_timer_before,
                "node_timers_after": " ".join(map(str, env.node_timers.tolist())),
                "upi_timer_after": int(env.upi_timer),
                "waterlevels_after": " ".join(map(str, waterlevels.tolist())),
                "migration_count_total": env.migration_count,
                "swap_count_total": env.swap_count,
                "pingpong_count_total": env.pingpong_count,
                "valid_action_count": int(np.sum(mask)),
            }
            writer.writerow(row)

            if preview["action_type"] == "IDLE":
                log_f.write(
                    f"Step {row['step']:05d} | access=({p0},{p1}) | IDLE | "
                    f"lat={row['access_latency']:.1f} | valid_actions={row['valid_action_count']}\n"
                )
            elif preview["is_swap"]:
                log_f.write(
                    f"Step {row['step']:05d} | access=({p0},{p1}) | SWAP "
                    f"P{preview['page']} {preview['src']}->{preview['dst']} + "
                    f"P{preview['victim']} {preview['dst']}->{preview['src']} | "
                    f"score={preview['score']:.4f} dur={preview['duration']} "
                    f"upi={int(preview['crosses_upi'])} | lat={row['access_latency']:.1f}\n"
                )
            else:
                log_f.write(
                    f"Step {row['step']:05d} | access=({p0},{p1}) | MOVE "
                    f"P{preview['page']} {preview['src']}->{preview['dst']} | "
                    f"score={preview['score']:.4f} dur={preview['duration']} "
                    f"upi={int(preview['crosses_upi'])} | lat={row['access_latency']:.1f}\n"
                )

    return env.get_metrics()


def print_metrics(title: str, metrics: Dict[str, float]) -> None:
    print(f"\n[{title}]")
    for k, v in metrics.items():
        print(f"  {k:24s}: {v:.6f}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cpu0", type=str, default="cpu0.txt")
    parser.add_argument("--cpu1", type=str, default="cpu1.txt")
    parser.add_argument("--total-pages", type=int, default=None)
    parser.add_argument("--preset", type=str, choices=["large", "small", "custom"], default="custom",
                        help="large: 607 pages, cap 120/node. small: 25 pages, cap 5/node. custom: use explicit args.")
    parser.add_argument("--capacities", type=int, nargs="+", default=None,
                        help="Either one integer capacity per node or a 6-item list. Overrides --capacity-per-node.")
    parser.add_argument("--capacity-per-node", type=int, default=None)
    parser.add_argument("--episode-len", type=int, default=None)
    parser.add_argument("--timesteps", type=int, default=2_000_000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--feature-set", type=str, choices=sorted(FEATURE_SETS), default="full",
                        help="Node-level observation feature set for ablation.")

    # Environment knobs.
    parser.add_argument("--alpha", type=float, default=0.02)
    parser.add_argument("--cooldown", type=int, default=0,
                        help="Default 0. Set >0 only if you want extra anti-thrashing hysteresis.")
    parser.add_argument("--min-benefit", type=float, default=0.0,
                        help="Default 0: allow any immediately positive latency-saving move.")
    parser.add_argument("--transfer-penalty-scale", type=float, default=0.0,
                        help="Default 0: migration has no direct reward penalty; only resource jam matters.")
    parser.add_argument("--latency-norm", type=float, default=40.0)
    # Migration resource blocking duration is fixed as floor(SLIT / 20).
    # Example: SLIT 11 -> 0 future blocked steps; SLIT 21 -> 1.

    # PPO knobs.
    parser.add_argument("--learning-rate", type=float, default=3e-4)
    parser.add_argument("--gamma", type=float, default=0.995)
    parser.add_argument("--n-steps", type=int, default=1024)
    parser.add_argument("--batch-size", type=int, default=256)
    parser.add_argument("--ent-coef", type=float, default=0.01)
    parser.add_argument("--model-out", type=str, default="memory_tiering_node_ppo")
    parser.add_argument("--trace-csv", type=str, default="migration_trace.csv",
                        help="CSV file for deterministic PPO migration trace after training.")
    parser.add_argument("--trace-log", type=str, default="migration_trace.log",
                        help="Human-readable migration trace after training.")
    args = parser.parse_args()

    if args.preset == "large":
        if args.total_pages is None:
            args.total_pages = 607
        if args.capacity_per_node is None and args.capacities is None:
            args.capacity_per_node = 120
    elif args.preset == "small":
        if args.total_pages is None:
            args.total_pages = 25
        if args.capacity_per_node is None and args.capacities is None:
            args.capacity_per_node = 5

    if args.capacities is None:
        cap = args.capacity_per_node if args.capacity_per_node is not None else 120
        args.capacities = [cap] * 6
    elif len(args.capacities) == 1:
        args.capacities = [args.capacities[0]] * 6

    if len(args.capacities) != 6:
        raise ValueError("--capacities must be either one integer or six integers")
    if args.total_pages is not None and args.total_pages > sum(args.capacities):
        raise ValueError(
            f"total_pages={args.total_pages} exceeds total capacity={sum(args.capacities)}"
        )

    return args


def main() -> None:
    args = parse_args()

    print("Running baselines before PPO training...")
    no_mig = run_no_migration_baseline(args)
    greedy = run_greedy_baseline(args)
    print_metrics("No migration baseline", no_mig)
    print_metrics("Greedy benefit baseline", greedy)

    base_env = make_env(args, random_start=True)
    env = Monitor(base_env)

    model = MaskablePPO(
        policy="MlpPolicy",
        env=env,
        verbose=1,
        tensorboard_log="./logs_node_level/",
        learning_rate=args.learning_rate,
        gamma=args.gamma,
        n_steps=args.n_steps,
        batch_size=args.batch_size,
        ent_coef=args.ent_coef,
        seed=args.seed,
    )

    print("\nTraining MaskablePPO node-level policy...")
    model.learn(total_timesteps=args.timesteps, callback=MetricsCallback())
    model.save(args.model_out)
    print(f"Saved model to {args.model_out}.zip")

    ppo_metrics = evaluate_model(model, args)
    print_metrics("PPO deterministic evaluation", ppo_metrics)

    trace_metrics = trace_policy(model, args, args.trace_csv, args.trace_log, deterministic=True)
    print(f"\nSaved deterministic migration trace to {args.trace_csv}")
    print(f"Saved human-readable migration log to {args.trace_log}")

    print("\nImprovement summary:")
    print(
        f"  vs no migration avg latency: "
        f"{100.0 * (no_mig['avg_latency'] - ppo_metrics['avg_latency']) / max(1e-9, no_mig['avg_latency']):.2f}%"
    )
    print(
        f"  vs greedy avg latency: "
        f"{100.0 * (greedy['avg_latency'] - ppo_metrics['avg_latency']) / max(1e-9, greedy['avg_latency']):.2f}%"
    )


if __name__ == "__main__":
    main()
