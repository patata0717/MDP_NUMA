#!/usr/bin/env python3
"""Run one memory-tiering PPO experiment and register its results."""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional


PROJECT_ROOT = Path(__file__).resolve().parent
TRAIN_SCRIPT = PROJECT_ROOT / "memory_tiering_node_ppo_jam_trace_slit20.py"
VIS_SCRIPT = PROJECT_ROOT / "visualize_waterlevel_html.py"
RESULTS_DIR = PROJECT_ROOT / "results"
RESULTS_INDEX = RESULTS_DIR / "results_index.csv"
EXPERIMENT_NOTES = RESULTS_DIR / "experiment_notes.md"
BEST_RESULT = RESULTS_DIR / "best_result.json"

RESULTS_FIELDS = [
    "experiment_id",
    "date",
    "script",
    "dataset",
    "testcase",
    "feature_set",
    "seed",
    "avg_latency",
    "total_reward",
    "migration_count",
    "swap_count",
    "pingpong_per_migration",
    "resource_busy_ratio",
    "upi_busy_ratio",
    "avg_valid_actions",
    "vs_no_migration",
    "vs_greedy",
    "notes",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run training, trace visualization, and result bookkeeping for one experiment."
    )
    parser.add_argument("--name", required=True, help="Experiment name, used as experiments/<name>/")
    parser.add_argument("--preset", choices=["large", "small", "custom"], default="custom")
    parser.add_argument("--cpu0", default="cpu0.txt")
    parser.add_argument("--cpu1", default="cpu1.txt")
    parser.add_argument("--timesteps", type=int, default=2_000_000)
    parser.add_argument("--episode-len", type=int, default=None)
    parser.add_argument("--capacity-per-node", type=int, default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--feature-set", default="full",
                        choices=[
                            "full",
                            "no_capacity",
                            "no_hotness_sum",
                            "no_topk",
                            "no_hotcold_count",
                            "no_node_timer",
                            "no_domain",
                            "no_tier",
                            "minimal_a",
                            "minimal_b",
                            "minimal_c",
                        ])
    parser.add_argument(
        "--only-migrations-vis",
        action="store_true",
        help="Render only MOVE/SWAP frames in the waterlevel visualization.",
    )
    parser.add_argument(
        "--skip-vis",
        action="store_true",
        help="Skip waterlevel HTML rendering; useful for ablation batches.",
    )
    return parser.parse_args()


def infer_capacity_per_node(args: argparse.Namespace) -> int:
    if args.capacity_per_node is not None:
        return int(args.capacity_per_node)
    if args.preset == "small":
        return 5
    return 120


def run_command(command: list[str], log_path: Path, append: bool = False) -> None:
    mode = "a" if append else "w"
    with log_path.open(mode, encoding="utf-8") as log_f:
        log_f.write(f"$ {' '.join(command)}\n\n")
        log_f.flush()
        subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            stdout=log_f,
            stderr=subprocess.STDOUT,
            check=True,
        )


def parse_metrics_log(log_path: Path) -> Dict[str, Any]:
    sections: Dict[str, Dict[str, float]] = {}
    improvements: Dict[str, float] = {}
    current_section: Optional[str] = None

    section_re = re.compile(r"^\[(.+)\]\s*$")
    metric_re = re.compile(r"^\s*([A-Za-z0-9_]+)\s*:\s*(-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*$")
    improvement_re = re.compile(r"^\s*vs (no migration|greedy) avg latency:\s*(-?(?:\d+(?:\.\d*)?|\.\d+))%\s*$")

    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        section_match = section_re.match(line)
        if section_match:
            current_section = section_match.group(1)
            sections.setdefault(current_section, {})
            continue

        if current_section is not None:
            metric_match = metric_re.match(line)
            if metric_match:
                sections[current_section][metric_match.group(1)] = float(metric_match.group(2))
                continue

        improvement_match = improvement_re.match(line)
        if improvement_match:
            key = "vs_no_migration" if improvement_match.group(1) == "no migration" else "vs_greedy"
            improvements[key] = float(improvement_match.group(2))

    ppo = sections.get("PPO deterministic evaluation", {})
    if not ppo:
        raise ValueError(f"Could not find final PPO deterministic evaluation metrics in {log_path}")

    return {
        "ppo_deterministic_evaluation": ppo,
        "no_migration_baseline": sections.get("No migration baseline", {}),
        "greedy_benefit_baseline": sections.get("Greedy benefit baseline", {}),
        "improvement_summary": improvements,
    }


def write_json(path: Path, data: Dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def ensure_results_files() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    if not RESULTS_INDEX.exists():
        with RESULTS_INDEX.open("w", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=RESULTS_FIELDS).writeheader()
    else:
        with RESULTS_INDEX.open("r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            old_fields = reader.fieldnames or []
        if old_fields != RESULTS_FIELDS:
            with RESULTS_INDEX.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=RESULTS_FIELDS)
                writer.writeheader()
                for row in rows:
                    writer.writerow({field: row.get(field, "") for field in RESULTS_FIELDS})
    if not EXPERIMENT_NOTES.exists():
        EXPERIMENT_NOTES.write_text("# Experiment Notes\n\n", encoding="utf-8")
    if not BEST_RESULT.exists():
        write_json(
            BEST_RESULT,
            {
                "best_experiment_id": None,
                "selection_metric": "avg_latency",
                "direction": "min",
                "result": None,
                "notes": "No experiments recorded yet.",
            },
        )


def append_results_index(args: argparse.Namespace, eval_data: Dict[str, Any], exp_dir: Path) -> None:
    metrics = eval_data["ppo_deterministic_evaluation"]
    improvements = eval_data["improvement_summary"]
    row = {
        "experiment_id": args.name,
        "date": datetime.now(timezone.utc).isoformat(),
        "script": TRAIN_SCRIPT.name,
        "dataset": f"{args.cpu0},{args.cpu1}",
        "testcase": args.preset,
        "feature_set": args.feature_set,
        "seed": args.seed,
        "avg_latency": metrics.get("avg_latency", ""),
        "total_reward": metrics.get("total_reward", ""),
        "migration_count": metrics.get("migration_count", ""),
        "swap_count": metrics.get("swap_count", ""),
        "pingpong_per_migration": metrics.get("pingpong_per_migration", ""),
        "resource_busy_ratio": metrics.get("resource_busy_ratio", ""),
        "upi_busy_ratio": metrics.get("upi_busy_ratio", ""),
        "avg_valid_actions": metrics.get("avg_valid_actions", ""),
        "vs_no_migration": improvements.get("vs_no_migration", ""),
        "vs_greedy": improvements.get("vs_greedy", ""),
        "notes": f"eval={exp_dir / 'eval.json'}",
    }

    with RESULTS_INDEX.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=RESULTS_FIELDS)
        writer.writerow(row)


def load_best_result() -> Dict[str, Any]:
    try:
        return json.loads(BEST_RESULT.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {
            "best_experiment_id": None,
            "selection_metric": "avg_latency",
            "direction": "min",
            "result": None,
            "notes": "No valid best result recorded yet.",
        }


def current_best_avg_latency(best: Dict[str, Any]) -> Optional[float]:
    result = best.get("result")
    if not isinstance(result, dict):
        return None
    metrics = result.get("ppo_deterministic_evaluation")
    if not isinstance(metrics, dict):
        return None
    value = metrics.get("avg_latency")
    return float(value) if value is not None else None


def update_best_result(args: argparse.Namespace, eval_data: Dict[str, Any], exp_dir: Path) -> bool:
    best = load_best_result()
    metrics = eval_data["ppo_deterministic_evaluation"]
    candidate = metrics.get("avg_latency")
    if candidate is None:
        return False

    candidate = float(candidate)
    previous = current_best_avg_latency(best)
    is_better = previous is None or candidate < previous

    if is_better:
        write_json(
            BEST_RESULT,
            {
                "best_experiment_id": args.name,
                "selection_metric": "avg_latency",
                "direction": "min",
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "experiment_dir": str(exp_dir),
                "result": eval_data,
                "notes": "Lower avg_latency is considered better.",
            },
        )

    return is_better


def _metric(metrics: Dict[str, float], key: str) -> Optional[float]:
    value = metrics.get(key)
    return float(value) if value is not None else None


def analyze_experiment(eval_data: Dict[str, Any]) -> Dict[str, str]:
    metrics = eval_data["ppo_deterministic_evaluation"]
    no_mig = eval_data.get("no_migration_baseline", {})
    greedy = eval_data.get("greedy_benefit_baseline", {})
    improvements = eval_data.get("improvement_summary", {})

    avg_latency = _metric(metrics, "avg_latency")
    greedy_latency = _metric(greedy, "avg_latency")
    migration_count = _metric(metrics, "migration_count") or 0.0
    pingpong = _metric(metrics, "pingpong_per_migration")
    valid_actions = _metric(metrics, "avg_valid_actions")
    upi_busy = _metric(metrics, "upi_busy_ratio")
    idle_ratio = _metric(metrics, "idle_ratio")
    vs_no_mig = _metric(improvements, "vs_no_migration")
    vs_greedy = _metric(improvements, "vs_greedy")

    improved = []
    worse = []
    reasons = []
    next_steps = []

    if vs_no_mig is not None and vs_no_mig > 0:
        improved.append("PPO beats no migration, so the policy learned useful memory tiering.")
    elif vs_no_mig is not None:
        worse.append("PPO does not beat no migration, so useful tiering has not emerged yet.")

    if vs_greedy is not None and vs_greedy > 0:
        improved.append("PPO beats greedy, suggesting it learned long-term scheduling beyond immediate benefit.")
    elif vs_greedy is not None:
        if abs(vs_greedy) <= 5.0:
            improved.append("PPO is close to greedy, which supports the node-level formulation.")
        else:
            worse.append("PPO is worse than greedy on average latency.")

    if pingpong is not None and pingpong > 0.20:
        worse.append("High pingpong_per_migration indicates unstable migration.")
        reasons.append("The policy may be reacting too aggressively to short-term hotness changes.")
        next_steps.append("Try higher cooldown or a stricter min_benefit to reduce unstable back-and-forth moves.")

    if valid_actions is not None and valid_actions <= 1.5:
        worse.append("avg_valid_actions is near 1, so the action mask may be too restrictive.")
        reasons.append("Capacity, timer, or min_benefit constraints may be blocking nearly every migration option.")
        next_steps.append("Relax mask/min_benefit or check capacity/timer logic.")
    elif valid_actions is not None and valid_actions < 3.0:
        worse.append("Very low avg_valid_actions suggests limited policy choice.")
        next_steps.append("Inspect masks by state and consider relaxing min_benefit or timer constraints.")

    if upi_busy is not None and upi_busy > 0.35:
        worse.append("High upi_busy_ratio means cross-domain migration is consuming interconnect.")
        reasons.append("The policy may be overusing UPI-crossing moves for immediate latency savings.")
        next_steps.append("Try discouraging cross-domain moves indirectly through masking experiments or UPI-aware features.")

    if migration_count > 0 and avg_latency is not None and vs_no_mig is not None:
        if migration_count > 0.5 * max(1.0, _metric(metrics, "total_latency") or 1.0) and vs_no_mig <= 0:
            worse.append("Migration count is high but latency does not improve.")
            reasons.append("Migration may be too cheap relative to its benefit signal.")
            next_steps.append("Check whether migration is too cheap, while avoiding a large direct reward penalty.")

    if idle_ratio is not None and idle_ratio > 0.80 and vs_no_mig is not None and vs_no_mig <= 0:
        worse.append("Idle ratio is high while latency is poor.")
        reasons.append("Capacity masks or resource timers may be blocking too many actions.")
        next_steps.append("Check whether capacity mask or timers block too many actions.")

    if vs_greedy is not None and vs_greedy < 0 and pingpong is not None:
        greedy_pingpong = _metric(greedy, "pingpong_per_migration")
        if greedy_pingpong is not None and pingpong < greedy_pingpong:
            improved.append("PPO has lower pingpong than greedy.")
            worse.append("PPO trades lower migration instability for worse latency than greedy.")
            reasons.append("The learned policy may be more conservative than the immediate-benefit scheduler.")

    if not reasons:
        if vs_greedy is not None and vs_greedy < 0:
            reasons.append("Training may need more exploration or longer horizon tuning to match greedy latency.")
        elif vs_greedy is not None and vs_greedy > 0:
            reasons.append("The policy appears to benefit from scheduling migrations over the episode rather than taking only immediate gains.")
        else:
            reasons.append("Current metrics do not isolate a single bottleneck; compare trace behavior and masks next.")

    if not next_steps:
        if vs_greedy is not None and vs_greedy < 0:
            next_steps.append("Try increasing timesteps first, then tune ent_coef downward if the policy remains noisy.")
        elif valid_actions is not None and valid_actions < 5.0:
            next_steps.append("Inspect action masks and try a lower min_benefit if too few actions are available.")
        else:
            next_steps.append("Run a longer training seed with the same environment to test whether the result is stable.")

    return {
        "what_improved": " ".join(improved) if improved else "No clear improvement over baselines.",
        "what_got_worse": " ".join(worse) if worse else "No obvious regression from the tracked stability/resource metrics.",
        "likely_reason": " ".join(reasons),
        "next_experiment": " ".join(next_steps),
    }


def append_experiment_notes(
    args: argparse.Namespace, eval_data: Dict[str, Any], exp_dir: Path, became_best: bool
) -> None:
    metrics = eval_data["ppo_deterministic_evaluation"]
    improvements = eval_data["improvement_summary"]
    analysis = analyze_experiment(eval_data)
    lines = [
        "",
        f"## {args.name}",
        "",
        f"- Date: {datetime.now(timezone.utc).isoformat()}",
        f"- Command preset: `{args.preset}`; feature_set: `{args.feature_set}`; seed: `{args.seed}`; traces: `{args.cpu0}`, `{args.cpu1}`; timesteps: `{args.timesteps}`",
        f"- PPO avg_latency: {metrics.get('avg_latency', 'n/a')}",
        f"- total_reward: {metrics.get('total_reward', 'n/a')}",
        f"- migrations/swaps: {metrics.get('migration_count', 'n/a')} / {metrics.get('swap_count', 'n/a')}",
        f"- pingpong_per_migration: {metrics.get('pingpong_per_migration', 'n/a')}",
        f"- resource_busy_ratio / upi_busy_ratio: {metrics.get('resource_busy_ratio', 'n/a')} / {metrics.get('upi_busy_ratio', 'n/a')}",
        f"- Improvement vs no migration / greedy: {improvements.get('vs_no_migration', 'n/a')}% / {improvements.get('vs_greedy', 'n/a')}%",
        f"- Best result updated: {'yes' if became_best else 'no'}",
        f"- Artifacts: `{exp_dir}`",
        "",
        "### Analysis",
        "",
        f"1. What improved: {analysis['what_improved']}",
        f"2. What got worse: {analysis['what_got_worse']}",
        f"3. Likely reason: {analysis['likely_reason']}",
        f"4. Next experiment: {analysis['next_experiment']}",
    ]
    with EXPERIMENT_NOTES.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main() -> None:
    args = parse_args()
    ensure_results_files()

    exp_dir = PROJECT_ROOT / "experiments" / args.name
    exp_dir.mkdir(parents=True, exist_ok=True)

    train_log = exp_dir / "train_stdout.log"
    model_out = exp_dir / "model"
    trace_csv = exp_dir / "migration_trace.csv"
    trace_log = exp_dir / "migration_trace.log"
    eval_json = exp_dir / "eval.json"
    vis_dir = exp_dir / "waterlevel_player"
    capacity_per_node = infer_capacity_per_node(args)

    train_cmd = [
        sys.executable,
        str(TRAIN_SCRIPT),
        "--preset",
        args.preset,
        "--cpu0",
        args.cpu0,
        "--cpu1",
        args.cpu1,
        "--timesteps",
        str(args.timesteps),
        "--seed",
        str(args.seed),
        "--feature-set",
        args.feature_set,
        "--capacity-per-node",
        str(capacity_per_node),
        "--model-out",
        str(model_out),
        "--trace-csv",
        str(trace_csv),
        "--trace-log",
        str(trace_log),
    ]
    if args.episode_len is not None:
        train_cmd.extend(["--episode-len", str(args.episode_len)])

    run_command(train_cmd, train_log)
    eval_data = parse_metrics_log(train_log)
    eval_data["experiment"] = {
        "name": args.name,
        "preset": args.preset,
        "cpu0": args.cpu0,
        "cpu1": args.cpu1,
        "timesteps": args.timesteps,
        "episode_len": args.episode_len,
        "capacity_per_node": capacity_per_node,
        "seed": args.seed,
        "feature_set": args.feature_set,
        "experiment_dir": str(exp_dir),
        "model_zip": str(exp_dir / "model.zip"),
        "trace_csv": str(trace_csv),
        "trace_log": str(trace_log),
        "train_stdout_log": str(train_log),
        "waterlevel_player": "" if args.skip_vis else str(vis_dir / "index.html"),
    }
    write_json(eval_json, eval_data)

    if not args.skip_vis:
        vis_cmd = [
            sys.executable,
            str(VIS_SCRIPT),
            "--trace-csv",
            str(trace_csv),
            "--out-dir",
            str(vis_dir),
            "--capacity-per-node",
            str(capacity_per_node),
            "--title",
            f"Memory Tiering Waterlevel - {args.name}",
            "--clean",
        ]
        if args.only_migrations_vis:
            vis_cmd.append("--only-migrations")
        run_command(vis_cmd, train_log, append=True)

    append_results_index(args, eval_data, exp_dir)
    became_best = update_best_result(args, eval_data, exp_dir)
    append_experiment_notes(args, eval_data, exp_dir, became_best)

    print(f"Experiment complete: {exp_dir}")
    print(f"Evaluation JSON:     {eval_json}")
    if args.skip_vis:
        print("Waterlevel player:   skipped")
    else:
        print(f"Waterlevel player:   {vis_dir / 'index.html'}")
    print(f"Best result updated: {'yes' if became_best else 'no'}")


if __name__ == "__main__":
    main()
