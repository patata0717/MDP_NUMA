#!/bin/bash
set -e

cat >/usr/local/bin/mdp_autorun.sh <<'AUTORUN_EOF'
#!/bin/bash
set -euo pipefail

mkdir -p /mnt/hostshare
mount -t 9p -o trans=virtio,version=9p2000.L,msize=262144 hostshare /mnt/hostshare 2>/dev/null || true

JOB=/mnt/hostshare/train_guest/current_job.env
STATUS=/mnt/hostshare/train_guest/current_job.status
SERIAL_DEV=/dev/ttyS0

serial_log() {
    local msg="$*"
    echo "$msg" > "${SERIAL_DEV}" 2>/dev/null || true
    echo "$msg"
}

if [ ! -f "$JOB" ]; then
    echo "no job file" > "$STATUS"
    serial_log "HOST_JOB_STATUS status=no_job_file"
    exit 0
fi

source "$JOB"

if [ "${ENABLE:-0}" != "1" ]; then
    echo "job disabled" > "$STATUS"
    serial_log "HOST_JOB_STATUS status=disabled"
    exit 0
fi

TAG="${TAG:-autorun}"
SCALE="${SCALE:-18}"
OMP_THREADS="${OMP_THREADS:-4}"

mkdir -p "/mnt/hostshare/results_cem/${TAG}"

{
    echo "running TAG=$TAG SCALE=$SCALE OMP_THREADS=$OMP_THREADS"
    date
} > "$STATUS"

serial_log "HOST_JOB_START tag=${TAG} scale=${SCALE} omp_threads=${OMP_THREADS}"

bash /mnt/hostshare/train_guest/run_gapbs_suite.sh "$TAG" "$SCALE" "$OMP_THREADS" \
    >> "/mnt/hostshare/results_cem/${TAG}/autorun_console.log" 2>&1 || true

serial_log "HOST_JOB_END tag=${TAG}"

{
    echo "done"
    date
} >> "$STATUS"

sync
poweroff -f
AUTORUN_EOF

chmod +x /usr/local/bin/mdp_autorun.sh

cat >/etc/systemd/system/mdp-autorun.service <<'SERVICE_EOF'
[Unit]
Description=MDP CEM autorun benchmark job from hostshare
After=multi-user.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/mdp_autorun.sh

[Install]
WantedBy=multi-user.target
SERVICE_EOF

systemctl daemon-reload
systemctl enable mdp-autorun.service

echo "Installed mdp-autorun.service with host-side timing serial markers"
