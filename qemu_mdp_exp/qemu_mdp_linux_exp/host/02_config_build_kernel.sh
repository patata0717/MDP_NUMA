#!/usr/bin/env bash
set -euo pipefail

LINUX_DIR="${LINUX_DIR:-linux}"
JOBS="${JOBS:-$(nproc)}"

cd "${LINUX_DIR}"

echo "[config] x86_64_defconfig"
make x86_64_defconfig

enable() {
    ./scripts/config --enable "$1" || true
}

echo "[config] enable NUMA / tracing / virtio options"
enable CONFIG_NUMA
enable CONFIG_NUMA_BALANCING
enable CONFIG_MIGRATION
enable CONFIG_MEMORY_ISOLATION
enable CONFIG_COMPACTION
enable CONFIG_DEBUG_FS
enable CONFIG_FTRACE
enable CONFIG_FUNCTION_TRACER
enable CONFIG_KPROBES
enable CONFIG_KPROBE_EVENTS
enable CONFIG_TRACEPOINTS
enable CONFIG_TRACING
enable CONFIG_PROC_FS
enable CONFIG_SYSFS
enable CONFIG_TMPFS
enable CONFIG_DEVTMPFS
enable CONFIG_DEVTMPFS_MOUNT
enable CONFIG_BLK_DEV_INITRD
enable CONFIG_VIRTIO
enable CONFIG_VIRTIO_PCI
enable CONFIG_VIRTIO_BLK
enable CONFIG_VIRTIO_NET
enable CONFIG_SERIAL_8250
enable CONFIG_SERIAL_8250_CONSOLE
enable CONFIG_NET_9P
enable CONFIG_NET_9P_VIRTIO
enable CONFIG_9P_FS
enable CONFIG_9P_FS_POSIX_ACL
enable CONFIG_BPF
enable CONFIG_BPF_SYSCALL
enable CONFIG_BPF_EVENTS

make olddefconfig

echo "[build] make -j${JOBS}"
make -j"${JOBS}"

echo "[build] kernel image:"
ls -lh arch/x86/boot/bzImage
