#!/usr/bin/env python3
# Generate PNG frames + an interactive HTML player from migration_trace.csv.
#
# Output:
#   <out_dir>/index.html
#   <out_dir>/frames/frame_000000.png ...

import argparse
import csv
import html
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import matplotlib.pyplot as plt


def parse_int_list(text: str) -> List[int]:
    text = (text or "").strip()
    if not text:
        return []
    return [int(x) for x in text.split()]


def parse_bool(text: str) -> bool:
    return str(text).strip().lower() in ("true", "1", "yes")


def load_trace(csv_path: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with open(csv_path, "r", newline="") as f:
        reader = csv.DictReader(f)
        required = {
            "step", "trace_idx", "cpu0_access", "cpu1_access", "action_id",
            "action_type", "src", "dst", "page", "victim", "is_swap",
            "score", "duration", "crosses_upi", "valid", "access_latency",
            "reward", "node_timers_before", "upi_timer_before",
            "node_timers_after", "upi_timer_after", "waterlevels_after",
            "migration_count_total", "swap_count_total",
            "pingpong_count_total", "valid_action_count",
        }
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV missing required columns: {sorted(missing)}")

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
                "is_swap": parse_bool(row["is_swap"]),
                "score": float(row["score"]),
                "duration": int(row["duration"]),
                "crosses_upi": parse_bool(row["crosses_upi"]),
                "valid": parse_bool(row["valid"]),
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
    if not rows:
        raise ValueError("CSV contains no data rows.")
    return rows


def filter_rows(
    rows: List[Dict[str, Any]],
    only_migrations: bool,
    stride: int,
    start_step: Optional[int],
    end_step: Optional[int],
    max_frames: Optional[int],
) -> List[Dict[str, Any]]:
    if start_step is not None:
        rows = [r for r in rows if r["step"] >= start_step]
    if end_step is not None:
        rows = [r for r in rows if r["step"] <= end_step]
    if only_migrations:
        rows = [r for r in rows if r["action_type"] != "IDLE"]
    if stride > 1:
        rows = rows[::stride]
    if max_frames is not None:
        rows = rows[:max_frames]
    if not rows:
        raise ValueError("No rows left after filtering.")
    return rows


def action_text(r: Dict[str, Any]) -> str:
    if r["action_type"] == "IDLE":
        return "IDLE"
    if r["is_swap"]:
        return f"SWAP: P{r['page']} {r['src']}→{r['dst']} + P{r['victim']} {r['dst']}→{r['src']}"
    return f"MOVE: P{r['page']} {r['src']}→{r['dst']}"


def render_frame(
    r: Dict[str, Any],
    frame_idx: int,
    total_frames: int,
    out_path: Path,
    capacity_per_node: int,
    ylim: float,
    title: str,
) -> None:
    levels = r["waterlevels_after"]
    n_nodes = len(levels)
    x = list(range(n_nodes))

    fig, ax = plt.subplots(figsize=(12, 7))
    bars = ax.bar(x, levels, alpha=0.88, edgecolor="black", linewidth=1.0)

    src = r["src"]
    dst = r["dst"]
    if r["action_type"] != "IDLE" and 0 <= src < n_nodes and 0 <= dst < n_nodes:
        bars[src].set_linewidth(3.0)
        bars[dst].set_linewidth(3.0)
        bars[src].set_alpha(1.0)
        bars[dst].set_alpha(1.0)

    ax.set_ylim(0, ylim)
    ax.set_xticks(x)
    ax.set_xticklabels([f"Node {i}" for i in x])
    ax.set_ylabel("Waterlevel (pages)")
    ax.set_title(f"{title}\nFrame {frame_idx + 1}/{total_frames} | Step {r['step']} | {action_text(r)}")

    ax.axhline(capacity_per_node, linestyle="--", linewidth=1.3)
    ax.text(n_nodes - 0.1, capacity_per_node + 0.15, f"Capacity = {capacity_per_node}",
            ha="right", va="bottom", fontsize=10)

    if n_nodes == 6:
        ax.axvline(2.5, linestyle=":", linewidth=1.1)
        ax.text(1.0, ylim - 0.4, "CPU0 domain", ha="center", va="top", fontsize=10)
        ax.text(4.0, ylim - 0.4, "CPU1 domain", ha="center", va="top", fontsize=10)

    for i, level in enumerate(levels):
        ax.text(i, level + 0.12, f"{level}/{capacity_per_node}",
                ha="center", va="bottom", fontsize=10)
        timer_after = r["node_timers_after"][i] if i < len(r["node_timers_after"]) else 0
        if timer_after > 0:
            ax.text(i, ylim - 0.85, f"timer={timer_after}", ha="center", va="top", fontsize=9)

    if r["action_type"] != "IDLE" and 0 <= src < n_nodes and 0 <= dst < n_nodes:
        y_arrow = ylim - 1.4
        ax.annotate("", xy=(dst, y_arrow), xytext=(src, y_arrow),
                    arrowprops=dict(arrowstyle="->", lw=2.5), annotation_clip=False)
        ax.text((src + dst) / 2.0, y_arrow + 0.25, f"{src} → {dst}",
                ha="center", va="bottom", fontsize=11)

    info = (
        f"trace_idx={r['trace_idx']}    "
        f"access=(CPU0:{r['cpu0_access']}, CPU1:{r['cpu1_access']})    "
        f"latency={r['access_latency']:.2f}    reward={r['reward']:.4f}\n"
        f"duration={r['duration']}    crosses_UPI={int(r['crosses_upi'])}    "
        f"UPI_timer_after={r['upi_timer_after']}    valid_actions={r['valid_action_count']}\n"
        f"migrations={r['migration_count_total']}    swaps={r['swap_count_total']}    "
        f"pingpong={r['pingpong_count_total']}"
    )
    ax.text(0.01, 0.02, info, transform=ax.transAxes, ha="left", va="bottom",
            fontsize=10, bbox=dict(boxstyle="round", alpha=0.12))

    fig.tight_layout()
    fig.savefig(out_path, dpi=130)
    plt.close(fig)


def write_html(html_path: Path, frames: List[Dict[str, Any]], title: str, default_ms: int) -> None:
    frame_data = []
    for f in frames:
        r = f["row"]
        frame_data.append({
            "file": f["file"],
            "frame": f["frame"],
            "step": r["step"],
            "action": action_text(r),
            "src": r["src"],
            "dst": r["dst"],
            "page": r["page"],
            "victim": r["victim"],
            "is_swap": r["is_swap"],
            "latency": r["access_latency"],
            "reward": r["reward"],
            "upi_timer_after": r["upi_timer_after"],
            "node_timers_after": r["node_timers_after"],
            "waterlevels_after": r["waterlevels_after"],
            "valid_action_count": r["valid_action_count"],
            "migration_count_total": r["migration_count_total"],
            "swap_count_total": r["swap_count_total"],
            "pingpong_count_total": r["pingpong_count_total"],
        })

    frame_json = json.dumps(frame_data, ensure_ascii=False)
    safe_title = html.escape(title)

    html_template = '''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>__TITLE__</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root {
    --bg: #0f172a;
    --panel: #111827;
    --panel2: #1f2937;
    --text: #e5e7eb;
    --muted: #9ca3af;
    --accent: #93c5fd;
    --border: #374151;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    background: var(--bg);
    color: var(--text);
  }
  header {
    padding: 18px 24px;
    border-bottom: 1px solid var(--border);
    background: #020617;
  }
  h1 {
    margin: 0;
    font-size: 20px;
    font-weight: 700;
  }
  .wrap {
    max-width: 1280px;
    margin: 0 auto;
    padding: 20px;
  }
  .player {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 340px;
    gap: 18px;
    align-items: start;
  }
  .image-panel, .side-panel, .controls {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 14px;
    box-shadow: 0 12px 30px rgba(0,0,0,0.25);
  }
  .image-panel { padding: 14px; }
  #frameImg {
    width: 100%;
    height: auto;
    display: block;
    border-radius: 10px;
    background: white;
  }
  .controls {
    margin-top: 14px;
    padding: 14px;
  }
  .buttons {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    margin-bottom: 12px;
  }
  button {
    background: var(--panel2);
    color: var(--text);
    border: 1px solid var(--border);
    padding: 8px 12px;
    border-radius: 10px;
    cursor: pointer;
    font-weight: 600;
  }
  button:hover { border-color: var(--accent); }
  input[type="range"] { width: 100%; }
  .row {
    display: grid;
    grid-template-columns: 120px 1fr;
    gap: 10px;
    align-items: center;
    margin: 9px 0;
  }
  .side-panel {
    padding: 16px;
    position: sticky;
    top: 16px;
  }
  .metric {
    border-bottom: 1px solid var(--border);
    padding: 8px 0;
  }
  .metric:last-child { border-bottom: none; }
  .label {
    color: var(--muted);
    font-size: 12px;
    margin-bottom: 3px;
  }
  .value {
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
    white-space: pre-wrap;
    word-break: break-word;
  }
  .hint {
    color: var(--muted);
    font-size: 13px;
    line-height: 1.45;
    margin-top: 12px;
  }
  @media (max-width: 980px) {
    .player { grid-template-columns: 1fr; }
    .side-panel { position: static; }
  }
</style>
</head>
<body>
<header><h1>__TITLE__</h1></header>

<div class="wrap">
  <div class="player">
    <div>
      <div class="image-panel">
        <img id="frameImg" src="" alt="waterlevel frame">
      </div>

      <div class="controls">
        <div class="buttons">
          <button id="firstBtn">⏮ First</button>
          <button id="prevBtn">◀ Prev</button>
          <button id="playBtn">▶ Play</button>
          <button id="nextBtn">Next ▶</button>
          <button id="lastBtn">Last ⏭</button>
        </div>

        <div class="row">
          <label for="frameSlider">Frame</label>
          <input id="frameSlider" type="range" min="0" max="0" value="0">
        </div>

        <div class="row">
          <label for="speedSlider">Delay</label>
          <input id="speedSlider" type="range" min="20" max="2000" step="20" value="__DEFAULT_MS__">
        </div>

        <div class="hint">
          Keyboard shortcuts: Space = play/pause, ←/→ = previous/next frame.
          Lower delay means faster playback.
        </div>
      </div>
    </div>

    <aside class="side-panel">
      <div class="metric"><div class="label">Frame</div><div class="value" id="frameValue"></div></div>
      <div class="metric"><div class="label">Step</div><div class="value" id="stepValue"></div></div>
      <div class="metric"><div class="label">Action</div><div class="value" id="actionValue"></div></div>
      <div class="metric"><div class="label">Src → Dst</div><div class="value" id="srcDstValue"></div></div>
      <div class="metric"><div class="label">Latency / Reward</div><div class="value" id="latRewardValue"></div></div>
      <div class="metric"><div class="label">Waterlevels</div><div class="value" id="waterValue"></div></div>
      <div class="metric"><div class="label">Node timers after</div><div class="value" id="timerValue"></div></div>
      <div class="metric"><div class="label">UPI timer after</div><div class="value" id="upiValue"></div></div>
      <div class="metric"><div class="label">Totals</div><div class="value" id="totalsValue"></div></div>
    </aside>
  </div>
</div>

<script>
const frames = __FRAME_JSON__;
let idx = 0;
let playing = false;
let timer = null;

const img = document.getElementById("frameImg");
const playBtn = document.getElementById("playBtn");
const frameSlider = document.getElementById("frameSlider");
const speedSlider = document.getElementById("speedSlider");

frameSlider.max = Math.max(0, frames.length - 1);

function fmt(x, digits=4) {
  if (typeof x !== "number") return x;
  return x.toFixed(digits);
}

function updateView() {
  const f = frames[idx];
  img.src = f.file;
  frameSlider.value = idx;

  document.getElementById("frameValue").textContent = `${idx + 1} / ${frames.length}`;
  document.getElementById("stepValue").textContent = f.step;
  document.getElementById("actionValue").textContent = f.action;
  document.getElementById("srcDstValue").textContent =
    (f.src >= 0 && f.dst >= 0) ? `${f.src} → ${f.dst}` : "N/A";
  document.getElementById("latRewardValue").textContent =
    `latency=${fmt(f.latency, 2)}\nreward=${fmt(f.reward, 4)}`;
  document.getElementById("waterValue").textContent = JSON.stringify(f.waterlevels_after);
  document.getElementById("timerValue").textContent = JSON.stringify(f.node_timers_after);
  document.getElementById("upiValue").textContent = f.upi_timer_after;
  document.getElementById("totalsValue").textContent =
    `valid_actions=${f.valid_action_count}\n` +
    `migrations=${f.migration_count_total}\n` +
    `swaps=${f.swap_count_total}\n` +
    `pingpong=${f.pingpong_count_total}`;
}

function setPlaying(v) {
  playing = v;
  playBtn.textContent = playing ? "⏸ Pause" : "▶ Play";
  if (timer) {
    clearTimeout(timer);
    timer = null;
  }
  if (playing) scheduleNext();
}

function scheduleNext() {
  if (!playing) return;
  const delay = Number(speedSlider.value);
  timer = setTimeout(() => {
    idx = (idx + 1) % frames.length;
    updateView();
    scheduleNext();
  }, delay);
}

document.getElementById("firstBtn").onclick = () => { idx = 0; updateView(); };
document.getElementById("lastBtn").onclick = () => { idx = frames.length - 1; updateView(); };
document.getElementById("prevBtn").onclick = () => { idx = Math.max(0, idx - 1); updateView(); };
document.getElementById("nextBtn").onclick = () => { idx = Math.min(frames.length - 1, idx + 1); updateView(); };
playBtn.onclick = () => setPlaying(!playing);

frameSlider.oninput = () => {
  idx = Number(frameSlider.value);
  updateView();
};

speedSlider.oninput = () => {
  if (playing) {
    setPlaying(false);
    setPlaying(true);
  }
};

document.addEventListener("keydown", (e) => {
  if (e.code === "Space") {
    e.preventDefault();
    setPlaying(!playing);
  } else if (e.key === "ArrowLeft") {
    idx = Math.max(0, idx - 1);
    updateView();
  } else if (e.key === "ArrowRight") {
    idx = Math.min(frames.length - 1, idx + 1);
    updateView();
  }
});

updateView();
</script>
</body>
</html>
'''

    html_text = (
        html_template
        .replace("__TITLE__", safe_title)
        .replace("__DEFAULT_MS__", str(default_ms))
        .replace("__FRAME_JSON__", frame_json)
    )
    html_path.write_text(html_text, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create PNG frames and an interactive HTML player from migration_trace.csv."
    )
    parser.add_argument("--trace-csv", type=str, default="migration_trace.csv")
    parser.add_argument("--out-dir", type=str, default="waterlevel_player")
    parser.add_argument("--capacity-per-node", type=int, required=True)
    parser.add_argument("--title", type=str, default="Memory Tiering Waterlevel Player")

    parser.add_argument("--only-migrations", action="store_true",
                        help="Only render MOVE/SWAP frames. Recommended for large traces.")
    parser.add_argument("--stride", type=int, default=1,
                        help="Render every N-th row after filtering.")
    parser.add_argument("--start-step", type=int, default=None,
                        help="Only include rows with step >= start-step.")
    parser.add_argument("--end-step", type=int, default=None,
                        help="Only include rows with step <= end-step.")
    parser.add_argument("--max-frames", type=int, default=None,
                        help="Optional maximum number of frames after filtering.")

    parser.add_argument("--default-delay-ms", type=int, default=160,
                        help="Initial playback delay in the HTML player.")
    parser.add_argument("--clean", action="store_true",
                        help="Delete old frame_*.png in the output frames directory before rendering.")

    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    frame_dir = out_dir / "frames"
    frame_dir.mkdir(parents=True, exist_ok=True)

    if args.clean:
        for p in frame_dir.glob("frame_*.png"):
            p.unlink()

    rows = load_trace(args.trace_csv)
    rows = filter_rows(
        rows=rows,
        only_migrations=args.only_migrations,
        stride=max(1, args.stride),
        start_step=args.start_step,
        end_step=args.end_step,
        max_frames=args.max_frames,
    )

    max_level = max(max(r["waterlevels_after"]) for r in rows)
    ylim = max(args.capacity_per_node, max_level) + max(2.0, args.capacity_per_node * 0.08)

    frames_for_html = []
    total = len(rows)

    print(f"Rendering {total} PNG frames into {frame_dir} ...")
    for i, r in enumerate(rows):
        filename = f"frame_{i:06d}.png"
        out_path = frame_dir / filename

        render_frame(
            r=r,
            frame_idx=i,
            total_frames=total,
            out_path=out_path,
            capacity_per_node=args.capacity_per_node,
            ylim=ylim,
            title=args.title,
        )

        frames_for_html.append({
            "file": f"frames/{filename}",
            "frame": i,
            "row": r,
        })

        if (i + 1) % 100 == 0 or (i + 1) == total:
            print(f"  rendered {i + 1}/{total}")

    html_path = out_dir / "index.html"
    write_html(
        html_path=html_path,
        frames=frames_for_html,
        title=args.title,
        default_ms=args.default_delay_ms,
    )

    print("\nDone.")
    print(f"Frames directory: {frame_dir}")
    print(f"HTML player:      {html_path}")
    print(f"Open this file in a browser: {html_path}")


if __name__ == "__main__":
    main()
