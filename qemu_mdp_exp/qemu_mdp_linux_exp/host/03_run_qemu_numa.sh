#!/usr/bin/env bash
set -euo pipefail

ROOTFS="${ROOTFS:-}"
LINUX_DIR="${LINUX_DIR:-linux}"
QEMU_BIN="${QEMU_BIN:-qemu-system-x86_64}"
SSH_FWD="${SSH_FWD:-10022}"

if [[ -z "${ROOTFS}" ]]; then
    echo "[ERROR] Please set ROOTFS=/path/to/rootfs.qcow2" >&2
    exit 1
fi

KERNEL="${LINUX_DIR}/arch/x86/boot/bzImage"
if [[ ! -f "${KERNEL}" ]]; then
    echo "[ERROR] Missing kernel image: ${KERNEL}" >&2
    exit 1
fi

echo "[qemu] kernel=${KERNEL}"
echo "[qemu] rootfs=${ROOTFS}"

exec "${QEMU_BIN}" \
  -enable-kvm \
  -machine q35,accel=kvm \
  -cpu host \
  -smp 4,sockets=2,cores=2,threads=1 \
  -m 6G \
  -object memory-backend-ram,id=mem0,size=2G \
  -object memory-backend-ram,id=mem1,size=2G \
  -object memory-backend-ram,id=mem2,size=1G \
  -object memory-backend-ram,id=mem3,size=1G \
  -numa node,nodeid=0,cpus=0-1,memdev=mem0 \
  -numa node,nodeid=1,cpus=2-3,memdev=mem1 \
  -numa node,nodeid=2,memdev=mem2 \
  -numa node,nodeid=3,memdev=mem3 \
  -numa dist,src=0,dst=0,val=10 \
  -numa dist,src=0,dst=1,val=21 \
  -numa dist,src=0,dst=2,val=17 \
  -numa dist,src=0,dst=3,val=32 \
  -numa dist,src=1,dst=0,val=21 \
  -numa dist,src=1,dst=1,val=10 \
  -numa dist,src=1,dst=2,val=28 \
  -numa dist,src=1,dst=3,val=32 \
  -numa dist,src=2,dst=0,val=17 \
  -numa dist,src=2,dst=1,val=28 \
  -numa dist,src=2,dst=2,val=10 \
  -numa dist,src=2,dst=3,val=28 \
  -numa dist,src=3,dst=0,val=32 \
  -numa dist,src=3,dst=1,val=32 \
  -numa dist,src=3,dst=2,val=28 \
  -numa dist,src=3,dst=3,val=10 \
  -drive file="${ROOTFS}",format=qcow2,if=virtio \
  -netdev user,id=n0,hostfwd=tcp::"${SSH_FWD}"-:22 \
  -device virtio-net-pci,netdev=n0 \
  -virtfs local,path="$(pwd)",mount_tag=hostshare,security_model=none,id=hostshare \
  -kernel "${KERNEL}" \
  -append "root=/dev/vda rw console=ttyS0 nokaslr numa_balancing=enable" \
  -nographic
