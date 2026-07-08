#!/usr/bin/env python3
import argparse
from pathlib import Path
import pandas as pd
import matplotlib.pyplot as plt

def save_group_bar(df, metric, title, ylabel, out):
    piv = df.pivot_table(index="bench", columns="policy", values=metric, aggfunc="mean")
    ax = piv.plot(kind="bar")
    ax.set_title(title)
    ax.set_ylabel(ylabel)
    ax.set_xlabel("Workload")
    ax.grid(True, axis="y", alpha=0.3)
    plt.xticks(rotation=25, ha="right")
    plt.tight_layout()
    plt.savefig(out, dpi=200)
    plt.close()

def save_phase_line(df, bench, metric, title, ylabel, out):
    d = df[df["bench"] == bench].copy()
    d["phase_point"] = d["phase"].astype(str) + "_" + d["point"].astype(str)

    order = list(dict.fromkeys(d["phase_point"].tolist()))
    d["phase_point"] = pd.Categorical(d["phase_point"], categories=order, ordered=True)

    piv = d.pivot_table(index="phase_point", columns="policy", values=metric, aggfunc="mean")
    ax = piv.plot(kind="line", marker="o")
    ax.set_title(title)
    ax.set_ylabel(ylabel)
    ax.set_xlabel("Phase")
    ax.grid(True, alpha=0.3)
    plt.xticks(rotation=30, ha="right")
    plt.tight_layout()
    plt.savefig(out, dpi=200)
    plt.close()

def save_tier_distribution(df, out):
    d = df.copy()

    for c in ["tier0", "tier1", "tier2", "samples"]:
        d[c] = pd.to_numeric(d[c], errors="coerce")

    d["tier0_ratio"] = d["tier0"] / d["samples"]
    d["tier1_ratio"] = d["tier1"] / d["samples"]
    d["tier2_ratio"] = d["tier2"] / d["samples"]

    g = d.groupby(["bench", "policy"])[["tier0_ratio", "tier1_ratio", "tier2_ratio"]].mean()

    ax = g.plot(kind="bar", stacked=True)
    ax.set_title("Tier locality: sampled page distribution")
    ax.set_ylabel("Page ratio")
    ax.set_xlabel("Workload / policy")
    ax.grid(True, axis="y", alpha=0.3)
    plt.xticks(rotation=35, ha="right")
    plt.tight_layout()
    plt.savefig(out, dpi=200)
    plt.close()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(args.csv)

    for c in ["local_ratio", "remote_ratio", "avg_dist"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    after = df[df["point"] == "after"].copy()

    save_group_bar(
        after,
        "local_ratio",
        "CPU locality: local page ratio",
        "Local page ratio",
        outdir / "fig_cpu_local_ratio.png",
    )

    save_group_bar(
        after,
        "remote_ratio",
        "Remote page ratio",
        "Remote page ratio",
        outdir / "fig_remote_ratio.png",
    )

    save_group_bar(
        after,
        "avg_dist",
        "Average CPU-to-page NUMA distance",
        "Average distance",
        outdir / "fig_avg_distance.png",
    )

    save_tier_distribution(
        after,
        outdir / "fig_tier_distribution.png",
    )

    for bench in sorted(df["bench"].dropna().unique()):
        save_phase_line(
            df,
            bench,
            "remote_ratio",
            "{}: remote ratio across phases".format(bench),
            "Remote ratio",
            outdir / "fig_{}_remote_ratio_over_phase.png".format(bench),
        )

        save_phase_line(
            df,
            bench,
            "avg_dist",
            "{}: average distance across phases".format(bench),
            "Average distance",
            outdir / "fig_{}_avg_distance_over_phase.png".format(bench),
        )

    print("[OK] figures written to {}".format(outdir))

if __name__ == "__main__":
    main()
