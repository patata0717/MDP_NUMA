#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Optional, Tuple

import numpy as np
import torch
import torch.nn as nn

MAX_NODES = 9
MAX_ACTIONS = 1 + MAX_NODES * (MAX_NODES - 1)
NODE_FEATURE_DIM = 12
REL_FEATURE_DIM = 10
IDLE_ACTION = 0


class AttentionPairPolicy(nn.Module):
    def __init__(self, hidden_dim=96, attn_dim=64):
        super().__init__()
        self.hidden_dim = hidden_dim
        self.attn_dim = attn_dim
        self.node_encoder = nn.Sequential(
            nn.Linear(NODE_FEATURE_DIM, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.ReLU(),
        )
        self.key = nn.Linear(hidden_dim + 7, attn_dim)
        self.value = nn.Linear(hidden_dim + 7, attn_dim)
        self.query = nn.Linear(2 * hidden_dim + REL_FEATURE_DIM, attn_dim)
        self.pair_scorer = nn.Sequential(
            nn.Linear(2 * hidden_dim + REL_FEATURE_DIM + attn_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Linear(hidden_dim // 2, 1),
        )
        self.idle_scorer = nn.Sequential(
            nn.Linear(hidden_dim + attn_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, 1),
        )
        self.value_net = nn.Sequential(
            nn.Linear(hidden_dim + attn_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, 1),
        )

    @staticmethod
    def action_to_pair(action: int) -> Optional[Tuple[int, int]]:
        if action == IDLE_ACTION:
            return None
        idx = action - 1
        src = idx // (MAX_NODES - 1)
        dst_compact = idx % (MAX_NODES - 1)
        dst = dst_compact if dst_compact < src else dst_compact + 1
        return int(src), int(dst)

    @staticmethod
    def pair_to_action(src: int, dst: int) -> int:
        dst_compact = dst if dst < src else dst - 1
        return 1 + src * (MAX_NODES - 1) + dst_compact

    def forward(self, obs, rel, action_mask):
        node_feats = obs["node_feats"]
        slit = obs["slit"]
        upi = obs["upi"]
        node_mask = obs["node_mask"]
        B = node_feats.shape[0]
        device = node_feats.device

        h = self.node_encoder(node_feats)
        node_mask_f = node_mask.unsqueeze(-1)
        denom = torch.clamp(node_mask_f.sum(dim=1), min=1.0)
        pooled_h = (h * node_mask_f).sum(dim=1) / denom.squeeze(-1)

        zero_rel_ctx = torch.zeros(B, MAX_NODES, 7, device=device)
        kv_input_global = torch.cat([h, zero_rel_ctx], dim=-1)
        global_val = self.value(kv_input_global)
        global_attn = (global_val * node_mask_f).sum(dim=1) / denom.squeeze(-1)

        logits = torch.full((B, MAX_ACTIONS), -1e9, device=device)
        logits[:, IDLE_ACTION] = self.idle_scorer(torch.cat([pooled_h, global_attn], dim=-1)).squeeze(-1)

        for action in range(1, MAX_ACTIONS):
            pair = self.action_to_pair(action)
            src, dst = pair
            rel_ctx = torch.stack([
                slit[:, src, :],
                slit[:, dst, :],
                slit[:, :, src],
                slit[:, :, dst],
                upi[:, src, :],
                upi[:, dst, :],
                node_mask,
            ], dim=-1)

            kv_input = torch.cat([h, rel_ctx], dim=-1)
            keys = self.key(kv_input)
            values = self.value(kv_input)

            src_h = h[:, src, :]
            dst_h = h[:, dst, :]
            rel_a = rel[:, action, :]
            q = self.query(torch.cat([src_h, dst_h, rel_a], dim=-1)).unsqueeze(1)
            attn_logits = (q * keys).sum(dim=-1) / math.sqrt(self.attn_dim)
            attn_logits = attn_logits.masked_fill(node_mask <= 0.5, -1e9)
            attn = torch.softmax(attn_logits, dim=-1).unsqueeze(-1)
            ctx = (attn * values).sum(dim=1)

            pair_input = torch.cat([src_h, dst_h, rel_a, ctx], dim=-1)
            logits[:, action] = self.pair_scorer(pair_input).squeeze(-1)

        logits = logits.masked_fill(~action_mask.bool(), -1e9)
        value = self.value_net(torch.cat([pooled_h, global_attn], dim=-1)).squeeze(-1)
        return logits, value


def read_last_sample(path: Path):
    lines = [line for line in path.read_text().splitlines() if line.strip()]
    return json.loads(lines[-1])


def infer_tier_rank(nid: int, has_cpu: bool) -> int:
    if has_cpu:
        return 0
    return 1 if nid == 2 else 2


def build_obs_from_sample(sample):
    nodes = sample["nodes"][:MAX_NODES]
    n = len(nodes)

    node_feats = np.zeros((MAX_NODES, NODE_FEATURE_DIM), dtype=np.float32)
    slit = np.zeros((MAX_NODES, MAX_NODES), dtype=np.float32)
    upi = np.zeros((MAX_NODES, MAX_NODES), dtype=np.float32)
    node_mask = np.zeros(MAX_NODES, dtype=np.float32)

    for i, nid in enumerate(nodes):
        row = sample["distance"].get(str(nid), [])
        for j in range(min(n, len(row))):
            slit[i, j] = float(row[j]) / 50.0

    cpu_domain = []
    for i, nid in enumerate(nodes):
        info = sample["node_info"][str(nid)]
        has_cpu = bool(info.get("cpulist", ""))
        cpu_domain.append(i if has_cpu else -1)

    for i in range(n):
        for j in range(n):
            if i == j:
                upi[i, j] = 0.0
            else:
                upi[i, j] = 1.0 if (cpu_domain[i] != cpu_domain[j] or cpu_domain[i] == -1 or cpu_domain[j] == -1) else 0.0

    # Approximation only: vanilla Linux does not expose per-page scan_to_fault_time.
    numa_hint_delta = float(sample.get("vmstat_delta", {}).get("numa_hint_faults", 0))
    hotness_global = min(1.0, numa_hint_delta / 1000.0)

    capacities = []
    frees = []
    for i, nid in enumerate(nodes):
        mem = sample["node_info"][str(nid)].get("meminfo_kb", {})
        total = float(mem.get("MemTotal", 1))
        free = float(mem.get("MemFree", 0)) + float(mem.get("FilePages", 0))
        capacities.append(total)
        frees.append(free)

    max_cap = max(capacities) if capacities else 1.0

    for i, nid in enumerate(nodes):
        info = sample["node_info"][str(nid)]
        has_cpu = bool(info.get("cpulist", ""))
        total = max(1.0, capacities[i])
        free = max(0.0, frees[i])
        used = max(0.0, total - free)
        tier = infer_tier_rank(nid, has_cpu)

        node_mask[i] = 1.0
        node_feats[i, 0] = used / total
        node_feats[i, 1] = free / total
        node_feats[i, 2] = hotness_global if has_cpu else 0.0
        node_feats[i, 3] = hotness_global if not has_cpu else 0.0
        node_feats[i, 4] = hotness_global
        node_feats[i, 5] = hotness_global
        node_feats[i, 6] = 0.0
        node_feats[i, 7] = tier / 2.0
        node_feats[i, 8] = 1.0 if has_cpu else 0.0
        node_feats[i, 9] = 0.0 if has_cpu else 1.0
        node_feats[i, 10] = total / max_cap
        node_feats[i, 11] = 1.0

    return {"node_feats": node_feats, "slit": slit, "upi": upi, "node_mask": node_mask}, nodes, cpu_domain


def build_mask_rel(obs, nodes, cpu_domain):
    n = len(nodes)
    mask = np.zeros(MAX_ACTIONS, dtype=np.bool_)
    rel = np.zeros((MAX_ACTIONS, REL_FEATURE_DIM), dtype=np.float32)
    mask[0] = True
    rel[0, 9] = 1.0

    node_feats = obs["node_feats"]
    slit = obs["slit"]
    upi = obs["upi"]

    for src in range(n):
        for dst in range(n):
            if src == dst:
                continue
            action = AttentionPairPolicy.pair_to_action(src, dst)
            mask[action] = True
            rel[action, 0] = slit[src, dst]
            rel[action, 1] = node_feats[dst, 7] - node_feats[src, 7]
            rel[action, 2] = 1.0 if cpu_domain[src] == cpu_domain[dst] and cpu_domain[src] != -1 else 0.0
            rel[action, 3] = upi[src, dst]
            rel[action, 4] = node_feats[dst, 1] - node_feats[src, 0]
            rel[action, 5] = 0.0
            rel[action, 6] = node_feats[src, 0]
            rel[action, 7] = node_feats[dst, 1]
            rel[action, 8] = node_feats[src, 6]
            rel[action, 9] = node_feats[dst, 6]
    return mask, rel


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--signal-log", required=True)
    args = ap.parse_args()

    ckpt = torch.load(args.model, map_location="cpu")
    model = AttentionPairPolicy(
        hidden_dim=int(ckpt["args"].get("hidden_dim", 96)),
        attn_dim=int(ckpt["args"].get("attn_dim", 64)),
    )
    model.load_state_dict(ckpt["model_state_dict"])
    model.eval()

    sample = read_last_sample(Path(args.signal_log))
    obs, nodes, cpu_domain = build_obs_from_sample(sample)
    mask, rel = build_mask_rel(obs, nodes, cpu_domain)

    obs_t = {k: torch.tensor(v, dtype=torch.float32).unsqueeze(0) for k, v in obs.items()}
    rel_t = torch.tensor(rel, dtype=torch.float32).unsqueeze(0)
    mask_t = torch.tensor(mask, dtype=torch.bool).unsqueeze(0)

    with torch.no_grad():
        logits, value = model(obs_t, rel_t, mask_t)
        action = int(torch.argmax(logits, dim=-1).item())

    print("[MDP inference from Linux signal log]")
    print("nodes:", nodes)
    print("valid_actions:", int(mask.sum()), "/", MAX_ACTIONS)
    print("value:", float(value.item()))

    if action == 0:
        print("chosen action: IDLE")
    else:
        src, dst = AttentionPairPolicy.action_to_pair(action)
        print(f"chosen action: action={action}, node{nodes[src]} -> node{nodes[dst]}")

    top = torch.topk(logits[0], k=min(8, int(mask.sum())))
    print("\nTop actions:")
    for score, act in zip(top.values.tolist(), top.indices.tolist()):
        if act == 0:
            name = "IDLE"
        else:
            src, dst = AttentionPairPolicy.action_to_pair(int(act))
            name = f"node{nodes[src]}->node{nodes[dst]}"
        print(f"  {act:2d} {name:14s} logit={score:.4f}")


if __name__ == "__main__":
    main()
