#!/usr/bin/env bash
# scripts/monitor_resources.sh — Faz 3 stability testing helper (30+ min soak test /
# camera-disconnect test). Samples CPU%, RSS memory, thread count, open file descriptor count,
# and (if an NVIDIA GPU + nvidia-smi are present) GPU utilization/VRAM for the running
# mousekontrol daemon at a fixed interval, logs every sample to a CSV, and prints a min/avg/max
# summary -- including the first->last RSS delta and first->last FD delta, the actual "is this
# leaking memory/handles" signals -- on exit.
#
# FD count matters specifically for the capture.py reconnect loop (open VideoCapture -> failure
# -> release -> backoff -> open -> ...): a growing fd_count across many reconnects would mean a
# V4L2 camera handle isn't actually being released at the kernel level, which thread/RSS alone
# would not reliably catch.
#
# No project dependencies added: uses only ps/awk/nvidia-smi (all already on this machine),
# not psutil (not installed in .venv, and not worth adding just for a one-off test script).
#
# Usage:
#   ./scripts/monitor_resources.sh [interval_seconds] [output_csv] [pid]
#
# - interval_seconds: default 5
# - output_csv:        default logs/resource_monitor_<timestamp>.csv (repo-relative)
# - pid:                optional; if omitted, auto-detects and waits for the mousekontrol
#                        daemon to start (poll every 1s)
#
# Stops cleanly on Ctrl+C, or on its own if the daemon process exits (e.g. crashed) -- either
# way a summary is always printed, so you don't lose data by forgetting to Ctrl+C in time.
#
# Note on GPU columns: tracking.py's HandLandmarker is created with plain BaseOptions (no GPU
# delegate configured), so this daemon is expected to run CPU-only -- the gpu_proc_mem_mb
# column reading blank/empty for the whole run is the CORRECT expected result confirming that,
# not a script bug.

set -uo pipefail

INTERVAL="${1:-5}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_CSV="${2:-$REPO_ROOT/logs/resource_monitor_$(date +%Y%m%d_%H%M%S).csv}"
EXPLICIT_PID="${3:-}"
mkdir -p "$(dirname "$OUT_CSV")"

HAS_NVIDIA_SMI=0
command -v nvidia-smi >/dev/null 2>&1 && HAS_NVIDIA_SMI=1

echo "[monitor] interval: ${INTERVAL}s"
echo "[monitor] output:   $OUT_CSV"
if [ "$HAS_NVIDIA_SMI" = 1 ]; then
  echo "[monitor] GPU: nvidia-smi available (expect blank/0 gpu columns -- this daemon is CPU-only by config)"
else
  echo "[monitor] GPU: nvidia-smi not found -- gpu columns will be left blank"
fi

PID="$EXPLICIT_PID"
if [ -z "$PID" ]; then
  echo "[monitor] waiting for the mousekontrol daemon to start..."
  while [ -z "$PID" ]; do
    # Match the daemon's own entry point, not any command line containing the word (journalctl
    # -u mousekontrol -f, mousekontrolctl, an editor on the log) -- head -n1 picked the lowest PID.
    PID="$(pgrep -f '\.venv/bin/mousekontrol( |$)' | head -n1)"
    [ -z "$PID" ] && sleep 1
  done
fi
echo "[monitor] tracking PID $PID"

echo "timestamp,elapsed_s,cpu_percent,rss_mb,threads,fd_count,gpu_util_percent,gpu_proc_mem_mb" > "$OUT_CSV"

START_TS=$(date +%s)
STOP=0
trap 'STOP=1' INT TERM

while [ "$STOP" -eq 0 ]; do
  if ! kill -0 "$PID" 2>/dev/null; then
    echo
    echo "[monitor] PID $PID is no longer running -- daemon exited, stopping monitor"
    break
  fi

  read -r CPU RSS_KB THREADS < <(ps -o %cpu=,rss=,nlwp= -p "$PID" 2>/dev/null)
  if [ -z "${CPU:-}" ]; then
    echo
    echo "[monitor] could not read process stats for PID $PID (exited between checks?), stopping"
    break
  fi
  RSS_MB=$(awk -v k="$RSS_KB" 'BEGIN{printf "%.1f", k/1024}')
  FD_COUNT="$(ls "/proc/$PID/fd" 2>/dev/null | wc -l)"

  GPU_UTIL=""
  GPU_MEM=""
  if [ "$HAS_NVIDIA_SMI" = 1 ]; then
    GPU_MEM="$(nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader,nounits 2>/dev/null \
      | awk -F', *' -v p="$PID" '$1==p{print $2}')"
    GPU_UTIL="$(nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits 2>/dev/null | head -n1)"
  fi

  NOW_TS=$(date +%s)
  ELAPSED=$((NOW_TS - START_TS))
  TS_ISO="$(date -Iseconds)"

  echo "$TS_ISO,$ELAPSED,$CPU,$RSS_MB,$THREADS,$FD_COUNT,$GPU_UTIL,$GPU_MEM" >> "$OUT_CSV"
  printf "\r[monitor] t=%5ds  cpu=%5s%%  rss=%8s MB  threads=%2s  fds=%3s  gpu_util=%3s%%  gpu_mem=%5sMB   " \
    "$ELAPSED" "$CPU" "$RSS_MB" "$THREADS" "$FD_COUNT" "${GPU_UTIL:-NA}" "${GPU_MEM:-NA}"

  sleep "$INTERVAL"
done

echo
echo "[monitor] stopped. Summary from $OUT_CSV:"
awk -F',' 'NR>1 && $3!="" {
  n++; cpu_sum+=$3; rss_sum+=$4;
  if(n==1){cpu_min=cpu_max=$3; rss_min=rss_max=$4; first_rss=$4; first_threads=$5; first_fd=$6}
  if($3<cpu_min)cpu_min=$3; if($3>cpu_max)cpu_max=$3;
  if($4<rss_min)rss_min=$4; if($4>rss_max)rss_max=$4;
  last_rss=$4; last_elapsed=$2; last_threads=$5; last_fd=$6
}
END {
  if(n==0){print "  (no samples recorded)"; exit}
  printf "  samples:     %d over %ds (~%.1f min)\n", n, last_elapsed, last_elapsed/60
  printf "  cpu%%:        min=%.1f  avg=%.1f  max=%.1f\n", cpu_min, cpu_sum/n, cpu_max
  printf "  rss (MB):    min=%.1f  avg=%.1f  max=%.1f\n", rss_min, rss_sum/n, rss_max
  delta = last_rss - first_rss
  verdict = (delta > 20) ? "  <-- possible leak, investigate" : "  (looks stable)"
  printf "  rss delta:   %.1f MB (first -> last sample)%s\n", delta, verdict
  printf "  threads:     first=%s  last=%s%s\n", first_threads, last_threads, (first_threads != last_threads) ? "  <-- thread count changed, investigate" : "  (stable)"
  fd_delta = last_fd - first_fd
  # A few fds of noise (log file rotation, transient sockets) is normal -- only a sustained
  # climb across many camera reconnects (this script'"'"'s main FD use case) indicates a leak.
  fd_verdict = (fd_delta > 5) ? "  <-- possible FD/handle leak, investigate" : "  (stable)"
  printf "  fds:         first=%s  last=%s  delta=%s%s\n", first_fd, last_fd, fd_delta, fd_verdict
}' "$OUT_CSV"
echo "[monitor] full CSV: $OUT_CSV"
