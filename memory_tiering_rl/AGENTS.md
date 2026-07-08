# AGENTS.md

## Project Rules

- This is an RL memory tiering project.
- Final action design should be node-level `src_node -> dst_node`.
- Use Maskable PPO because capacity and node/UPI availability are hard constraints.
- Migration should not receive a large direct reward penalty.
- Migration cost appears through source node, destination node, and UPI blocking.
- Blocking duration is `SLIT[src][dst] // 20`.
- `duration=0` must not block the next step.
- `duration=1` must block exactly the next step.
- Strict capacity should be the final/default model: if `dst` is full, mask the action.
- Swap/admission is only an ablation.
- After every experiment, update `results/results_index.csv`, `results/experiment_notes.md`, and `results/best_result.json`.
- Do not modify environment dynamics unless explicitly asked.

## Experiment Analysis Rules

- PPO beating no migration means the policy learned useful memory tiering.
- PPO close to greedy means the node-level formulation is working.
- PPO beating greedy means the policy learned long-term scheduling better than immediate benefit.
- High `pingpong_per_migration` means unstable migration.
- Very low `avg_valid_actions` means the action mask may be too restrictive.
- High `upi_busy_ratio` means cross-domain migration is consuming interconnect.
- If PPO is worse than greedy but pingpong is lower, note the tradeoff.
- If `avg_valid_actions` is near 1, recommend relaxing mask/min_benefit or checking capacity/timer logic.
- If `migration_count` is very high but latency does not improve, recommend checking whether migration is too cheap.
- If `idle_ratio` is too high and latency is poor, recommend checking whether capacity mask or timers block too many actions.
- After each experiment, write what improved, what got worse, likely reason, and next experiment into `results/experiment_notes.md`.
