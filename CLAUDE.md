# rpi-scripts: notes for Claude

Scripts for the Pi 4 media box and its drives. What each does: `README.md`.
Hosts, drives, services, cron, logs: `SYSTEM.md`.

## Deploying

- **On the Pi:** `find_actors.py` and `find_art.py` run from `/buffalo/Python/`; the other
  Python tools from `~/bin/`; the lsyncd files from `/usr/local/sbin` and
  `/etc/systemd/system`.
- **Workflow:** edit here, `python3 -m py_compile`, `scp` to the Pi, then `diff` the Pi
  copy against the repo before committing.
- **The TMDb key** is only in `~/.tmdb_api_key` on the Pi. Never put it in the repo or in
  output.
- **With sudo**, run as `sudo HOME=/home/pi python3 -I ...` so `~/.cache` (the hash cache
  `video_hashes.db`, `find_art/made.txt`) is pi's, not root's.

## Rules for changing the library (`/buffalo`)

- **Dry run first, every time:** report what would change, then `--apply` only after the
  user says yes to that exact action.
- **Before deleting a "duplicate",** prove it: full SHA-256 for identical copies, plus a
  completeness check of the copy that stays (ffprobe duration, last 30 s decode cleanly).
- **Keep things consistent:** move sidecars (`.actors.txt`, posters, `.srt`) with their
  video, repoint links (relative), update Popcorn Pi's `popcorn.db` after backing it up, and
  log to a file in `~/`.
- **Deletions on `/buffalo` reach Expansion within seconds** (lsyncd). The Backup+ Hub never
  deletes, so it's where to recover from.
- **Never copy, seed or fetch downloaded releases.** General rsync help for the user's own
  copies is fine.
- **Don't run `grep -r` over `/buffalo`:** it reads terabytes of video. Use `find` with
  name filters, or read only `.actors.txt` files.
- **Don't use `pkill -f` with a pattern that also appears in the ssh command line;** it
  kills its own shell.
