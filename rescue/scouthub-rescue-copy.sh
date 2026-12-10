#!/bin/bash
# SCOUTHUB rescue: copy your files off a SCOUTHUB drive that won't start.
#
# Run this from any Fedora (or other Linux) live USB:
#   sudo bash scouthub-rescue-copy.sh /path/to/backup-drive
#
# It unlocks the SCOUTHUB drive (asks for the disk password), mounts it
# read-only, lets you choose the current files or an earlier Rewind point in
# time, and copies one person's home folder to the backup drive.
# Nothing on the SCOUTHUB drive is changed.
set -euo pipefail

DEST="${1:-}"
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }
[ -n "$DEST" ] && [ -d "$DEST" ] || { echo "Usage: sudo $0 /path/to/backup-folder"; exit 1; }

MNT=/mnt/scouthub-rescue
mkdir -p "$MNT"
cleanup() { umount "$MNT" 2>/dev/null || true; for m in /dev/mapper/scouthub-rescue-*; do [ -e "$m" ] && cryptsetup close "$m" || true; done; }
trap cleanup EXIT

echo "Looking for SCOUTHUB / Fedora drives…"
mapfile -t LUKS < <(lsblk -rpno NAME,FSTYPE | awk '$2=="crypto_LUKS"{print $1}')
mapfile -t BTRFS < <(lsblk -rpno NAME,FSTYPE | awk '$2=="btrfs"{print $1}')
i=0
for dev in "${LUKS[@]}"; do
  echo "Encrypted partition found: $dev ($(lsblk -dno SIZE "$dev"))"
  if cryptsetup open --readonly "$dev" "scouthub-rescue-$i"; then
    BTRFS+=("/dev/mapper/scouthub-rescue-$i")
  fi
  i=$((i+1))
done

FOUND=""
for dev in "${BTRFS[@]}"; do
  if mount -o ro,subvol=home "$dev" "$MNT" 2>/dev/null; then
    FOUND="$dev"; break
  fi
done
[ -n "$FOUND" ] || { echo "No SCOUTHUB home folder found."; exit 1; }
echo "Found home folders on $FOUND"

SOURCES=("$MNT (current files)")
if [ -d "$MNT/.scouthub-rewind" ]; then
  while IFS= read -r s; do SOURCES+=("$MNT/.scouthub-rewind/$s (Rewind point in time)"); done \
    < <(ls -1 "$MNT/.scouthub-rewind" | grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}T' | grep -v '\.json$' | sort -r | head -20)
fi
echo; echo "Copy from:"
select choice in "${SOURCES[@]}"; do [ -n "$choice" ] && break; done
SRC="${choice%% (*}"

echo; echo "Whose files?"
select person in $(ls -1 "$SRC" | grep -v '^\.'); do [ -n "$person" ] && break; done

TARGET="$DEST/SCOUTHUB-rescue-$person-$(date +%Y%m%d-%H%M)"
echo "Copying $SRC/$person to $TARGET …"
mkdir -p "$TARGET"
if command -v rsync >/dev/null; then
  rsync -a --info=progress2 --exclude='.cache' "$SRC/$person/" "$TARGET/"
else
  cp -a "$SRC/$person/." "$TARGET/"
fi
sync
echo "Done. Your files are in: $TARGET"
