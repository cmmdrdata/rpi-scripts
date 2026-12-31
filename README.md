# rpi-scripts

Scripts for the Raspberry Pi media box (`rpi`, Pi 4) and its three drives:
`/buffalo` (the library), `/mnt/expansion` and `/mnt/backuphub` (backups).

Every script that changes files does a **dry run by default** and needs `--apply` to act,
unless noted. Run the library ones with `sudo HOME=/home/pi` so they find `~/.cache`.

## Cast lists and posters (cron)

| Script | What it does |
|---|---|
| `find_actors.py` | Writes `<video>.actors.txt` (cast, characters, director, TMDb id) next to each video. Each run first removes cast files whose video is gone. `--set VIDEO movie/ID` fixes a match by hand; `--ignore VIDEO` stops it ever looking a video up (`~/actors_ignore.txt`). |
| `find_art.py` | Downloads a TMDb poster for each video that has a cast file and no picture: `<video>.jpg`, or `poster.jpg` in a one-show TV folder. One download a minute. Each run first removes posters it made whose video is gone; pictures it didn't make are never touched. |
| `find_scores.py` | Rotten Tomatoes scores (via OMDb, key in `~/.omdb_api_key`) for library movies, then the other films on actor pages, saved to `~/.cache/find_actors/scores.json` for Popcorn Pi. One lookup every 86.5 s to stay under OMDb's free 1,000 a day; runs as the `find-scores` user service (`deploy/find-scores.service`). `--status` shows progress. |

Both skip their clean-up if more than 50 files look orphaned (a missing drive looks like
that). Setup:

```sh
cp find_actors.py find_art.py find_scores.py /buffalo/Python/
printf '%s' 'YOUR_TMDB_KEY' > ~/.tmdb_api_key && chmod 600 ~/.tmdb_api_key   # not in this repo
crontab -e   # paste the lines from crontab.example
```

Logs: `~/find_actors.log`, `~/find_art.log`; unmatched videos: `~/actors_unmatched.txt`;
removals: `~/orphans_removed.txt`.

## Finding duplicates and differences

| Script | What it does |
|---|---|
| `find_dups.py` | Lists movies stored more than once, by TMDb id. Report only. |
| `compare_by_id.py` | Which movies are missing from which drive, whatever folder they're in (by TMDb id). |
| `compare_libraries.py` | Compares two folders' videos by name and size, flagging moved files. |
| `hash_compare.py` | Compares drives by content (SHA-256; `--quick` samples 3 x 4 MB). Cache: `~/.cache/video_hashes.db`. |

## Cleaning up the library

| Script | What it does |
|---|---|
| `dedup_videos.py` | Removes a `Videos/<folder>` copy that is byte-identical to one in `Videos/ Browse`, after checking the kept copy is complete (full length, last 30 s decode cleanly). |
| `keep_best.py` | For a movie with several versions, keeps the best (resolution, then 5.1 sound, then HEVC, then size) after the same completeness check, and removes the rest. Reads `~/versions.json`. |
| `delete_dup_dirs.py` | Removes `Videos/` folders that are exact copies of the same-named `Videos/ Browse/` folder. |
| `rename_title.py` | Fixes a misspelled title: `rename_title.py "Old.Title." "New.Title." [--apply]` renames files, folders and links, and updates cast files, links and Popcorn Pi's database. |
| `mirror_cleanup.sh` | Repeats the Dec 2026 `/buffalo` clean-up on a backup drive. |

All of them repoint links, update Popcorn Pi's database (after backing it up) and log what
they did in `~/`.

## Backups: lsyncd (`lsyncd/`)

`/buffalo` is mirrored to the backups as files change: **Expansion** with deletions,
**Backup+ Hub** copy-only (never deletes). It runs whenever `/buffalo` and at least one
backup are mounted, syncing only to the ones that are; a one-minute timer restarts it when a
drive is plugged in or removed. Bitcoin data, `lost+found` and the trash are left alone
(`lsync_excludes.txt`).

```sh
sudo apt install lsyncd && sudo systemctl mask lsyncd
sudo install -m 755 lsyncd/lsyncd-buffalo-prep lsyncd/lsyncd-buffalo-watch /usr/local/sbin/
sudo install -m 644 lsyncd/*.service lsyncd/*.timer /etc/systemd/system/
cp lsyncd/lsync_excludes.txt ~/
sudo systemctl daemon-reload
sudo systemctl enable --now lsyncd-buffalo lsyncd-buffalo-watch.timer
```

`sync_drive.sh expansion|backuphub` does a one-off full sync with deletions (stop lsyncd first).
Log: `/var/log/lsyncd/lsyncd.log`.

## Time (`chrony/`)

The Pi 4 serves time to the home network; the Pi 2 follows it.

```sh
sudo apt install chrony
sudo cp chrony/home-server.conf /etc/chrony/conf.d/   # on the Pi 4
sudo cp chrony/home-client.conf /etc/chrony/conf.d/   # on the Pi 2
sudo systemctl restart chrony
```

## cec_vlc_remote.py

TV remote control of VLC over HDMI-CEC. Replaced on the Pi by `popcorn_remote.py` in the
**popcorn-pi** repo; kept here for reference.
