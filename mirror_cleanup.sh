#!/bin/bash
# Repeat the /buffalo library clean-up (Dec 26-27, 2026) on a backup drive.
#   usage: mirror_cleanup.sh /mnt/backuphub          dry run: shows what it would do
#          mirror_cleanup.sh /mnt/backuphub --apply  does it
# Never overwrites or deletes a movie. The drive must be mounted read-write to apply.
set -u
DRIVE=${1:?usage: $0 /mnt/drive [--apply]}
APPLY=${2:-}
V="$DRIVE/Videos"; B="$V/ Browse"
[ -d "$B" ] || { echo "no '$B' here"; exit 1; }
run() { if [ "$APPLY" = "--apply" ]; then "$@"; else echo "would: $*"; fi; }
note() { echo "  $*"; }

echo "== 1. merge Videos/Christmas into Browse/Christmas"
if [ -d "$V/Christmas" ]; then
  for e in "$V/Christmas"/*; do
    [ -e "$e" ] || continue
    n=$(basename "$e")
    if [ -e "$B/Christmas/$n" ]; then note "already in Browse/Christmas, left alone: $n"
    else run mv -n "$e" "$B/Christmas/"; fi
  done
  [ "$APPLY" = "--apply" ] && rmdir "$V/Christmas" 2>/dev/null && note "removed empty Videos/Christmas"
else note "no Videos/Christmas folder (nothing to merge)"; fi

echo "== 2. remove the self-looping Bourne shortcut"
L="$V/1B/The Bourne Movies/The Bourne Movies"
if [ -L "$L" ] && [ "$(readlink "$L")" = "$(readlink "/buffalo/Videos/1B/The Bourne Movies/The Bourne Movies" 2>/dev/null || readlink "$L")" ] \
   && [ "$(readlink -f "$L")" = "$(readlink -f "$V/1B/The Bourne Movies")" ]; then run rm "$L"
else note "not there, or not a loop (left alone)"; fi

link() {  # target (relative to Browse)  folder (relative to Browse)  link name
  local t="$B/$1" d="$B/$2" n="$3"
  if [ ! -e "$t" ]; then note "movie not on this drive, skipped: $1"; return; fi
  if [ -e "$d/$n" ] || [ -L "$d/$n" ]; then note "exists: $2/$n"; return; fi
  run ln -srn "$t" "$d/$n"
}
DH="../Die Hard 1, 2, 3, 4, 5 - Bruce Willis Action 1988-2013 Eng Subs 1080p [H264-mp4]/Die Hard 1988-2013"

echo "== 3. Christmas shortcuts"
link "$DH/01 Die Hard - Bruce Willis Action 1988 Eng Subs 1080p [H264-mp4].mp4" Christmas "Die Hard (1988).mp4"
link "$DH/02 Die Hard 2 Die Harder - Bruce Willis Action 1990 Eng Subs 1080p [H264-mp4].mp4" Christmas "Die Hard 2 (1990).mp4"

echo "== 4. Halloween shortcuts"
[ -d "$B/Halloween Movies" ] || run mkdir "$B/Halloween Movies"
H="Halloween Movies"
link "BeetleJuice 720p BRRip x264 1988"                    "$H" "Beetlejuice (1988)"
link "Christmas/The.Nightmare.Before.Christmas"            "$H" "The Nightmare Before Christmas (1993)"
link "The Addams Family (1991) [1080p]"                    "$H" "The Addams Family (1991)"
link "The Addams Family (2019) [BluRay] [1080p] [YTS.LT]"  "$H" "The Addams Family (2019)"
link "Ghostbusters (1984) 720p Bluray"                     "$H" "Ghostbusters (1984)"
link "Ghostbusters II (1989) [1080p]"                      "$H" "Ghostbusters II (1989)"
link "Ghostbusters.2016.HDRip.XViD-ETRG"                   "$H" "Ghostbusters (2016)"
link "Corpse Bride (2005) [1080p]"                         "$H" "Corpse Bride (2005)"
link "Coraline.2009.BluRay.720p.x264.YIFY.mp4"             "$H" "Coraline (2009).mp4"
link "Frankenweenie (2012) 1080p"                          "$H" "Frankenweenie (2012)"
link " kids shows/Hotel.Transylvania.2012.1080p.WEB-DL.H264-WEBiOS [PublicHD]" "$H" "Hotel Transylvania (2012)"
link "Hotel Transylvania 2 (2015)"                         "$H" "Hotel Transylvania 2 (2015)"
link "Hotel Transylvania 3 (2018)"                         "$H" "Hotel Transylvania 3 (2018)"
link "Goosebumps.2015.1080p.BRRip.x264.AAC-ETRG"           "$H" "Goosebumps (2015)"
link "Little Shop of Horrors DIRECTORS CUT (1986) [1080p]" "$H" "Little Shop of Horrors (1986)"
link "The Legend of Sleepy Hollow"                         "$H" "The Legend of Sleepy Hollow (Disney)"
link " kids shows/Spookley The Square Pumpkin"             "$H" "Spookley the Square Pumpkin"

echo "== broken shortcuts in Christmas / Halloween:"
[ "$APPLY" = "--apply" ] && find "$B/Christmas" "$B/Halloween Movies" -maxdepth 1 -xtype l 2>/dev/null | sed 's/^/  /'
[ "$APPLY" = "--apply" ] || echo "(dry run: add --apply to do it)"
