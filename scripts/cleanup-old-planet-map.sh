#!/usr/bin/env bash
# Wait for global planet map download to finish, then remove the previous build.
set -euo pipefail

PMTILES_DIR="${1:-/home/ito/Docker/project-nomad/storage/maps/pmtiles}"
OLD_FILE="${PMTILES_DIR}/20260420.pmtiles"
NEW_FILE="${PMTILES_DIR}/20260521.pmtiles"
NEW_TMP="${PMTILES_DIR}/20260521.pmtiles.tmp"
MIN_BYTES=$((100 * 1024 * 1024 * 1024))  # ~100 GB — sanity check before delete
POLL_SEC=120
LOG="/home/ito/Docker/project-nomad/storage/logs/map-cleanup.log"
mkdir -p "$(dirname "$LOG")"

log() { echo "$(date -Iseconds) $*" >> "$LOG"; echo "$(date -Iseconds) $*"; }

log "Waiting for ${NEW_FILE} (min ${MIN_BYTES} bytes)..."

while true; do
  if [[ -f "$NEW_TMP" ]]; then
    size=$(stat -c%s "$NEW_TMP" 2>/dev/null || echo 0)
    log "Still downloading: $(numfmt --to=iec-i --suffix=B "$size" 2>/dev/null || echo "${size}B")"
  fi

  if [[ -f "$NEW_FILE" ]]; then
    size=$(stat -c%s "$NEW_FILE")
    if (( size >= MIN_BYTES )); then
      log "New map ready: $(numfmt --to=iec-i --suffix=B "$size" 2>/dev/null || echo "${size}B")"
      break
    fi
    log "Found ${NEW_FILE} but only ${size} bytes — waiting..."
  fi

  sleep "$POLL_SEC"
done

if [[ ! -f "$OLD_FILE" ]]; then
  log "Old file already gone: ${OLD_FILE}"
  exit 0
fi

old_size=$(stat -c%s "$OLD_FILE")
log "Removing old planet map: ${OLD_FILE} ($(numfmt --to=iec-i --suffix=B "$old_size" 2>/dev/null || echo "${old_size}B"))"
rm -f "$OLD_FILE"
log "Done. Freed ~$(numfmt --to=iec-i --suffix=B "$old_size" 2>/dev/null || echo "${old_size}B")."
