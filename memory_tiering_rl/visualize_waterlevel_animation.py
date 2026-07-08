
import argparse
import csv
from pathlib import Path
from typing import List, Dict, Any

import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation, PillowWriter


def parse_int_list(text: str) -> List[int]:
    text = (text or "").strip()
    if not text:
        return []
    return [int(x) for x in text.split()]


def load_trace(csv_path: str) -> List[Dict[str, Any]]:
    rows = []
    with open(csv_path, "r", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append({
                "step": int(row["step"]),
                "trace_idx": int(row["trace_idx"]),
                "cpu0_access": int(row["cpu0_access"]),
                "cpu1_access": int(row["cpu1_access"]),
                "action_id": int(row["action_id"]),
                "action_type": row["action_type"],
                "src": int(row["src"]),
                "dst": int(row["dst"]),
                "page": int(row["page"]),
                "victim": int(row["victim"]),
                "is_swap": row["is_swap"] in ("True", "true", "1"),
                "score": float(row["score"]),
                "duration": int(row["duration"]),
                "crosses_upi": row["crosses_upi"] in ("True", "true", "1"),
                "valid": row["valid"] in ("True", "true", "1"),
                "access_latency": float(row["access_latency"]),
                "reward": float(row["reward"]),
                "node_timers_before": parse_int_list(row["node_timers_before"]),
                "upi_timer_before": int(row["upi_timer_before"]),
                "node_timers_after": parse_int_list(row["node_timers_after"]),
                "upi_timer_after": int(row["upi_timer_after"]),
                "waterlevels_after": parse_int_list(row["waterlevels_after"]),
                "migration_count_total": int(row["migration_count_total"]),
                "swap_count_total": int(row["swap_count_total"]),
                "pingpong_count_total": int(row["pingpong_count_total"]),
                "valid_action_count": int(row["valid_action_count"]),
            })
    return rows


def maybe_filter_rows(rows, only_migrations: bool, stride: int, max_frames: int | None):
    if only_migrations:
        rows = [r for r in rows if r["action_type"] != "IDLE"]
    if stride > 1:
        rows = rows[::stride]
    if max_frames is not None and len(rows) > max_frames:
        rows = rows[:max_frames]
    return rows


def action_text(r):
    if r["action_type"] == "IDLE":
        return "IDLE"
    if r["is_swap"]:
        return (
            f"SWAP: P{r['page']} {r['src']}→{r['dst']}  "
            f"+  P{r['victim']} {r['dst']}→{r['src']}"
        )
    return f"MOVE: P{r['page']} {r['src']}→{r['dst']}"


def render_animation(
    rows: List[Dict[str, Any]],
    output_path: str,
    capacity_per_node: int,
    fps: int = 8,
    title: str = "Memory Tiering Waterlevel Animation",
):
    if not rows:
        raise ValueError("No rows to visualize. Check the CSV path or filters.")

    n_nodes = len(rows[0]["waterlevels_after"])
    x = list(range(n_nodes))
    ylim = max(capacity_per_node, max(max(r["waterlevels_after"]) for r in rows)) + 1

    fig = plt.figure(figsize=(12, 7))
    ax_bar = fig.add_axes([0.07, 0.18, 0.86, 0.68])
    ax_info = fig.add_axes([0.07, 0.04, 0.86, 0.10])
    ax_info.axis("off")

    bars = ax_bar.bar(x, [0] * n_nodes)
    ax_bar.set_ylim(0, ylim)
    ax_bar.set_xticks(x)
    ax_bar.set_xticklabels([f"Node {i}" for i in x])
    ax_bar.set_ylabel("Waterlevel (pages)")
    ax_bar.set_title(title)

    # capacity line
    ax_bar.axhline(capacity_per_node, linestyle="--", linewidth=1.2)
    ax_bar.text(
        n_nodes - 0.1,
        capacity_per_node + 0.15,
        f"Capacity = {capacity_per_node}",
        ha="right",
        va="bottom",
        fontsize=10,
    )

    # CPU grouping hint for 6-node topology
    if n_nodes == 6:
        ax_bar.axvline(2.5, linestyle=":", linewidth=1.0)
        ax_bar.text(1.0, ylim - 0.4, "CPU0 domain", ha="center", va="top", fontsize=10)
        ax_bar.text(4.0, ylim - 0.4, "CPU1 domain", ha="center", va="top", fontsize=10)

    bar_texts = [ax_bar.text(i, 0.2, "", ha="center", va="bottom", fontsize=10) for i in x]
    timer_texts = [ax_bar.text(i, ylim - 0.6, "", ha="center", va="top", fontsize=9) for i in x]

    # arrow / message overlays
    main_text = ax_info.text(0.01, 0.72, "", fontsize=12, transform=ax_info.transAxes)
    aux_text = ax_info.text(0.01, 0.28, "", fontsize=10, transform=ax_info.transAxes)
    step_text = ax_bar.text(0.01, 0.98, "", fontsize=11, va="top", transform=ax_bar.transAxes)
    upi_text = ax_bar.text(0.99, 0.98, "", fontsize=11, va="top", ha="right", transform=ax_bar.transAxes)

    # Reusable arrow annotation
    arrow_annot = ax_bar.annotate(
        "",
        xy=(0, 0),
        xytext=(0, 0),
        arrowprops=dict(arrowstyle="->", lw=2),
        annotation_clip=False,
        visible=False,
    )

    def update(frame_idx):
        r = rows[frame_idx]
        levels = r["waterlevels_after"]
        src = r["src"]
        dst = r["dst"]

        # reset styles
        for i, b in enumerate(bars):
            b.set_height(levels[i])
            b.set_alpha(0.85)
            b.set_linewidth(1.0)
            b.set_edgecolor("black")
            bar_texts[i].set_text(f"{levels[i]}/{capacity_per_node}")
            bar_texts[i].set_y(levels[i] + 0.12)
            timer_after = r["node_timers_after"][i] if i < len(r["node_timers_after"]) else 0
            timer_texts[i].set_text(f"timer={timer_after}" if timer_after > 0 else "")

        # highlight src/dst if not idle
        if r["action_type"] != "IDLE" and 0 <= src < n_nodes and 0 <= dst < n_nodes:
            bars[src].set_linewidth(2.5)
            bars[dst].set_linewidth(2.5)
            bars[src].set_alpha(1.0)
            bars[dst].set_alpha(1.0)

            y_arrow = ylim - 1.2
            arrow_annot.set_visible(True)
            arrow_annot.xy = (dst, y_arrow)
            arrow_annot.set_position((src, y_arrow))
        else:
            arrow_annot.set_visible(False)

        step_text.set_text(f"Step {r['step']}  (trace_idx={r['trace_idx']})")
        upi_text.set_text(f"UPI timer after = {r['upi_timer_after']}")

        main_text.set_text(action_text(r))
        aux_text.set_text(
            "access=(CPU0:{}, CPU1:{})   latency={:.2f}   reward={:.4f}   "
            "valid_actions={}   migrations={}   swaps={}   pingpong={}".format(
                r["cpu0_access"],
                r["cpu1_access"],
                r["access_latency"],
                r["reward"],
                r["valid_action_count"],
                r["migration_count_total"],
                r["swap_count_total"],
                r["pingpong_count_total"],
            )
        )

        return list(bars) + bar_texts + timer_texts + [main_text, aux_text, step_text, upi_text, arrow_annot]

    ani = FuncAnimation(fig, update, frames=len(rows), interval=max(1, int(1000 / fps)), blit=False)
    output_path = str(output_path)
    if output_path.lower().endswith(".gif"):
        ani.save(output_path, writer=PillowWriter(fps=fps))
    else:
        # fallback: save GIF if user omitted suffix
        if "." not in Path(output_path).name:
            output_path = output_path + ".gif"
        ani.save(output_path, writer=PillowWriter(fps=fps))
    plt.close(fig)
    return output_path


def save_keyframes(rows: List[Dict[str, Any]], out_dir: str, capacity_per_node: int, every: int = 100):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    sampled = rows[::max(1, every)]
    if rows[-1] is not sampled[-1]:
        sampled = sampled + [rows[-1]]

    n_nodes = len(rows[0]["waterlevels_after"])
    x = list(range(n_nodes))
    ylim = max(capacity_per_node, max(max(r["waterlevels_after"]) for r in rows)) + 1

    saved_paths = []
    for idx, r in enumerate(sampled):
        fig, ax = plt.subplots(figsize=(10, 6))
        levels = r["waterlevels_after"]
        bars = ax.bar(x, levels)
        ax.set_ylim(0, ylim)
        ax.set_xticks(x)
        ax.set_xticklabels([f"Node {i}" for i in x])
        ax.set_ylabel("Waterlevel (pages)")
        ax.set_title(f"Step {r['step']} | {action_text(r)}")
        ax.axhline(capacity_per_node, linestyle="--", linewidth=1.2)

        for i, level in enumerate(levels):
            ax.text(i, level + 0.1, f"{level}/{capacity_per_node}", ha="center", va="bottom")
            timer_after = r["node_timers_after"][i] if i < len(r["node_timers_after"]) else 0
            if timer_after > 0:
                ax.text(i, ylim - 0.4, f"timer={timer_after}", ha="center", va="top", fontsize=9)

        if r["action_type"] != "IDLE" and 0 <= r["src"] < n_nodes and 0 <= r["dst"] < n_nodes:
            ax.annotate(
                "",
                xy=(r["dst"], ylim - 1.0),
                xytext=(r["src"], ylim - 1.0),
                arrowprops=dict(arrowstyle="->", lw=2),
            )

        info = (
            f"access=(CPU0:{r['cpu0_access']}, CPU1:{r['cpu1_access']})  "
            f"lat={r['access_latency']:.2f}  reward={r['reward']:.4f}  "
            f"valid_actions={r['valid_action_count']}  UPI timer after={r['upi_timer_after']}"
        )
        ax.text(0.01, 0.98, info, transform=ax.transAxes, ha="left", va="top", fontsize=10)

        out_path = out_dir / f"frame_step_{r['step']:05d}.png"
        fig.tight_layout()
        fig.savefig(out_path, dpi=140)
        plt.close(fig)
        saved_paths.append(str(out_path))
    return saved_paths


def main():
    parser = argparse.ArgumentParser(description="Visualize waterlevel animation from migration trace CSV.")
    parser.add_argument("--trace-csv", type=str, default="migration_trace.csv")
    parser.add_argument("--output-gif", type=str, default="waterlevel_animation.gif")
    parser.add_argument("--capacity-per-node", type=int, required=True)
    parser.add_argument("--fps", type=int, default=8)
    parser.add_argument("--stride", type=int, default=1,
                        help="Use every N-th row from the trace.")
    parser.add_argument("--only-migrations", action="store_true",
                        help="Visualize only MOVE/SWAP steps.")
    parser.add_argument("--max-frames", type=int, default=None,
                        help="Optional cap on number of frames after filtering/stride.")
    parser.add_argument("--title", type=str, default="Memory Tiering Waterlevel Animation")
    parser.add_argument("--keyframe-dir", type=str, default="",
                        help="If set, also save sampled PNG keyframes to this directory.")
    parser.add_argument("--keyframe-every", type=int, default=100,
                        help="Save one PNG every N rows.")
    args = parser.parse_args()

    rows = load_trace(args.trace_csv)
    rows = maybe_filter_rows(rows, args.only_migrations, args.stride, args.max_frames)

    out_path = render_animation(
        rows=rows,
        output_path=args.output_gif,
        capacity_per_node=args.capacity_per_node,
        fps=args.fps,
        title=args.title,
    )
    print(f"Saved animation to {out_path}")

    if args.keyframe_dir:
        paths = save_keyframes(rows, args.keyframe_dir, args.capacity_per_node, every=args.keyframe_every)
        print(f"Saved {len(paths)} keyframes to {args.keyframe_dir}")


if __name__ == "__main__":
    main()
