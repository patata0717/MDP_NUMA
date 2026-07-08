#!/usr/bin/env python3
"""
Multi-topology CEM kernel-in-the-loop trainer for MDP NUMA weights.

Purpose
-------
Train one MDP NUMA weight vector across multiple QEMU NUMA topologies,
so the policy learns topology-relative rules instead of one fixed SLIT table.

Default mode is runtime-weight mode:
    1. compile kernel once
    2. for each candidate and each topology:
         - write MDP_WEIGHTS into train_guest/current_job.env
         - boot QEMU with that topology and mdp_numa_tiers=...
         - guest autorun writes MDP_WEIGHTS to /proc/mdp_numa_weights
         - guest runs GAPBS suite and powers off
    3. aggregate candidate reward across topologies

Requires guest runner support:
    train_guest/run_gapbs_suite.sh must apply MDP_WEIGHTS, e.g.
        echo "$MDP_WEIGHTS" > /proc/mdp_numa_weights

Requires kernel support:
    /proc/mdp_numa_weights runtime setter
    mdp_numa_tiers= boot parameter for general tier mapping

Fallback old mode:
    --compile-per-candidate writes linux/mm/mdp_numa_weights.c and rebuilds
    before each candidate. This is slower and does not need /proc runtime weights.
"""

from __future__ import print_function

import argparse
import json
import math
import random
import shlex
import shutil
import subprocess
import time
from pathlib import Path

BENCHMARKS = ["bc", "bfs", "cc", "cc_sv", "pr", "pr_spmv", "sssp", "tc"]

WEIGHT_NAMES = [
    "bias",
    "linux_target_bonus",
    "cpu_local_bonus",
    "dst_free_weight",
    "dst_used_weight",
    "src_used_weight",
    "distance_weight",
    "tier_rank_weight",
    "memory_only_weight",
    "promote_weight",
    "scan_to_fault_weight",
    "same_cpu_domain_weight",
    "dst_tier0_weight",       # previously dst_dram_weight
    "dst_tier1_weight",       # previously dst_cxl_weight
    "dst_tier2plus_weight",   # previously dst_pmem_weight
    "reserved_hotcold_weight",
]

DEFAULT_TOPOLOGIES = [
    {
        "name": "t0_2cpu_2mem_4node",
        "smp": "4,sockets=2,cores=2,threads=1",
        "memory": "6G",
        "nodes": [
            {"id": 0, "cpus": "0-1", "size": "2G", "tier": 0},
            {"id": 1, "cpus": "2-3", "size": "2G", "tier": 0},
            {"id": 2, "cpus": None,  "size": "1G", "tier": 1},
            {"id": 3, "cpus": None,  "size": "1G", "tier": 2},
        ],
        "dist": [
            [10, 21, 17, 32],
            [21, 10, 28, 32],
            [17, 28, 10, 28],
            [32, 32, 28, 10],
        ],
    },
    {
        "name": "t1_4cpu_nodes_4dram",
        "smp": "4,sockets=4,cores=1,threads=1",
        "memory": "6G",
        "nodes": [
            {"id": 0, "cpus": "0", "size": "1536M", "tier": 0},
            {"id": 1, "cpus": "1", "size": "1536M", "tier": 0},
            {"id": 2, "cpus": "2", "size": "1536M", "tier": 0},
            {"id": 3, "cpus": "3", "size": "1536M", "tier": 0},
        ],
        "dist": [
            [10, 16, 24, 32],
            [16, 10, 16, 24],
            [24, 16, 10, 16],
            [32, 24, 16, 10],
        ],
    },
    {
        "name": "t2_3cpu_2mem_5node",
        "smp": "6,sockets=3,cores=2,threads=1",
        "memory": "8G",
        "nodes": [
            {"id": 0, "cpus": "0-1", "size": "2G", "tier": 0},
            {"id": 1, "cpus": "2-3", "size": "2G", "tier": 0},
            {"id": 2, "cpus": "4-5", "size": "2G", "tier": 0},
            {"id": 3, "cpus": None,  "size": "1G", "tier": 1},
            {"id": 4, "cpus": None,  "size": "1G", "tier": 2},
        ],
        "dist": [
            [10, 18, 28, 20, 36],
            [18, 10, 18, 24, 32],
            [28, 18, 10, 20, 28],
            [20, 24, 20, 10, 24],
            [36, 32, 28, 24, 10],
        ],
    },
]


def run_cmd(cmd, cwd=None, log_file=None, check=True):
    print("[RUN] {}".format(cmd), flush=True)

    if log_file is not None:
        log_file = Path(log_file)
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with open(str(log_file), "w") as f:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=str(cwd) if cwd is not None else None,
                stdout=f,
                stderr=subprocess.STDOUT,
            )
    else:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(cwd) if cwd is not None else None,
        )

    if check and proc.returncode != 0:
        raise RuntimeError("command failed: {}".format(cmd))

    return proc.returncode


def sanitize_tag(s):
    out = []
    for ch in str(s):
        if ch.isalnum() or ch in "_-.":
            out.append(ch)
        else:
            out.append("_")
    return "".join(out)


def geomean(vals):
    vals = [float(v) for v in vals]
    if not vals:
        return None
    return math.exp(sum(math.log(max(v, 1e-9)) for v in vals) / float(len(vals)))


def write_weights_c(kernel_dir, theta, idle_threshold, min_free_q8, allow_force_when_linux_idle):
    """
    Generate compile-time kernel weight file. Used only by --compile-per-candidate.
    """
    kernel_dir = Path(kernel_dir)
    weight_file = kernel_dir / "mm" / "mdp_numa_weights.c"

    theta_int = [int(round(v)) for v in theta]
    arr = ", ".join(str(v) for v in theta_int)

    content = """#include <linux/types.h>
#include <linux/mdp_numa.h>

/*
 * Auto-generated by train_guest/cem_kernel_train.py.
 * Do not edit manually during CEM training.
 *
 * Weight order:
"""

    for idx, name in enumerate(WEIGHT_NAMES):
        content += " *   [{}] {}\n".format(idx, name)

    content += """ */

s32 mdp_numa_weights[MDP_NUMA_NR_WEIGHTS] = {
        %s
};

s32 mdp_numa_idle_threshold = %d;
u32 mdp_numa_min_free_q8 = %d;
int mdp_numa_allow_force_when_linux_idle = %d;
""" % (
        arr,
        int(round(idle_threshold)),
        int(round(min_free_q8)),
        1 if allow_force_when_linux_idle else 0,
    )

    weight_file.write_text(content)
    print("[WRITE] {}".format(weight_file), flush=True)


def compile_kernel(kernel_dir, make_cmd, build_log):
    kernel_dir = Path(kernel_dir)
    cmd = (
        "export PATH=/opt/rh/devtoolset-11/root/usr/bin:/usr/bin:/bin:$PATH; "
        "unset ARCH; unset SRCARCH; "
        "{} -j$(nproc) ARCH=x86 bzImage".format(shlex.quote(make_cmd))
    )

    run_cmd(
        "bash --noprofile --norc -c {}".format(shlex.quote(cmd)),
        cwd=kernel_dir,
        log_file=build_log,
        check=True,
    )


def theta_to_runtime_weight_string(theta, idle_threshold, min_free_q8, allow_force_when_linux_idle):
    theta_int = [int(round(v)) for v in theta]
    vals = theta_int + [
        int(round(idle_threshold)),
        int(round(min_free_q8)),
        1 if allow_force_when_linux_idle else 0,
    ]
    return " ".join(str(v) for v in vals)


def write_job_file(workdir, tag, scale, omp_threads, theta=None,
                   idle_threshold=0, min_free_q8=13,
                   allow_force_when_linux_idle=False):
    """
    Guest autorun service reads this file from /mnt/hostshare/train_guest/current_job.env.
    Runtime-weight mode adds MDP_WEIGHTS for /proc/mdp_numa_weights.
    """
    workdir = Path(workdir)
    job_dir = workdir / "train_guest"
    job_dir.mkdir(parents=True, exist_ok=True)

    lines = [
        "ENABLE=1",
        "TAG={}".format(tag),
        "SCALE={}".format(int(scale)),
        "OMP_THREADS={}".format(int(omp_threads)),
    ]

    if theta is not None:
        lines.append('MDP_WEIGHTS="{}"'.format(
            theta_to_runtime_weight_string(
                theta,
                idle_threshold=idle_threshold,
                min_free_q8=min_free_q8,
                allow_force_when_linux_idle=allow_force_when_linux_idle,
            )
        ))

    job_file = job_dir / "current_job.env"
    job_file.write_text("\n".join(lines) + "\n")

    status_file = job_dir / "current_job.status"
    if status_file.exists():
        status_file.unlink()

    print("[JOB] {}".format(job_file), flush=True)


def disable_job_file(workdir):
    workdir = Path(workdir)
    job_dir = workdir / "train_guest"
    job_dir.mkdir(parents=True, exist_ok=True)
    job_file = job_dir / "current_job.env"
    job_file.write_text(
        "ENABLE=0\n"
        "TAG=disabled\n"
        "SCALE=18\n"
        "OMP_THREADS=4\n"
    )


def validate_topology(topo):
    name = topo.get("name")
    if not name:
        raise ValueError("topology missing name")

    nodes = topo.get("nodes")
    dist = topo.get("dist")
    smp = topo.get("smp")
    memory = topo.get("memory")

    if not smp:
        raise ValueError("topology {} missing smp".format(name))
    if not memory:
        raise ValueError("topology {} missing memory".format(name))
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("topology {} has no nodes".format(name))
    if not isinstance(dist, list) or len(dist) != len(nodes):
        raise ValueError("topology {} dist rows != nodes".format(name))

    ids = [int(n["id"]) for n in nodes]
    if ids != list(range(len(nodes))):
        raise ValueError(
            "topology {} node ids must be contiguous 0..N-1; got {}".format(name, ids)
        )

    for row in dist:
        if not isinstance(row, list) or len(row) != len(nodes):
            raise ValueError("topology {} dist must be NxN".format(name))

    for n in nodes:
        if "size" not in n:
            raise ValueError("topology {} node {} missing size".format(name, n.get("id")))
        if "tier" not in n:
            raise ValueError("topology {} node {} missing tier".format(name, n.get("id")))


def load_topologies(path=None, names=None):
    if path:
        path = Path(path).expanduser().resolve()
        data = json.loads(path.read_text())
        if isinstance(data, dict) and "topologies" in data:
            topologies = data["topologies"]
        elif isinstance(data, list):
            topologies = data
        else:
            raise ValueError("topology JSON must be a list or {'topologies': [...]}: {}".format(path))
    else:
        topologies = DEFAULT_TOPOLOGIES

    for topo in topologies:
        validate_topology(topo)

    if names:
        wanted = set(x.strip() for x in names.split(",") if x.strip())
        topologies = [t for t in topologies if t["name"] in wanted]
        missing = wanted - set(t["name"] for t in topologies)
        if missing:
            raise ValueError("requested topology names not found: {}".format(sorted(missing)))

    if not topologies:
        raise ValueError("no topologies selected")

    return topologies


def topology_to_qemu_args(topo):
    args = []
    nodes = topo["nodes"]
    dist = topo["dist"]

    for n in nodes:
        nid = int(n["id"])
        args += [
            "-object",
            "memory-backend-ram,id=mem{},size={}".format(nid, n["size"]),
        ]

    for n in nodes:
        nid = int(n["id"])
        cpus = n.get("cpus")
        if cpus is None or str(cpus).lower() == "none" or str(cpus) == "":
            args += [
                "-numa",
                "node,nodeid={},memdev=mem{}".format(nid, nid),
            ]
        else:
            args += [
                "-numa",
                "node,nodeid={},cpus={},memdev=mem{}".format(nid, cpus, nid),
            ]

    for i, row in enumerate(dist):
        for j, val in enumerate(row):
            args += [
                "-numa",
                "dist,src={},dst={},val={}".format(i, j, int(val)),
            ]

    return args


def topology_tier_string(topo):
    return ",".join(str(int(n.get("tier", 0))) for n in topo["nodes"])


def make_qemu_command(workdir, rootfs, seed, qemu_bin, mode, qemu_log, topo):
    workdir = Path(workdir)
    tier_str = topology_tier_string(topo)

    cmd = [
        qemu_bin,
        "-machine", "q35",
        "-cpu", "max",
        "-smp", str(topo["smp"]),
        "-m", str(topo["memory"]),
        "-nic", "none",
    ]

    cmd += topology_to_qemu_args(topo)

    cmd += [
        "-drive", "file={},format=qcow2,if=virtio".format(rootfs),
        "-drive", "file={},format=raw,if=virtio".format(seed),
        "-virtfs", "local,path={},mount_tag=hostshare,security_model=none,id=hostshare".format(workdir),
        "-smbios", "type=1,serial=ds=nocloud",
        "-kernel", str(workdir / "linux" / "arch" / "x86" / "boot" / "bzImage"),
        "-append",
        "root=/dev/vda1 rw rootwait console=ttyS0 systemd.unit=multi-user.target "
        "numa_balancing=enable mdp_numa_mode={} mdp_numa_trace_debug=0 mdp_numa_tiers={}".format(
            int(mode), tier_str
        ),
        "-display", "none",
        "-serial", "file:{}".format(qemu_log),
        "-monitor", "none",
    ]

    return cmd


def start_qemu(workdir, rootfs, seed, qemu_bin, mode, qemu_log, topo):
    print(
        "[QEMU] topology={} starting QEMU with -nic none; waiting for guest autorun poweroff".format(
            topo["name"]
        ),
        flush=True,
    )

    qemu_log = Path(qemu_log)
    qemu_log.parent.mkdir(parents=True, exist_ok=True)
    # Important for host-side timing:
    # remove stale serial logs before QEMU starts, otherwise the parser may read
    # old HOST_BENCH markers from a previous failed run.
    if qemu_log.exists():
        qemu_log.unlink()

    stdout_log = qemu_log.with_suffix(qemu_log.suffix + ".stdout.log")
    if stdout_log.exists():
        stdout_log.unlink()
    stdout_file = open(str(stdout_log), "wb")

    cmd = make_qemu_command(workdir, rootfs, seed, qemu_bin, mode, qemu_log, topo)

    proc = subprocess.Popen(
        cmd,
        cwd=str(workdir),
        stdout=stdout_file,
        stderr=subprocess.STDOUT,
    )

    return proc, stdout_file


def wait_for_qemu_exit(proc, timeout_sec):
    deadline = time.time() + timeout_sec

    while time.time() < deadline:
        rc = proc.poll()
        if rc is not None:
            return True, rc
        time.sleep(5)

    return False, None


def parse_serial_kv_line(line):
    out = {}
    for tok in line.strip().split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def wait_for_qemu_exit_and_parse_serial(proc, qemu_log, timeout_sec, poll_sec=0.005):
    """
    Host-side timing parser.

    The guest prints only event markers to /dev/ttyS0, for example:
        HOST_BENCH_START tag=... bench=bfs
        HOST_BENCH_END   tag=... bench=bfs rc=0
        GUEST_PROFILE    tag=... bench=bfs user_sec=... sys_sec=...

    Official benchmark runtimes are measured by the host clock at marker arrival.
    Guest profile values are saved only as auxiliary analysis data.
    """
    qemu_log = Path(qemu_log)
    deadline = time.monotonic() + float(timeout_sec)

    starts = {}
    host_runtimes = {}
    guest_profiles = {}
    failed = []
    serial_lines_seen = 0
    pos = 0

    def consume_available_lines(final=False):
        nonlocal pos, serial_lines_seen
        if not qemu_log.exists():
            return

        with open(str(qemu_log), "r", errors="replace") as f:
            f.seek(pos)
            while True:
                old_pos = f.tell()
                line = f.readline()
                if not line:
                    break

                # When following a regular file while QEMU is still writing,
                # readline() can return the current partial last line before the
                # newline arrives. Do not consume partial marker lines, otherwise
                # HOST_BENCH_START may be lost and HOST_BENCH_END will later look
                # like it has no matching start.
                if not final and not line.endswith("\n"):
                    pos = old_pos
                    break

                pos = f.tell()
                serial_lines_seen += 1
                now = time.monotonic()

                if "HOST_BENCH_START" in line:
                    kv = parse_serial_kv_line(line)
                    bench = kv.get("bench")
                    if bench:
                        starts[bench] = now

                elif "HOST_BENCH_END" in line:
                    kv = parse_serial_kv_line(line)
                    bench = kv.get("bench")
                    rc_s = kv.get("rc", "0")
                    try:
                        rc = int(rc_s)
                    except Exception:
                        rc = 999

                    if bench and bench in starts:
                        host_runtimes[bench] = now - starts[bench]
                    elif bench:
                        failed.append("missing_start_for_{}".format(bench))
                    else:
                        # Do not fail immediately on malformed/stale serial noise.
                        # The real failure check is done later by checking which
                        # benchmark runtimes are missing.
                        continue

                    if bench and rc != 0:
                        failed.append("bench_{}_rc_{}".format(bench, rc))

                elif "GUEST_PROFILE" in line:
                    kv = parse_serial_kv_line(line)
                    bench = kv.get("bench")
                    if bench:
                        guest_profiles[bench] = kv

    while time.monotonic() < deadline:
        consume_available_lines()

        rc = proc.poll()
        if rc is not None:
            # One final drain after QEMU exits.
            consume_available_lines(final=True)
            return {
                "qemu_finished": True,
                "qemu_returncode": rc,
                "host_runtimes": host_runtimes,
                "guest_profiles": guest_profiles,
                "serial_lines_seen": serial_lines_seen,
                "failed": sorted(set(failed)),
            }

        time.sleep(float(poll_sec))

    consume_available_lines(final=True)
    return {
        "qemu_finished": False,
        "qemu_returncode": None,
        "host_runtimes": host_runtimes,
        "guest_profiles": guest_profiles,
        "serial_lines_seen": serial_lines_seen,
        "failed": sorted(set(failed + ["qemu_timeout"])),
    }


def stop_qemu(proc, stdout_file):
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
    finally:
        stdout_file.close()


def parse_suite_result(workdir, tag):
    result_dir = Path(workdir) / "results_cem" / tag
    suite_file = result_dir / "{}_suite_summary.json".format(tag)

    if not suite_file.exists():
        return None, {}, ["suite_missing"]

    try:
        data = json.loads(suite_file.read_text())
    except Exception as exc:
        return None, {}, ["suite_json_error:{}".format(exc)]

    runtimes = data.get("runtimes", {})
    failed = data.get("failed", [])

    if failed:
        return None, runtimes, failed

    if "reward" not in data:
        return None, runtimes, ["reward_missing"]

    return float(data["reward"]), runtimes, []


def remove_old_result(workdir, tag):
    result_dir = Path(workdir) / "results_cem" / tag
    if result_dir.exists():
        shutil.rmtree(str(result_dir))


def sample_candidate(mu, sigma):
    return [random.gauss(m, s) for m, s in zip(mu, sigma)]


def clip_theta(theta, lo=-2048.0, hi=2048.0):
    return [max(lo, min(hi, v)) for v in theta]


def update_cem_distribution(mu, sigma, elites, sigma_floor):
    new_mu = []
    new_sigma = []

    for i in range(len(mu)):
        vals = [elite["theta"][i] for elite in elites]
        m = sum(vals) / float(len(vals))
        var = sum((v - m) ** 2 for v in vals) / float(len(vals))
        s = max(math.sqrt(var), sigma_floor)
        new_mu.append(m)
        new_sigma.append(s)

    return new_mu, new_sigma


def candidate_record_path(run_dir, gen, cand):
    return Path(run_dir) / "gen_{:02d}".format(gen) / "cand_{:02d}".format(cand) / "record.json"


def load_initial_distribution():
    # General topology-relative initial prior.
    mu = [
        254,    # bias
        204,    # linux_target_bonus
        204,    # cpu_local_bonus
        -4,     # dst_free_weight
        -2,     # dst_used_weight
        6,      # src_used_weight
        2,      # distance_weight
        -154,   # tier_rank_weight
        -189,   # memory_only_weight
        37,     # promote_weight
        -20,    # scan_to_fault_weight
        163,    # same_cpu_domain_weight
        303,    # dst_tier0_weight
        -135,   # dst_tier1_weight
        -223,   # dst_tier2plus_weight
        5,      # reserved_hotcold_weight
    ]

    # Moderate refinement sigma.
    #
    # Do not make sigma too small yet:
    #   - runtime is noisy
    #   - only population=4 was used
    #   - we want generalization across different NUMA structures
    #
    # Larger sigma on topology-level features:
    #   linux_target_bonus
    #   cpu_local_bonus
    #   tier_rank_weight
    #   memory_only_weight
    #   same_cpu_domain_weight
    #   tier one-hot weights
    sigma = [
        48,     # bias
        96,     # linux_target_bonus
        80,     # cpu_local_bonus
        4,      # dst_free_weight
        4,      # dst_used_weight
        4,      # src_used_weight
        8,      # distance_weight
        48,     # tier_rank_weight
        48,     # memory_only_weight
        48,     # promote_weight
        16,     # scan_to_fault_weight
        48,     # same_cpu_domain_weight
        64,     # dst_tier0_weight
        48,     # dst_tier1_weight
        64,     # dst_tier2plus_weight
        16,     # reserved_hotcold_weight
    ]

    return mu, sigma


def load_distribution_from_best_json(path, sigma_scale):
    mu, sigma = load_initial_distribution()
    path = Path(path).expanduser().resolve()
    data = json.loads(path.read_text())

    if "theta" not in data:
        raise ValueError("init json has no theta: {}".format(path))

    theta = data["theta"]
    if len(theta) != len(WEIGHT_NAMES):
        raise ValueError(
            "theta length mismatch: got {}, expected {}".format(
                len(theta), len(WEIGHT_NAMES)
            )
        )

    mu = [float(v) for v in theta]
    sigma = [max(1.0, float(s) * float(sigma_scale)) for s in sigma]

    print("[INIT] loaded mu from {}".format(path), flush=True)
    print("[INIT] sigma_scale={}".format(sigma_scale), flush=True)
    print("[INIT] mu={}".format(mu), flush=True)
    print("[INIT] sigma={}".format(sigma), flush=True)

    return mu, sigma


def evaluate_one_topology(args, workdir, tag, theta, topo, log_dir, runtime_weight_mode=True):
    remove_old_result(workdir, tag)

    write_job_file(
        workdir=workdir,
        tag=tag,
        scale=args.scale,
        omp_threads=args.omp_threads,
        theta=theta if runtime_weight_mode else None,
        idle_threshold=args.idle_threshold,
        min_free_q8=args.min_free_q8,
        allow_force_when_linux_idle=args.allow_force_when_linux_idle,
    )

    qemu_log = Path(log_dir) / "qemu-serial-{}.log".format(topo["name"])
    proc, stdout_file = start_qemu(
        workdir=workdir,
        rootfs=args.rootfs,
        seed=args.seed,
        qemu_bin=args.qemu_bin,
        mode=args.mode,
        qemu_log=qemu_log,
        topo=topo,
    )

    rec = {
        "topology": topo["name"],
        "tag": tag,
        "reward": None,
        "runtime_geomean": None,
        "runtimes": {},              # official host-side runtimes
        "host_runtimes": {},
        "guest_profiles": {},        # auxiliary user/sys/fault data
        "guest_json_reward": None,    # old guest-measured result, debug only
        "guest_json_runtimes": {},
        "guest_json_failed": [],
        "failed": [],
        "qemu_finished": False,
        "qemu_returncode": None,
        "serial_lines_seen": 0,
    }

    try:
        host_result = wait_for_qemu_exit_and_parse_serial(
            proc=proc,
            qemu_log=qemu_log,
            timeout_sec=args.qemu_timeout_sec,
        )
        rec["qemu_finished"] = bool(host_result["qemu_finished"])
        rec["qemu_returncode"] = host_result["qemu_returncode"]
        rec["host_runtimes"] = host_result["host_runtimes"]
        rec["runtimes"] = host_result["host_runtimes"]
        rec["guest_profiles"] = host_result["guest_profiles"]
        rec["serial_lines_seen"] = host_result.get("serial_lines_seen", 0)
        rec["failed"] = list(host_result.get("failed", []))

        if not rec["qemu_finished"]:
            raise RuntimeError("QEMU did not power off before timeout")
    finally:
        stop_qemu(proc, stdout_file)

    # Parse old guest JSON only for debugging / comparison.
    guest_reward, guest_runtimes, guest_failed = parse_suite_result(workdir, tag)
    rec["guest_json_reward"] = guest_reward
    rec["guest_json_runtimes"] = guest_runtimes
    rec["guest_json_failed"] = guest_failed

    missing = [b for b in BENCHMARKS if b not in rec["host_runtimes"]]
    if missing:
        rec["failed"].extend(["missing_host_runtime_{}".format(b) for b in missing])

    rec["failed"] = sorted(set(rec["failed"]))
    if rec["failed"]:
        raise RuntimeError("topology {} host-side timing failed: {}".format(topo["name"], rec["failed"]))

    host_geo = geomean([rec["host_runtimes"][b] for b in BENCHMARKS])
    rec["runtime_geomean"] = host_geo
    rec["reward"] = -host_geo
    return rec


def aggregate_topology_records(records):
    if not records:
        return None
    runtimes = []
    for r in records:
        if r.get("runtime_geomean") is None:
            return None
        runtimes.append(r["runtime_geomean"])
    return geomean(runtimes)


def runtime_values_summary(vals, stdev_penalty):
    vals = [float(v) for v in vals if v is not None]
    if not vals:
        return {
            "valid_count": 0,
            "runtime_geomean_values": [],
            "runtime_geomean_mean": None,
            "runtime_geomean_stdev": None,
            "runtime_geomean_score_mean_plus_penalty_stdev": None,
            "reward": None,
        }

    mean = sum(vals) / float(len(vals))
    stdev = 0.0
    if len(vals) > 1:
        var = sum((v - mean) ** 2 for v in vals) / float(len(vals) - 1)
        stdev = math.sqrt(var)

    score = mean + float(stdev_penalty) * stdev
    return {
        "valid_count": len(vals),
        "runtime_geomean_values": vals,
        "runtime_geomean_mean": mean,
        "runtime_geomean_stdev": stdev,
        "runtime_geomean_score_mean_plus_penalty_stdev": score,
        "stdev_penalty": float(stdev_penalty),
        "reward": -score,
    }


def evaluate_theta_repeat(args, workdir, theta, base_tag, topologies, log_dir,
                          repeat_idx, runtime_weight_mode=True):
    topo_records = []

    for topo in topologies:
        tag = "{}_r{}_{}".format(base_tag, repeat_idx, sanitize_tag(topo["name"]))
        tr = evaluate_one_topology(
            args=args,
            workdir=workdir,
            tag=tag,
            theta=theta,
            topo=topo,
            log_dir=log_dir,
            runtime_weight_mode=runtime_weight_mode,
        )
        topo_records.append(tr)
        print("[REPEAT_TOPO] tag={} repeat={} topology={} reward={} runtime_geo={}".format(
            base_tag, repeat_idx, topo["name"], tr["reward"], tr["runtime_geomean"]
        ), flush=True)

    agg = aggregate_topology_records(topo_records)
    return {
        "repeat": repeat_idx,
        "topology_records": topo_records,
        "runtime_geomean_over_topologies": agg,
        "reward": -agg if agg is not None else None,
    }


def confirm_candidate(args, workdir, kernel_dir, topologies, rec, cand_dir, screening_repeat=None):
    """
    Robustly re-evaluate a promising candidate.

    The initial screening run can be reused as repeat 0, then only the remaining
    repeats are re-run.  Final ranking uses:

        score = mean(runtime_geomean) + penalty * stdev(runtime_geomean)
        robust_reward = -score

    This prevents a single lucky run from becoming best.json.
    """
    repeats = []

    if screening_repeat is not None:
        repeats.append(screening_repeat)

    start_rep = len(repeats)

    if args.compile_per_candidate:
        # In compile-per-candidate mode the kernel may currently contain another
        # candidate's weights. Recompile once before confirmation.
        write_weights_c(
            kernel_dir,
            rec["theta"],
            args.idle_threshold,
            args.min_free_q8,
            args.allow_force_when_linux_idle,
        )
        compile_kernel(kernel_dir, args.make_cmd, Path(cand_dir) / "confirm_build.log")

    for rep in range(start_rep, args.confirm_repeats):
        rep_dir = Path(cand_dir) / "confirm_repeat_{:02d}".format(rep)
        rep_dir.mkdir(parents=True, exist_ok=True)
        repeat_tag = "{}_confirm".format(rec["tag"])

        try:
            rr = evaluate_theta_repeat(
                args=args,
                workdir=workdir,
                theta=rec["theta"],
                base_tag=repeat_tag,
                topologies=topologies,
                log_dir=rep_dir,
                repeat_idx=rep,
                runtime_weight_mode=not args.compile_per_candidate,
            )
            repeats.append(rr)
        except Exception as exc:
            repeats.append({
                "repeat": rep,
                "topology_records": [],
                "runtime_geomean_over_topologies": None,
                "reward": None,
                "failed": [str(exc)],
            })
            print("[CONFIRM_ERROR] tag={} repeat={} error={}".format(
                rec["tag"], rep, exc
            ), flush=True)

    vals = [r.get("runtime_geomean_over_topologies") for r in repeats
            if r.get("runtime_geomean_over_topologies") is not None]
    summary = runtime_values_summary(vals, args.robust_stdev_penalty)

    rec["confirmed"] = True
    rec["confirmation_repeats"] = repeats
    rec["robust_valid_count"] = summary["valid_count"]
    rec["robust_runtime_geomean_values"] = summary["runtime_geomean_values"]
    rec["robust_runtime_geomean_mean"] = summary["runtime_geomean_mean"]
    rec["robust_runtime_geomean_stdev"] = summary["runtime_geomean_stdev"]
    rec["robust_score_mean_plus_penalty_stdev"] = summary["runtime_geomean_score_mean_plus_penalty_stdev"]
    rec["robust_stdev_penalty"] = summary["stdev_penalty"]
    rec["robust_reward"] = summary["reward"]

    print("[CONFIRM] tag={} valid={} values={} mean={} stdev={} score={} robust_reward={}".format(
        rec["tag"],
        rec["robust_valid_count"],
        rec["robust_runtime_geomean_values"],
        rec["robust_runtime_geomean_mean"],
        rec["robust_runtime_geomean_stdev"],
        rec["robust_score_mean_plus_penalty_stdev"],
        rec["robust_reward"],
    ), flush=True)

    return rec


def eval_best_json(args, workdir, kernel_dir, topologies):
    eval_dir = Path(workdir) / "cem_runs" / "eval_best_json_multitopo"
    eval_dir.mkdir(parents=True, exist_ok=True)

    src = Path(args.eval_best_json).expanduser().resolve()
    data = json.loads(src.read_text())
    if "theta" not in data:
        raise ValueError("eval best json has no theta: {}".format(src))

    theta = [float(v) for v in data["theta"]]
    if len(theta) != len(WEIGHT_NAMES):
        raise ValueError("theta length mismatch: got {}, expected {}".format(
            len(theta), len(WEIGHT_NAMES)
        ))

    print("[EVAL_BEST_JSON] source={}".format(src), flush=True)
    print("[EVAL_BEST_JSON] source_tag={}".format(data.get("tag")), flush=True)
    print("[EVAL_BEST_JSON] repeats={}".format(args.eval_repeats), flush=True)
    print("[EVAL_BEST_JSON] tag_prefix={}".format(args.eval_tag_prefix), flush=True)
    print("[EVAL_BEST_JSON] theta_rounded={}".format([int(round(x)) for x in theta]), flush=True)

    # Runtime-weight mode still needs one kernel build, but does not need
    # recompilation per repeat.
    compile_kernel(kernel_dir, args.make_cmd, eval_dir / "build.log")

    records = []
    for rep in range(args.eval_repeats):
        rep_dir = eval_dir / "repeat_{:02d}".format(rep)
        rep_dir.mkdir(parents=True, exist_ok=True)
        try:
            rr = evaluate_theta_repeat(
                args=args,
                workdir=workdir,
                theta=theta,
                base_tag=args.eval_tag_prefix,
                topologies=topologies,
                log_dir=rep_dir,
                repeat_idx=rep,
                runtime_weight_mode=True,
            )
            records.append(rr)
            print("[EVAL_BEST_REPEAT] repeat={} reward={} runtime_geo={}".format(
                rep, rr["reward"], rr["runtime_geomean_over_topologies"]
            ), flush=True)
        except Exception as exc:
            records.append({
                "repeat": rep,
                "topology_records": [],
                "runtime_geomean_over_topologies": None,
                "reward": None,
                "failed": [str(exc)],
            })
            print("[EVAL_BEST_ERROR] repeat={} error={}".format(rep, exc), flush=True)

    valid_vals = [r["runtime_geomean_over_topologies"] for r in records
                  if r.get("runtime_geomean_over_topologies") is not None]
    robust = runtime_values_summary(valid_vals, args.robust_stdev_penalty)

    summary = {
        "source_json": str(src),
        "source_tag": data.get("tag"),
        "tag_prefix": args.eval_tag_prefix,
        "repeats": args.eval_repeats,
        "mode": args.mode,
        "scale": args.scale,
        "omp_threads": args.omp_threads,
        "topology_names": [t["name"] for t in topologies],
        "theta": theta,
        "theta_rounded": [int(round(x)) for x in theta],
        "records": records,
    }
    summary.update(robust)

    (eval_dir / "{}_summary.json".format(args.eval_tag_prefix)).write_text(
        json.dumps(summary, indent=2)
    )
    disable_job_file(workdir)
    print("[EVAL_BEST_DONE]", flush=True)
    print(json.dumps(summary, indent=2), flush=True)


def eval_current_weight(args, workdir, kernel_dir, topologies):
    eval_dir = Path(workdir) / "cem_runs" / "eval_current_weight_multitopo"
    eval_dir.mkdir(parents=True, exist_ok=True)

    print("[EVAL] current compile-time weight mode across topologies", flush=True)
    print("[EVAL] repeats={}".format(args.eval_repeats), flush=True)
    print("[EVAL] tag_prefix={}".format(args.eval_tag_prefix), flush=True)

    compile_kernel(kernel_dir, args.make_cmd, eval_dir / "build.log")

    records = []

    for rep in range(args.eval_repeats):
        rep_dir = eval_dir / "repeat_{:02d}".format(rep)
        rep_dir.mkdir(parents=True, exist_ok=True)
        topo_records = []

        for topo in topologies:
            tag = "{}_r{}_{}".format(args.eval_tag_prefix, rep, sanitize_tag(topo["name"]))
            try:
                tr = evaluate_one_topology(
                    args=args,
                    workdir=workdir,
                    tag=tag,
                    theta=None,
                    topo=topo,
                    log_dir=rep_dir,
                    runtime_weight_mode=False,
                )
                topo_records.append(tr)
                print("[EVAL_TOPO] repeat={} topology={} reward={}".format(rep, topo["name"], tr["reward"]), flush=True)
            except Exception as exc:
                topo_records.append({
                    "topology": topo["name"],
                    "tag": tag,
                    "reward": None,
                    "runtime_geomean": None,
                    "runtimes": {},
                    "failed": [str(exc)],
                    "qemu_finished": False,
                    "qemu_returncode": None,
                })
                print("[EVAL_ERROR] repeat={} topology={} error={}".format(rep, topo["name"], exc), flush=True)

        agg = aggregate_topology_records(topo_records)
        rec = {
            "repeat": rep,
            "topology_records": topo_records,
            "runtime_geomean_over_topologies": agg,
            "reward": -agg if agg is not None else None,
        }
        (rep_dir / "record.json").write_text(json.dumps(rec, indent=2))
        records.append(rec)

    valid = [r for r in records if r.get("runtime_geomean_over_topologies") is not None]
    summary = {
        "tag_prefix": args.eval_tag_prefix,
        "repeats": args.eval_repeats,
        "mode": args.mode,
        "scale": args.scale,
        "omp_threads": args.omp_threads,
        "topology_names": [t["name"] for t in topologies],
        "records": records,
        "valid_count": len(valid),
    }

    if valid:
        vals = [r["runtime_geomean_over_topologies"] for r in valid]
        mean = sum(vals) / float(len(vals))
        stdev = 0.0
        if len(vals) > 1:
            var = sum((v - mean) ** 2 for v in vals) / float(len(vals) - 1)
            stdev = math.sqrt(var)
        summary["runtime_geomean_values"] = vals
        summary["runtime_geomean_mean"] = mean
        summary["runtime_geomean_stdev"] = stdev
        summary["runtime_geomean_score_mean_plus_half_stdev"] = mean + 0.5 * stdev

    (eval_dir / "{}_summary.json".format(args.eval_tag_prefix)).write_text(json.dumps(summary, indent=2))
    disable_job_file(workdir)
    print("[EVAL_DONE]", flush=True)
    print(json.dumps(summary, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--workdir", default=str(Path.home() / "LINUX" / "qemu_mdp_exp" / "qemu_mdp_linux_exp"))
    parser.add_argument("--rootfs", default=str(Path.home() / "LINUX" / "rootfs" / "ubuntu-noble-server-cloudimg-amd64.img"))
    parser.add_argument("--seed", default=str(Path.home() / "LINUX" / "rootfs" / "seed.iso"))
    parser.add_argument("--qemu-bin", required=True)
    parser.add_argument("--make-cmd", default="/opt/rh/devtoolset-11/root/usr/bin/make")

    parser.add_argument("--generations", type=int, default=10)
    parser.add_argument("--population", type=int, default=4)
    parser.add_argument("--elite", type=int, default=2)

    parser.add_argument("--mode", type=int, default=2)
    parser.add_argument("--scale", type=int, default=18)
    parser.add_argument("--omp-threads", type=int, default=4)
    parser.add_argument("--qemu-timeout-sec", type=int, default=7200)
    parser.add_argument("--sigma-floor", type=float, default=1.0)
    parser.add_argument("--idle-threshold", type=float, default=0.0)
    parser.add_argument("--min-free-q8", type=float, default=13.0)
    parser.add_argument("--allow-force-when-linux-idle", action="store_true")
    parser.add_argument("--seed-rng", type=int, default=0)

    parser.add_argument("--topology-json", default=None, help="JSON file containing topology list or {'topologies': [...]}.")
    parser.add_argument("--topology-names", default=None, help="Comma-separated topology names to use.")

    parser.add_argument("--compile-per-candidate", action="store_true", help="Old slow mode: rebuild kernel for every candidate.")
    parser.add_argument("--init-best-json", default=None, help="Initialize CEM mu from previous best.json or record.json.")
    parser.add_argument("--init-sigma-scale", type=float, default=1.0)

    parser.add_argument("--eval-current-weight", action="store_true", help="Evaluate current compile-time mm/mdp_numa_weights.c across topologies.")
    parser.add_argument("--eval-best-json", default=None, help="Evaluate exact theta from a best.json/record.json using runtime MDP_WEIGHTS.")
    parser.add_argument("--eval-repeats", type=int, default=5)
    parser.add_argument("--eval-tag-prefix", default="eval_current_weight")

    parser.add_argument("--confirm-topk", type=int, default=2, help="After screening, robustly re-evaluate this many top candidates per generation.")
    parser.add_argument("--confirm-repeats", type=int, default=3, help="Total repeats for confirmed candidates, including the screening run as repeat 0.")
    parser.add_argument("--robust-stdev-penalty", type=float, default=0.5, help="Robust score = mean + penalty * stdev; reward = -score.")
    parser.add_argument("--no-include-mu-candidate", action="store_true", help="Do not force candidate 0 to be exactly current mu.")

    args = parser.parse_args()
    random.seed(args.seed_rng)

    workdir = Path(args.workdir).expanduser().resolve()
    kernel_dir = workdir / "linux"
    run_dir = workdir / "cem_runs_multitopo"
    run_dir.mkdir(parents=True, exist_ok=True)

    topologies = load_topologies(args.topology_json, args.topology_names)

    print("[INFO] selected topologies={}".format(" ".join(t["name"] for t in topologies)), flush=True)
    for topo in topologies:
        print("[TOPO] name={} smp={} memory={} tiers={}".format(
            topo["name"], topo["smp"], topo["memory"], topology_tier_string(topo)
        ), flush=True)

    if args.eval_best_json:
        eval_best_json(args, workdir, kernel_dir, topologies)
        return

    if args.eval_current_weight:
        eval_current_weight(args, workdir, kernel_dir, topologies)
        return

    if args.elite > args.population:
        raise ValueError("--elite cannot be larger than --population")

    if args.confirm_repeats < 1:
        raise ValueError("--confirm-repeats must be >= 1")

    if args.confirm_topk < args.elite:
        print("[WARN] --confirm-topk={} is smaller than --elite={}; using confirm_topk=elite".format(
            args.confirm_topk, args.elite
        ), flush=True)
        args.confirm_topk = args.elite

    if args.init_best_json:
        mu, sigma = load_distribution_from_best_json(args.init_best_json, args.init_sigma_scale)
    else:
        mu, sigma = load_initial_distribution()

    if not args.compile_per_candidate:
        print("[INFO] runtime-weight multitopology mode: compile kernel once, then pass MDP_WEIGHTS via current_job.env", flush=True)
        compile_kernel(kernel_dir, args.make_cmd, run_dir / "initial_build.log")
    else:
        print("[INFO] compile-per-candidate mode: kernel rebuild per candidate", flush=True)

    best = None
    history = []

    print("[INFO] workdir={}".format(workdir), flush=True)
    print("[INFO] qemu-bin={}".format(args.qemu_bin), flush=True)
    print("[INFO] benchmark suite={}".format(" ".join(BENCHMARKS)), flush=True)
    print("[INFO] no SSH mode: QEMU uses -nic none", flush=True)

    for gen in range(args.generations):
        gen_dir = run_dir / "gen_{:02d}".format(gen)
        gen_dir.mkdir(parents=True, exist_ok=True)
        candidates = []

        for cand in range(args.population):
            cand_dir = gen_dir / "cand_{:02d}".format(cand)
            cand_dir.mkdir(parents=True, exist_ok=True)
            base_tag = "gen{:02d}_cand{:02d}".format(gen, cand)
            if cand == 0 and not args.no_include_mu_candidate:
                theta = clip_theta(list(mu))
                print("[CANDIDATE] gen={} cand={} using exact current mu".format(gen, cand), flush=True)
            else:
                theta = clip_theta(sample_candidate(mu, sigma))

            rec = {
                "generation": gen,
                "candidate": cand,
                "tag": base_tag,
                "theta": theta,
                "weight_names": WEIGHT_NAMES,
                "reward": None,
                "runtime_geomean_over_topologies": None,
                "topology_records": [],
                "failed": [],
            }

            try:
                if args.compile_per_candidate:
                    write_weights_c(kernel_dir, theta, args.idle_threshold, args.min_free_q8, args.allow_force_when_linux_idle)
                    compile_kernel(kernel_dir, args.make_cmd, cand_dir / "build.log")

                topology_records = []
                for topo in topologies:
                    topo_tag = "{}_{}".format(base_tag, sanitize_tag(topo["name"]))
                    tr = evaluate_one_topology(
                        args=args,
                        workdir=workdir,
                        tag=topo_tag,
                        theta=theta,
                        topo=topo,
                        log_dir=cand_dir,
                        runtime_weight_mode=not args.compile_per_candidate,
                    )
                    topology_records.append(tr)
                    print("[TOPO_RESULT] gen={} cand={} topo={} reward={} runtime_geo={}".format(
                        gen, cand, topo["name"], tr["reward"], tr["runtime_geomean"]
                    ), flush=True)

                agg = aggregate_topology_records(topology_records)
                if agg is None:
                    raise RuntimeError("candidate has invalid topology aggregate")

                rec["topology_records"] = topology_records
                rec["runtime_geomean_over_topologies"] = agg
                rec["reward"] = -agg
                rec["failed"] = []

                # Do not update best.json from this single screening run.
                # The best candidate is updated only after robust confirmation.

                print("[CAND_SCREEN] gen={} cand={} reward={} runtime_geo_topologies={}".format(
                    gen, cand, rec["reward"], agg
                ), flush=True)

            except Exception as exc:
                print("[ERROR] gen={} cand={}: {}".format(gen, cand, exc), flush=True)
                if not rec["failed"]:
                    rec["failed"] = [str(exc)]

            finally:
                candidate_record_path(run_dir, gen, cand).write_text(json.dumps(rec, indent=2))
                candidates.append(rec)

        valid = [c for c in candidates if c.get("reward") is not None]
        valid.sort(key=lambda x: x["reward"], reverse=True)

        confirmed = []
        confirm_n = min(args.confirm_topk, len(valid))

        print("[GEN {}] screening_best={}".format(
            gen, valid[0]["reward"] if valid else None
        ), flush=True)
        print("[GEN {}] confirming top {} candidates with repeats={} penalty={}".format(
            gen, confirm_n, args.confirm_repeats, args.robust_stdev_penalty
        ), flush=True)

        for c in valid[:confirm_n]:
            cand_dir = gen_dir / "cand_{:02d}".format(c["candidate"])
            screening_repeat = {
                "repeat": 0,
                "topology_records": c.get("topology_records", []),
                "runtime_geomean_over_topologies": c.get("runtime_geomean_over_topologies"),
                "reward": c.get("reward"),
                "source": "screening",
            }
            c = confirm_candidate(
                args=args,
                workdir=workdir,
                kernel_dir=kernel_dir,
                topologies=topologies,
                rec=c,
                cand_dir=cand_dir,
                screening_repeat=screening_repeat,
            )
            candidate_record_path(run_dir, gen, c["candidate"]).write_text(json.dumps(c, indent=2))
            confirmed.append(c)

            if c.get("robust_reward") is not None:
                if best is None or c["robust_reward"] > best.get("robust_reward", -float("inf")):
                    best = dict(c)
                    (run_dir / "best.json").write_text(json.dumps(best, indent=2))
                    (run_dir / "best_robust.json").write_text(json.dumps(best, indent=2))
                    print("[BEST_ROBUST] gen={} cand={} robust_reward={} robust_score={}".format(
                        gen, c["candidate"], c["robust_reward"],
                        c.get("robust_score_mean_plus_penalty_stdev")
                    ), flush=True)

        robust_valid = [c for c in confirmed if c.get("robust_reward") is not None]
        robust_valid.sort(key=lambda x: x["robust_reward"], reverse=True)

        if len(robust_valid) >= args.elite:
            elites = robust_valid[:args.elite]
            mu, sigma = update_cem_distribution(mu, sigma, elites, args.sigma_floor)
            print("[GEN {}] CEM update uses robust-confirmed elites: {}".format(
                gen, [e["tag"] for e in elites]
            ), flush=True)
        elif len(valid) >= args.elite:
            # Fallback only if confirmation failed. This should be rare.
            elites = valid[:args.elite]
            mu, sigma = update_cem_distribution(mu, sigma, elites, args.sigma_floor)
            print("[WARN] not enough robust-confirmed candidates; CEM update uses screening elites", flush=True)
        else:
            print("[WARN] not enough valid candidates; keeping old distribution", flush=True)

        gen_summary = {
            "generation": gen,
            "mu": mu,
            "sigma": sigma,
            "weight_names": WEIGHT_NAMES,
            "topology_names": [t["name"] for t in topologies],
            "candidates": candidates,
            "confirmed_candidates": confirmed,
            "best_so_far": best,
            "confirm_topk": args.confirm_topk,
            "confirm_repeats": args.confirm_repeats,
            "robust_stdev_penalty": args.robust_stdev_penalty,
        }
        (gen_dir / "generation_summary.json").write_text(json.dumps(gen_summary, indent=2))
        history.append(gen_summary)
        (run_dir / "history.json").write_text(json.dumps(history, indent=2))

        print("[GEN {}] best_reward={}".format(gen, best["reward"] if best else None), flush=True)
        print("[GEN {}] mu={}".format(gen, mu), flush=True)

    disable_job_file(workdir)
    print("[DONE]", flush=True)
    if best is not None:
        print(json.dumps(best, indent=2), flush=True)


if __name__ == "__main__":
    main()
