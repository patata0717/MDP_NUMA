#!/usr/bin/env bash
set -euo pipefail

LINUX_URL="${LINUX_URL:-https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git}"
LINUX_DIR="${LINUX_DIR:-linux}"
LINUX_BRANCH="${LINUX_BRANCH:-}"

echo "[download] Linux URL : ${LINUX_URL}"
echo "[download] Linux dir : ${LINUX_DIR}"
echo "[download] branch    : ${LINUX_BRANCH:-default branch}"

if [[ -d "${LINUX_DIR}/.git" ]]; then
    echo "[download] ${LINUX_DIR} already exists; fetching"
    git -C "${LINUX_DIR}" fetch --depth 1 origin ${LINUX_BRANCH:-}
else
    if [[ -n "${LINUX_BRANCH}" ]]; then
        git clone --depth 1 --branch "${LINUX_BRANCH}" "${LINUX_URL}" "${LINUX_DIR}"
    else
        git clone --depth 1 "${LINUX_URL}" "${LINUX_DIR}"
    fi
fi

echo "[download] done"
