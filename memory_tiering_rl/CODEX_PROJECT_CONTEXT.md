# CODEX_PROJECT_CONTEXT.md

## Project Summary

Goal: train PPO for memory tiering and eventually export the inference policy to the Linux kernel.

## Current Important Scripts

- `memory_tiering_node_ppo_jam_trace_slit20.py`
- `visualize_waterlevel_html.py`

## Data Files

- `cpu0.txt` / `cpu1.txt`: large testcase
- `cpu0_ex.txt` / `cpu1_ex.txt`: small/example testcase

## Important Metrics

- `avg_latency`
- `total_reward`
- `migration_count`
- `swap_count`
- `pingpong_per_migration`
- `resource_busy_ratio`
- `upi_busy_ratio`
- `avg_valid_actions`
- `vs_no_migration`
- `vs_greedy`
