#!/bin/bash
# sync_drive.sh expansion|backuphub - mirror /buffalo onto /mnt/<drive> with deletions
# (Bitcoin data, lost+found and trash excluded), then set the drive read-only again.
set -u
T=/mnt/$1
LOG=/home/pi/sync_$1.log
mountpoint -q "$T" || { echo "$(date '+%F %T') $T is not mounted, stopping" >> "$LOG"; exit 1; }
[ -d "$T/Videos" ] || { echo "$(date '+%F %T') $T has no Videos folder, stopping" >> "$LOG"; exit 1; }
echo "$(date '+%F %T') start /buffalo/ -> $T/" >> "$LOG"
mount -o remount,rw "$T"
ionice -c2 -n7 rsync -aH --delete --exclude-from=/home/pi/lsync_excludes.txt \
    --log-file="$LOG" --info=stats2 /buffalo/ "$T/" >> "$LOG" 2>&1
rc=$?
sync
mount -o remount,ro "$T"
echo "$(date '+%F %T') finished, rsync exit $rc, $(findmnt -no OPTIONS --target "$T" | cut -d, -f1)" >> "$LOG"
