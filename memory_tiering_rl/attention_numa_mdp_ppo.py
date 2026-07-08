#!/usr/bin/env python3
"""
attention_numa_mdp_ppo.py

Attention-based node-level MDP/PPO for memory tiering.

Training scope:
  - CPU trace counts: c1, c2, c3 by default
  - NUMA structures: 5 templates, 3/4/6/7/9 nodes
  - Each episode randomly chooses one trace pattern and one NUMA topology.

Action space:
  - fixed maximum action count for MAX_NODES=9:
      1 + MAX_NODES * (MAX_NODES - 1) = 73
  - action 0 = IDLE
  - action >0 maps to src_node -> dst_node
  - for topology with fewer than 9 nodes, dummy-node actions are masked.

Policy:
  - each action src->dst is scored by an attention network
  - attention sees all nodes' waterlevel/capacity/hotness/timer/tier
  - attention also sees SLIT and UPI relation of every node relative to src/dst

Baselines included:
  - no migration
  - greedy immediate-benefit heuristic
  - Linux-like heuristic
  - learned MDP policy
"""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

MAX_NODES = 9
MAX_ACTIONS = 1 + MAX_NODES * (MAX_NODES - 1)
IDLE_ACTION = 0
NODE_TYPE_TO_RANK = {"DRAM": 0, "CXL": 1, "PMEM": 2}
NODE_FEATURE_DIM = 12
REL_FEATURE_DIM = 10


@dataclass
class NumaTopology:
    name: str
    cpu_nodes: List[int]
    node_types: List[str]
    cpu_domain: List[int]
    capacity_ratio: List[float]
    slit: List[List[int]]

    def __post_init__(self):
        n = len(self.node_types)
        assert n <= MAX_NODES
        assert len(self.cpu_domain) == n
        assert len(self.capacity_ratio) == n
        assert len(self.slit) == n
        assert all(len(row) == n for row in self.slit)


def build_topologies() -> List[NumaTopology]:
    return [
        NumaTopology(
            "T1_1cpu_3node_dram_cxl_pmem",
            [0],
            ["DRAM", "CXL", "PMEM"],
            [0, 0, 0],
            [1.0, 1.0, 2.0],
            [[10, 17, 28], [17, 10, 21], [28, 21, 10]],
        ),
        NumaTopology(
            "T2_2cpu_4node_balanced_dram_cxl",
            [0, 1],
            ["DRAM", "DRAM", "CXL", "CXL"],
            [0, 1, 0, 1],
            [1.0, 1.0, 1.0, 1.0],
            [[10, 21, 17, 28], [21, 10, 28, 17], [17, 28, 10, 36], [28, 17, 36, 10]],
        ),
        NumaTopology(
            "T3_2cpu_6node_dram_cxl_pmem",
            [0, 1],
            ["DRAM", "DRAM", "CXL", "PMEM", "CXL", "CXL"],
            [0, 1, 0, -1, 1, 1],
            [1.0, 1.0, 1.0, 2.0, 1.0, 1.0],
            [
                [10, 21, 17, 25, 28, 28],
                [21, 10, 28, 36, 17, 17],
                [17, 28, 10, 21, 36, 36],
                [25, 36, 21, 10, 45, 45],
                [28, 17, 36, 45, 10, 21],
                [28, 17, 36, 45, 21, 10],
            ],
        ),
        NumaTopology(
            "T4_3cpu_7node_dram_cxl_shared_pmem",
            [0, 1, 2],
            ["DRAM", "DRAM", "DRAM", "CXL", "CXL", "CXL", "PMEM"],
            [0, 1, 2, 0, 1, 2, -1],
            [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 2.0],
            [
                [10, 21, 28, 17, 36, 40, 32],
                [21, 10, 21, 36, 17, 36, 32],
                [28, 21, 10, 40, 36, 17, 32],
                [17, 36, 40, 10, 45, 48, 28],
                [36, 17, 36, 45, 10, 45, 28],
                [40, 36, 17, 48, 45, 10, 28],
                [32, 32, 32, 28, 28, 28, 10],
            ],
        ),
        NumaTopology(
            "T5_4cpu_9node_dram_cxl_shared_pmem",
            [0, 1, 2, 3],
            ["DRAM", "DRAM", "DRAM", "DRAM", "CXL", "CXL", "CXL", "CXL", "PMEM"],
            [0, 1, 2, 3, 0, 1, 2, 3, -1],
            [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 2.0],
            [
                [10, 21, 28, 36, 17, 28, 35, 43, 40],
                [21, 10, 36, 28, 28, 17, 43, 35, 40],
                [28, 36, 10, 21, 35, 43, 17, 28, 40],
                [36, 28, 21, 10, 43, 35, 28, 17, 40],
                [17, 28, 35, 43, 10, 35, 42, 50, 36],
                [28, 17, 43, 35, 35, 10, 50, 42, 36],
                [35, 43, 17, 28, 42, 50, 10, 35, 36],
                [43, 35, 28, 17, 50, 42, 35, 10, 36],
                [40, 40, 40, 40, 36, 36, 36, 36, 10],
            ],
        ),
    ]


def jitter_slit(slit: np.ndarray, rng: np.random.Generator, jitter: int) -> np.ndarray:
    out = np.asarray(slit, dtype=np.float32).copy()
    if jitter <= 0:
        return out
    n = out.shape[0]
    for i in range(n):
        for j in range(i + 1, n):
            v = max(11, int(out[i, j]) + int(rng.integers(-jitter, jitter + 1)))
            out[i, j] = v
            out[j, i] = v
    np.fill_diagonal(out, 10)
    return out


class MultiCpuPattern:
    def __init__(self, name: str, cpu_paths: List[Path], alpha: float):
        self.name = name
        self.cpu_paths = [str(p) for p in cpu_paths]
        self.num_cpus = len(cpu_paths)
        self.alpha = float(alpha)
        traces = []
        for p in cpu_paths:
            arr = np.loadtxt(p, dtype=np.int64)
            if arr.ndim == 0:
                arr = np.asarray([int(arr)], dtype=np.int64)
            traces.append(arr)
        lengths = [len(x) for x in traces]
        if len(set(lengths)) != 1:
            raise ValueError(f"Trace length mismatch for {name}: {lengths}")
        self.traces = traces
        self.seq_len = lengths[0]
        max_page = -1
        for arr in traces:
            valid = arr[arr >= 0]
            if len(valid):
                max_page = max(max_page, int(valid.max()))
        if max_page < 0:
            raise ValueError(f"Pattern {name} has no valid accesses")
        self.num_pages = max_page + 1
        self.ewma = np.zeros((self.num_cpus, self.num_pages), dtype=np.float32)
        self.idx = 0

    def reset(self, start_idx: int = 0) -> np.ndarray:
        self.idx = int(start_idx) % self.seq_len
        self.ewma.fill(0.0)
        self.update_hotness()
        return self.ewma.copy()

    def current_accesses(self) -> List[int]:
        i = self.idx % self.seq_len
        return [int(arr[i]) for arr in self.traces]

    def update_hotness(self) -> np.ndarray:
        self.ewma *= 1.0 - self.alpha
        for cpu_idx, page in enumerate(self.current_accesses()):
            if 0 <= page < self.num_pages:
                self.ewma[cpu_idx, page] += self.alpha
        self.idx += 1
        return self.ewma.copy()

    def metadata(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "num_cpus": self.num_cpus,
            "seq_len": self.seq_len,
            "num_pages": self.num_pages,
            "cpu_paths": self.cpu_paths,
            "active_misses_per_cpu": [int(np.sum(x >= 0)) for x in self.traces],
        }


def load_patterns(trace_dir: str, benchmarks: Sequence[str], scale: int, core_counts: Sequence[int], alpha: float, allow_missing=True):
    root = Path(trace_dir)
    patterns = []
    for bench in benchmarks:
        for c in core_counts:
            paths = [root / f"{bench}_{scale}_c{c}_cpu{i}.txt" for i in range(c)]
            if not all(p.exists() for p in paths):
                missing = [str(p) for p in paths if not p.exists()]
                if allow_missing:
                    print(f"[WARN] missing {bench} c{c}: {missing}; skip")
                    continue
                raise FileNotFoundError(str(missing))
            patterns.append(MultiCpuPattern(f"{bench}_c{c}", paths, alpha))
    if not patterns:
        raise RuntimeError("No patterns loaded")
    return patterns


@dataclass
class EnvConfig:
    patterns: List[MultiCpuPattern]
    topologies: List[NumaTopology]
    base_capacity: int = 120
    episode_len: int = 1024
    seed: int = 0
    topk: int = 5
    latency_norm: float = 40.0
    min_benefit: float = -1e30
    slit_jitter: int = 2
    pingpong_window: int = 32
    enable_upi_timer: bool = True
    random_start: bool = True


class AttentionNumaEnv:
    def __init__(self, cfg: EnvConfig):
        self.cfg = cfg
        self.rng = np.random.default_rng(cfg.seed)
        self.pattern = cfg.patterns[0]
        self.topology = cfg.topologies[0]
        self.n_nodes = 0
        self.num_pages = 1
        self.slit = np.zeros((MAX_NODES, MAX_NODES), dtype=np.float32)
        self.upi = np.zeros((MAX_NODES, MAX_NODES), dtype=np.float32)
        self.node_mask = np.zeros(MAX_NODES, dtype=np.float32)
        self.cpu_domain = np.full(MAX_NODES, -1, dtype=np.int64)
        self.tier_rank = np.zeros(MAX_NODES, dtype=np.float32)
        self.has_cpu = np.zeros(MAX_NODES, dtype=np.float32)
        self.capacity = np.zeros(MAX_NODES, dtype=np.int64)
        self.cpu_domain_to_node: Dict[int, int] = {}
        self.loc = np.zeros(1, dtype=np.int64)
        self.ewma = np.zeros((1, 1), dtype=np.float32)
        self.node_timer = np.zeros(MAX_NODES, dtype=np.int64)
        self.upi_timer = 0
        self.step_id = 0
        self.reset_metrics()

    @staticmethod
    def action_to_pair(action: int) -> Optional[Tuple[int, int]]:
        if action == IDLE_ACTION:
            return None
        idx = action - 1
        src = idx // (MAX_NODES - 1)
        dc = idx % (MAX_NODES - 1)
        dst = dc if dc < src else dc + 1
        return int(src), int(dst)

    @staticmethod
    def pair_to_action(src: int, dst: int) -> int:
        assert src != dst
        dc = dst if dst < src else dst - 1
        return 1 + src * (MAX_NODES - 1) + dc

    def reset_metrics(self):
        self.total_latency = 0.0
        self.total_reward = 0.0
        self.migration_count = 0
        self.idle_count = 0
        self.invalid_count = 0
        self.pingpong_count = 0
        self.resource_busy_steps = 0
        self.upi_busy_steps = 0
        self.valid_action_sum = 0
        self.masked_action_sum = 0
        self.recent_moves: Deque[Tuple[int, int, int, int]] = deque(maxlen=self.cfg.pingpong_window)

    def _load_topology(self, topo: NumaTopology):
        n = len(topo.node_types)
        self.n_nodes = n
        self.node_mask.fill(0.0)
        self.node_mask[:n] = 1.0
        raw_slit = jitter_slit(np.asarray(topo.slit, dtype=np.float32), self.rng, self.cfg.slit_jitter)
        self.slit.fill(0.0)
        self.slit[:n, :n] = raw_slit
        self.cpu_domain.fill(-1)
        self.cpu_domain[:n] = np.asarray(topo.cpu_domain, dtype=np.int64)
        self.cpu_domain_to_node = {i: int(nid) for i, nid in enumerate(topo.cpu_nodes)}
        self.has_cpu.fill(0.0)
        for nid in topo.cpu_nodes:
            self.has_cpu[int(nid)] = 1.0
        self.tier_rank.fill(0.0)
        self.tier_rank[:n] = np.asarray([NODE_TYPE_TO_RANK[t] for t in topo.node_types], dtype=np.float32)
        self.capacity.fill(0)
        self.capacity[:n] = np.asarray([max(1, int(round(self.cfg.base_capacity * r))) for r in topo.capacity_ratio], dtype=np.int64)
        self.upi.fill(0.0)
        for i in range(n):
            for j in range(n):
                if i == j:
                    continue
                di, dj = topo.cpu_domain[i], topo.cpu_domain[j]
                self.upi[i, j] = 1.0 if (di != dj or di == -1 or dj == -1) else 0.0

    def reset(self, seed=None, pattern=None, topology=None):
        if seed is not None:
            self.rng = np.random.default_rng(seed)
        self.pattern = pattern if pattern is not None else self.rng.choice(self.cfg.patterns)
        self.topology = topology if topology is not None else self.rng.choice(self.cfg.topologies)
        self._load_topology(self.topology)
        self.num_pages = self.pattern.num_pages
        total_cap = int(np.sum(self.capacity[:self.n_nodes]))
        if self.num_pages > total_cap:
            scale = math.ceil(self.num_pages / max(1, total_cap))
            self.capacity[:self.n_nodes] *= scale
        max_start = max(1, self.pattern.seq_len - self.cfg.episode_len)
        start = int(self.rng.integers(0, max_start)) if self.cfg.random_start else 0
        self.ewma = self.pattern.reset(start)
        slots = []
        for nid in range(self.n_nodes):
            slots.extend([nid] * int(self.capacity[nid]))
        slots = np.asarray(slots, dtype=np.int64)
        self.rng.shuffle(slots)
        self.loc = slots[:self.num_pages].copy()
        self.node_timer.fill(0)
        self.upi_timer = 0
        self.step_id = 0
        self.reset_metrics()
        return self.get_obs()

    def _cpu_to_domain_node(self, cpu_idx: int) -> int:
        if not self.cpu_domain_to_node:
            return 0
        return int(self.cpu_domain_to_node[cpu_idx % len(self.cpu_domain_to_node)])

    def _node_pages(self, nid: int) -> np.ndarray:
        return np.where(self.loc == nid)[0]

    def _waterlevel(self) -> np.ndarray:
        return np.bincount(self.loc, minlength=MAX_NODES).astype(np.float32)

    def _node_hotness(self):
        local_sum = np.zeros(MAX_NODES, dtype=np.float32)
        remote_sum = np.zeros(MAX_NODES, dtype=np.float32)
        local_topk = np.zeros(MAX_NODES, dtype=np.float32)
        remote_topk = np.zeros(MAX_NODES, dtype=np.float32)
        num_domains = max(1, len(self.cpu_domain_to_node))
        for nid in range(self.n_nodes):
            pages = self._node_pages(nid)
            if len(pages) == 0:
                continue
            lv = np.zeros(len(pages), dtype=np.float32)
            rv = np.zeros(len(pages), dtype=np.float32)
            nd = int(self.cpu_domain[nid])
            for cpu_idx in range(self.pattern.num_cpus):
                vals = self.ewma[cpu_idx, pages]
                cd = cpu_idx % num_domains
                if cd == nd and nd != -1:
                    lv += vals
                else:
                    rv += vals
            k = min(self.cfg.topk, len(pages))
            local_sum[nid], remote_sum[nid] = float(lv.sum()), float(rv.sum())
            if k > 0:
                local_topk[nid] = float(np.sort(lv)[-k:].sum())
                remote_topk[nid] = float(np.sort(rv)[-k:].sum())
        return local_sum, remote_sum, local_topk, remote_topk

    def get_obs(self):
        wl = self._waterlevel()
        ls, rs, lt, rt = self._node_hotness()
        feats = np.zeros((MAX_NODES, NODE_FEATURE_DIM), dtype=np.float32)
        max_cap = max(1.0, float(np.max(self.capacity[:self.n_nodes])) if self.n_nodes else 1.0)
        for nid in range(self.n_nodes):
            cap = max(1.0, float(self.capacity[nid]))
            used = float(wl[nid])
            free = max(0.0, cap - used)
            feats[nid] = np.asarray([
                used / cap,
                free / cap,
                ls[nid], rs[nid], lt[nid], rt[nid],
                float(self.node_timer[nid]) / 4.0,
                float(self.tier_rank[nid]) / 2.0,
                self.has_cpu[nid],
                1.0 - self.has_cpu[nid],
                float(self.capacity[nid]) / max_cap,
                self.node_mask[nid],
            ], dtype=np.float32)
        return {
            "node_feats": feats,
            "slit": self.slit.astype(np.float32) / 50.0,
            "upi": self.upi.astype(np.float32),
            "node_mask": self.node_mask.astype(np.float32),
        }

    def _crosses_upi(self, src: int, dst: int) -> bool:
        return bool(self.upi[src, dst] > 0.5)

    def _duration(self, src: int, dst: int) -> int:
        return int(self.slit[src, dst] // 20)

    def _candidate_score_page(self, page: int, dst: int) -> float:
        src = int(self.loc[page])
        score = 0.0
        for cpu_idx in range(self.pattern.num_cpus):
            cpu_node = self._cpu_to_domain_node(cpu_idx)
            h = float(self.ewma[cpu_idx, page])
            score += h * (float(self.slit[cpu_node, src]) - float(self.slit[cpu_node, dst]))
        return float(score)

    def _best_page(self, src: int, dst: int) -> Tuple[int, float]:
        pages = self._node_pages(src)
        if len(pages) == 0:
            return -1, -np.inf
        best_p, best_s = -1, -np.inf
        for p in pages:
            s = self._candidate_score_page(int(p), dst)
            if s > best_s:
                best_p, best_s = int(p), float(s)
        return best_p, best_s

    def action_mask(self):
        mask = np.zeros(MAX_ACTIONS, dtype=np.bool_)
        mask[IDLE_ACTION] = True
        wl = self._waterlevel()
        for src in range(self.n_nodes):
            for dst in range(self.n_nodes):
                if src == dst:
                    continue
                a = self.pair_to_action(src, dst)
                if wl[src] <= 0:
                    continue
                if wl[dst] >= self.capacity[dst]:
                    continue
                if self.node_timer[src] > 0 or self.node_timer[dst] > 0:
                    continue
                if self.cfg.enable_upi_timer and self._crosses_upi(src, dst) and self.upi_timer > 0:
                    continue
                p, s = self._best_page(src, dst)
                if p < 0 or s < self.cfg.min_benefit:
                    continue
                mask[a] = True
        return mask

    def relation_features_all_actions(self):
        rel = np.zeros((MAX_ACTIONS, REL_FEATURE_DIM), dtype=np.float32)
        obs = self.get_obs()
        nf = obs["node_feats"]
        rel[IDLE_ACTION, 9] = 1.0
        for a in range(1, MAX_ACTIONS):
            pair = self.action_to_pair(a)
            if pair is None:
                continue
            src, dst = pair
            if src >= self.n_nodes or dst >= self.n_nodes:
                continue
            _, gain = self._best_page(src, dst)
            rel[a] = np.asarray([
                self.slit[src, dst] / 50.0,
                (self.tier_rank[dst] - self.tier_rank[src]) / 2.0,
                1.0 if self.cpu_domain[src] == self.cpu_domain[dst] and self.cpu_domain[src] != -1 else 0.0,
                1.0 if self._crosses_upi(src, dst) else 0.0,
                nf[dst, 1] - nf[src, 0],
                np.clip(gain / 10.0, -5.0, 5.0) if np.isfinite(gain) else 0.0,
                nf[src, 0], nf[dst, 1], nf[src, 6], nf[dst, 6],
            ], dtype=np.float32)
        return rel

    def _access_latency(self):
        total = 0.0
        for cpu_idx, page in enumerate(self.pattern.current_accesses()):
            if 0 <= page < self.num_pages:
                cpu_node = self._cpu_to_domain_node(cpu_idx)
                total += float(self.slit[cpu_node, self.loc[page]])
        return total

    def _record_move(self, page: int, src: int, dst: int):
        for ps, pp, psrc, pdst in self.recent_moves:
            if pp == page and psrc == dst and pdst == src and self.step_id - ps <= self.cfg.pingpong_window:
                self.pingpong_count += 1
                break
        self.recent_moves.append((self.step_id, page, src, dst))

    def _apply_timer(self, src: int, dst: int):
        d = self._duration(src, dst)
        if d <= 0:
            return
        v = d + 1
        self.node_timer[src] = max(self.node_timer[src], v)
        self.node_timer[dst] = max(self.node_timer[dst], v)
        if self._crosses_upi(src, dst):
            self.upi_timer = max(self.upi_timer, v)

    def _decrement_timers(self):
        self.node_timer = np.maximum(0, self.node_timer - 1)
        self.upi_timer = max(0, self.upi_timer - 1)

    def step(self, action: int):
        mask = self.action_mask()
        self.valid_action_sum += int(mask.sum())
        self.masked_action_sum += int(len(mask) - mask.sum())
        if np.any(self.node_timer[:self.n_nodes] > 0):
            self.resource_busy_steps += 1
        if self.upi_timer > 0:
            self.upi_busy_steps += 1
        latency = self._access_latency()
        reward = -latency / self.cfg.latency_norm
        if action == IDLE_ACTION:
            self.idle_count += 1
        elif action < 0 or action >= MAX_ACTIONS or not mask[action]:
            self.invalid_count += 1
            self.idle_count += 1
        else:
            src, dst = self.action_to_pair(action)  # type: ignore
            page, _ = self._best_page(src, dst)
            if page < 0:
                self.invalid_count += 1
                self.idle_count += 1
            else:
                self.loc[page] = dst
                self._record_move(page, src, dst)
                self.migration_count += 1
                self._apply_timer(src, dst)
        self._decrement_timers()
        self.ewma = self.pattern.update_hotness()
        self.step_id += 1
        self.total_latency += latency
        self.total_reward += reward
        return self.get_obs(), float(reward), self.step_id >= self.cfg.episode_len, {}

    def metrics(self):
        steps = max(1, self.step_id)
        mig = max(1, self.migration_count)
        return {
            "avg_latency": float(self.total_latency / steps),
            "total_latency": float(self.total_latency),
            "total_reward": float(self.total_reward),
            "migration_count": float(self.migration_count),
            "idle_ratio": float(self.idle_count / steps),
            "invalid_count": float(self.invalid_count),
            "pingpong_count": float(self.pingpong_count),
            "pingpong_per_migration": float(self.pingpong_count / mig),
            "resource_busy_ratio": float(self.resource_busy_steps / steps),
            "upi_busy_ratio": float(self.upi_busy_steps / steps),
            "avg_valid_actions": float(self.valid_action_sum / steps),
            "avg_masked_actions": float(self.masked_action_sum / steps),
        }


class AttentionPairPolicy(nn.Module):
    def __init__(self, hidden_dim=96, attn_dim=64):
        super().__init__()
        self.hidden_dim = hidden_dim
        self.attn_dim = attn_dim
        self.node_encoder = nn.Sequential(nn.Linear(NODE_FEATURE_DIM, hidden_dim), nn.ReLU(), nn.Linear(hidden_dim, hidden_dim), nn.ReLU())
        self.key = nn.Linear(hidden_dim + 7, attn_dim)
        self.value = nn.Linear(hidden_dim + 7, attn_dim)
        self.query = nn.Linear(2 * hidden_dim + REL_FEATURE_DIM, attn_dim)
        self.pair_scorer = nn.Sequential(nn.Linear(2 * hidden_dim + REL_FEATURE_DIM + attn_dim, hidden_dim), nn.ReLU(), nn.Linear(hidden_dim, hidden_dim // 2), nn.ReLU(), nn.Linear(hidden_dim // 2, 1))
        self.idle_scorer = nn.Sequential(nn.Linear(hidden_dim + attn_dim, hidden_dim), nn.ReLU(), nn.Linear(hidden_dim, 1))
        self.value_net = nn.Sequential(nn.Linear(hidden_dim + attn_dim, hidden_dim), nn.ReLU(), nn.Linear(hidden_dim, 1))

    def forward(self, obs: Dict[str, torch.Tensor], rel: torch.Tensor, action_mask: torch.Tensor):
        nf, slit, upi, nm = obs["node_feats"], obs["slit"], obs["upi"], obs["node_mask"]
        B = nf.shape[0]
        device = nf.device
        h = self.node_encoder(nf)
        nm1 = nm.unsqueeze(-1)
        denom = torch.clamp(nm1.sum(dim=1), min=1.0)
        pooled_h = (h * nm1).sum(dim=1) / denom
        zero_rel = torch.zeros(B, MAX_NODES, 7, device=device)
        gv = self.value(torch.cat([h, zero_rel], dim=-1))
        global_attn = (gv * nm1).sum(dim=1) / denom
        logits = torch.full((B, MAX_ACTIONS), -1e9, device=device)
        logits[:, IDLE_ACTION] = self.idle_scorer(torch.cat([pooled_h, global_attn], dim=-1)).squeeze(-1)
        for a in range(1, MAX_ACTIONS):
            pair = AttentionNumaEnv.action_to_pair(a)
            if pair is None:
                continue
            src, dst = pair
            src_h, dst_h, rel_a = h[:, src, :], h[:, dst, :], rel[:, a, :]
            ctx_raw = torch.stack([slit[:, src, :], slit[:, dst, :], slit[:, :, src], slit[:, :, dst], upi[:, src, :], upi[:, dst, :], nm], dim=-1)
            kv = torch.cat([h, ctx_raw], dim=-1)
            keys, vals = self.key(kv), self.value(kv)
            q = self.query(torch.cat([src_h, dst_h, rel_a], dim=-1)).unsqueeze(1)
            alog = (q * keys).sum(dim=-1) / math.sqrt(self.attn_dim)
            alog = alog.masked_fill(nm <= 0.5, -1e9)
            attn = torch.softmax(alog, dim=-1).unsqueeze(-1)
            ctx = (attn * vals).sum(dim=1)
            logits[:, a] = self.pair_scorer(torch.cat([src_h, dst_h, rel_a, ctx], dim=-1)).squeeze(-1)
        logits = logits.masked_fill(~action_mask.bool(), -1e9)
        value = self.value_net(torch.cat([pooled_h, global_attn], dim=-1)).squeeze(-1)
        return logits, value


def obs_to_torch(obs, device):
    return {k: torch.as_tensor(v, dtype=torch.float32, device=device).unsqueeze(0) for k, v in obs.items()}


def batch_obs(obs_list, device):
    return {k: torch.as_tensor(np.stack([o[k] for o in obs_list]), dtype=torch.float32, device=device) for k in obs_list[0]}


@dataclass
class Transition:
    obs: Dict[str, np.ndarray]
    rel: np.ndarray
    mask: np.ndarray
    action: int
    logprob: float
    reward: float
    done: bool
    value: float


class PPOTrainer:
    def __init__(self, env, model, device, lr=3e-4, gamma=0.995, gae_lambda=0.95, clip=0.2, ent=0.001, vf=0.5, n_steps=1024, batch_size=256, epochs=4):
        self.env, self.model, self.device = env, model, device
        self.opt = torch.optim.Adam(model.parameters(), lr=lr)
        self.gamma, self.gae_lambda, self.clip, self.ent, self.vf = gamma, gae_lambda, clip, ent, vf
        self.n_steps, self.batch_size, self.epochs = n_steps, batch_size, epochs

    @torch.no_grad()
    def act(self, obs, rel, mask, deterministic=False):
        logits, val = self.model(obs_to_torch(obs, self.device), torch.as_tensor(rel, dtype=torch.float32, device=self.device).unsqueeze(0), torch.as_tensor(mask, dtype=torch.bool, device=self.device).unsqueeze(0))
        dist = torch.distributions.Categorical(logits=logits)
        if deterministic:
            a = int(torch.argmax(logits, dim=-1).item())
        else:
            a = int(dist.sample().item())
        lp = float(dist.log_prob(torch.as_tensor([a], device=self.device)).item())
        return a, lp, float(val.item())

    def rollout(self, obs):
        buf = []
        for _ in range(self.n_steps):
            rel, mask = self.env.relation_features_all_actions(), self.env.action_mask()
            a, lp, v = self.act(obs, rel, mask)
            nobs, rew, done, _ = self.env.step(a)
            buf.append(Transition(obs, rel, mask, a, lp, rew, done, v))
            obs = self.env.reset() if done else nobs
        return buf, obs

    @torch.no_grad()
    def value(self, obs):
        rel, mask = self.env.relation_features_all_actions(), self.env.action_mask()
        _, val = self.model(obs_to_torch(obs, self.device), torch.as_tensor(rel, dtype=torch.float32, device=self.device).unsqueeze(0), torch.as_tensor(mask, dtype=torch.bool, device=self.device).unsqueeze(0))
        return float(val.item())

    def gae(self, buf, last_v):
        r = np.asarray([t.reward for t in buf], dtype=np.float32)
        d = np.asarray([t.done for t in buf], dtype=np.float32)
        v = np.asarray([t.value for t in buf] + [last_v], dtype=np.float32)
        adv = np.zeros_like(r)
        last = 0.0
        for t in reversed(range(len(buf))):
            delta = r[t] + self.gamma * v[t + 1] * (1 - d[t]) - v[t]
            last = delta + self.gamma * self.gae_lambda * (1 - d[t]) * last
            adv[t] = last
        ret = adv + v[:-1]
        adv = (adv - adv.mean()) / (adv.std() + 1e-8)
        return adv.astype(np.float32), ret.astype(np.float32)

    def update(self, buf, adv, ret):
        n = len(buf)
        idxs = np.arange(n)
        actions = torch.as_tensor([t.action for t in buf], dtype=torch.long, device=self.device)
        oldlp = torch.as_tensor([t.logprob for t in buf], dtype=torch.float32, device=self.device)
        advt = torch.as_tensor(adv, dtype=torch.float32, device=self.device)
        rett = torch.as_tensor(ret, dtype=torch.float32, device=self.device)
        logs = []
        for _ in range(self.epochs):
            np.random.shuffle(idxs)
            for st in range(0, n, self.batch_size):
                mb = idxs[st:st + self.batch_size]
                logits, val = self.model(batch_obs([buf[i].obs for i in mb], self.device), torch.as_tensor(np.stack([buf[i].rel for i in mb]), dtype=torch.float32, device=self.device), torch.as_tensor(np.stack([buf[i].mask for i in mb]), dtype=torch.bool, device=self.device))
                dist = torch.distributions.Categorical(logits=logits)
                nlp = dist.log_prob(actions[mb])
                ratio = torch.exp(nlp - oldlp[mb])
                pg = torch.max(-advt[mb] * ratio, -advt[mb] * torch.clamp(ratio, 1 - self.clip, 1 + self.clip)).mean()
                vf_loss = F.mse_loss(val, rett[mb])
                ent = dist.entropy().mean()
                loss = pg + self.vf * vf_loss - self.ent * ent
                self.opt.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(self.model.parameters(), 0.5)
                self.opt.step()
                logs.append((float(loss.item()), float(ent.item()), float(vf_loss.item())))
        arr = np.asarray(logs, dtype=np.float32)
        return {"loss": float(arr[:, 0].mean()), "entropy": float(arr[:, 1].mean()), "vf_loss": float(arr[:, 2].mean())}

    def train(self, total_timesteps, log_interval=10):
        obs = self.env.reset()
        steps = 0
        it = 0
        while steps < total_timesteps:
            buf, obs = self.rollout(obs)
            adv, ret = self.gae(buf, self.value(obs))
            stats = self.update(buf, adv, ret)
            steps += len(buf)
            it += 1
            if it % log_interval == 0 or steps >= total_timesteps:
                m = self.env.metrics()
                print(f"[iter {it:04d}] steps={steps:,} loss={stats['loss']:.4f} ent={stats['entropy']:.4f} vf={stats['vf_loss']:.4f} lat={m['avg_latency']:.4f} mig={m['migration_count']:.0f} pp={m['pingpong_per_migration']:.4f} upi={m['upi_busy_ratio']:.4f}", flush=True)


def eval_no(env, ptn, topo, seed):
    obs = env.reset(seed=seed, pattern=ptn, topology=topo)
    done = False
    while not done:
        obs, _, done, _ = env.step(IDLE_ACTION)
    return env.metrics()


def eval_greedy(env, ptn, topo, seed):
    obs = env.reset(seed=seed, pattern=ptn, topology=topo)
    done = False
    while not done:
        mask = env.action_mask()
        best_a, best_s = IDLE_ACTION, 0.0
        for a in np.where(mask)[0]:
            if a == IDLE_ACTION:
                continue
            src, dst = env.action_to_pair(int(a))
            _, s = env._best_page(src, dst)
            if s > best_s:
                best_a, best_s = int(a), float(s)
        obs, _, done, _ = env.step(best_a)
    return env.metrics()


def eval_linux(env, ptn, topo, seed, hot_th=0.005, cold_th=0.005, high_wm=0.95):
    obs = env.reset(seed=seed, pattern=ptn, topology=topo)
    domain_to_dram = {}
    for nid in range(env.n_nodes):
        if topo.node_types[nid] == "DRAM" and env.cpu_domain[nid] != -1:
            domain_to_dram[int(env.cpu_domain[nid])] = nid
    done = False
    while not done:
        mask = env.action_mask()
        chosen = IDLE_ACTION
        best = 0.0
        for src in range(env.n_nodes):
            if env.tier_rank[src] <= 0:
                continue
            pages = env._node_pages(src)
            for cpu_idx in range(ptn.num_cpus):
                dom = cpu_idx % max(1, len(env.cpu_domain_to_node))
                if dom not in domain_to_dram:
                    continue
                dst = domain_to_dram[dom]
                if src == dst:
                    continue
                a = env.pair_to_action(src, dst)
                if not mask[a]:
                    continue
                for p in pages:
                    h = float(env.ewma[cpu_idx, p])
                    if h >= hot_th:
                        s = env._candidate_score_page(int(p), dst)
                        if s > best:
                            best, chosen = s, a
        if chosen == IDLE_ACTION:
            wl = env._waterlevel()
            pri_best = -1e9
            for src in range(env.n_nodes):
                ur = wl[src] / max(1.0, float(env.capacity[src]))
                if ur < high_wm:
                    continue
                for dst in range(env.n_nodes):
                    if src == dst or env.tier_rank[dst] <= env.tier_rank[src]:
                        continue
                    a = env.pair_to_action(src, dst)
                    if not mask[a]:
                        continue
                    p, _ = env._best_page(src, dst)
                    if p < 0:
                        continue
                    hot = float(np.sum(env.ewma[:, p]))
                    if hot > cold_th and ur < 0.98:
                        continue
                    pri = ur - hot + 0.05 * (env.tier_rank[dst] - env.tier_rank[src])
                    if pri > pri_best:
                        pri_best, chosen = pri, a
        obs, _, done, _ = env.step(chosen)
    return env.metrics()


@torch.no_grad()
def eval_mdp(env, model, device, ptn, topo, seed):
    obs = env.reset(seed=seed, pattern=ptn, topology=topo)
    done = False
    while not done:
        rel, mask = env.relation_features_all_actions(), env.action_mask()
        logits, _ = model(obs_to_torch(obs, device), torch.as_tensor(rel, dtype=torch.float32, device=device).unsqueeze(0), torch.as_tensor(mask, dtype=torch.bool, device=device).unsqueeze(0))
        a = int(torch.argmax(logits, dim=-1).item())
        obs, _, done, _ = env.step(a)
    return env.metrics()


def mean_metrics(xs):
    return {k: float(np.mean([float(x.get(k, 0.0)) for x in xs])) for k in xs[0].keys()} if xs else {}


def imp(ref, val):
    return 0.0 if ref == 0 else 100.0 * (ref - val) / ref


def parser():
    p = argparse.ArgumentParser()
    p.add_argument("--trace-dir", default="trace")
    p.add_argument("--benchmarks", nargs="+", default=["bc", "bfs", "cc", "cc_sv", "pr", "pr_spmv", "sssp", "tc"])
    p.add_argument("--graph-scale", type=int, default=10)
    p.add_argument("--core-counts", nargs="+", type=int, default=[1, 2, 3])
    p.add_argument("--base-capacity", type=int, default=120)
    p.add_argument("--episode-len", type=int, default=1024)
    p.add_argument("--timesteps", type=int, default=2_000_000)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--alpha", type=float, default=0.2)
    p.add_argument("--topk", type=int, default=5)
    p.add_argument("--latency-norm", type=float, default=40.0)
    p.add_argument("--slit-jitter", type=int, default=2)
    p.add_argument("--learning-rate", type=float, default=3e-4)
    p.add_argument("--gamma", type=float, default=0.995)
    p.add_argument("--gae-lambda", type=float, default=0.95)
    p.add_argument("--clip-range", type=float, default=0.2)
    p.add_argument("--ent-coef", type=float, default=0.001)
    p.add_argument("--vf-coef", type=float, default=0.5)
    p.add_argument("--n-steps", type=int, default=1024)
    p.add_argument("--batch-size", type=int, default=256)
    p.add_argument("--n-epochs", type=int, default=4)
    p.add_argument("--hidden-dim", type=int, default=96)
    p.add_argument("--attn-dim", type=int, default=64)
    p.add_argument("--device", default="auto")
    p.add_argument("--model-out", default="experiments/attention_numa_mdp/model.pt")
    p.add_argument("--eval-json", default="experiments/attention_numa_mdp/eval.json")
    return p


def main():
    args = parser().parse_args()
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    device = torch.device("cuda" if args.device == "auto" and torch.cuda.is_available() else ("cpu" if args.device == "auto" else args.device))
    patterns = load_patterns(args.trace_dir, args.benchmarks, args.graph_scale, args.core_counts, args.alpha, allow_missing=True)
    topologies = build_topologies()
    cfg = EnvConfig(patterns, topologies, args.base_capacity, args.episode_len, args.seed, args.topk, args.latency_norm, slit_jitter=args.slit_jitter)
    env = AttentionNumaEnv(cfg)
    model = AttentionPairPolicy(args.hidden_dim, args.attn_dim).to(device)
    print("=" * 80)
    print("Attention NUMA MDP PPO")
    print(f"device={device} patterns={len(patterns)} topologies={len(topologies)} max_actions={MAX_ACTIONS}")
    for ptn in patterns:
        print(f"  pattern {ptn.name:14s} cpus={ptn.num_cpus} len={ptn.seq_len} pages={ptn.num_pages}")
    for topo in topologies:
        print(f"  topology {topo.name:38s} nodes={len(topo.node_types)} cpu_nodes={topo.cpu_nodes}")
    print("=" * 80)
    trainer = PPOTrainer(env, model, device, lr=args.learning_rate, gamma=args.gamma, gae_lambda=args.gae_lambda, clip=args.clip_range, ent=args.ent_coef, vf=args.vf_coef, n_steps=args.n_steps, batch_size=args.batch_size, epochs=args.n_epochs)
    trainer.train(args.timesteps)
    out_model = Path(args.model_out)
    out_model.parent.mkdir(parents=True, exist_ok=True)
    torch.save({"model_state_dict": model.state_dict(), "args": vars(args), "max_nodes": MAX_NODES, "max_actions": MAX_ACTIONS, "topologies": [asdict(t) for t in topologies]}, out_model)
    print(f"Saved model to {out_model}")
    eval_env = AttentionNumaEnv(cfg)
    per_case, all_no, all_g, all_l, all_m = {}, [], [], [], []
    for ptn in patterns:
        for topo in topologies:
            key = f"{ptn.name}__{topo.name}"
            no = eval_no(eval_env, ptn, topo, args.seed)
            gr = eval_greedy(eval_env, ptn, topo, args.seed)
            lx = eval_linux(eval_env, ptn, topo, args.seed)
            md = eval_mdp(eval_env, model, device, ptn, topo, args.seed)
            per_case[key] = {"pattern": ptn.metadata(), "topology": asdict(topo), "no_migration": no, "greedy": gr, "linux_heuristic": lx, "mdp": md, "improvement": {"mdp_vs_no_migration": imp(no["avg_latency"], md["avg_latency"]), "mdp_vs_greedy": imp(gr["avg_latency"], md["avg_latency"]), "mdp_vs_linux": imp(lx["avg_latency"], md["avg_latency"])}}
            all_no.append(no); all_g.append(gr); all_l.append(lx); all_m.append(md)
            print(f"[eval] {key} mdp={md['avg_latency']:.4f} greedy={gr['avg_latency']:.4f} linux={lx['avg_latency']:.4f} vs_greedy={imp(gr['avg_latency'], md['avg_latency']):.2f}% vs_linux={imp(lx['avg_latency'], md['avg_latency']):.2f}%")
    mno, mg, ml, mm = mean_metrics(all_no), mean_metrics(all_g), mean_metrics(all_l), mean_metrics(all_m)
    result = {"experiment": {**vars(args), "max_nodes": MAX_NODES, "max_actions": MAX_ACTIONS, "action_space": "IDLE + all src->dst pairs over MAX_NODES; invalid actions masked", "reward": "-total_access_latency / latency_norm"}, "aggregate": {"no_migration": mno, "greedy": mg, "linux_heuristic": ml, "mdp": mm, "improvement": {"mdp_vs_no_migration": imp(mno["avg_latency"], mm["avg_latency"]), "mdp_vs_greedy": imp(mg["avg_latency"], mm["avg_latency"]), "mdp_vs_linux": imp(ml["avg_latency"], mm["avg_latency"])}}, "per_case": per_case}
    out_json = Path(args.eval_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result, indent=2))
    print(f"Wrote eval JSON to {out_json}")
    print("\n[Aggregate]")
    print(f"  MDP avg latency      : {mm['avg_latency']:.6f}")
    print(f"  Greedy avg latency   : {mg['avg_latency']:.6f}")
    print(f"  Linux avg latency    : {ml['avg_latency']:.6f}")
    print(f"  No migration latency : {mno['avg_latency']:.6f}")
    print(f"  MDP vs greedy        : {result['aggregate']['improvement']['mdp_vs_greedy']:.2f}%")
    print(f"  MDP vs Linux         : {result['aggregate']['improvement']['mdp_vs_linux']:.2f}%")
    print(f"  MDP pingpong/mig     : {mm['pingpong_per_migration']:.6f}")
    print(f"  MDP UPI busy         : {mm['upi_busy_ratio']:.6f}")


if __name__ == "__main__":
    main()
