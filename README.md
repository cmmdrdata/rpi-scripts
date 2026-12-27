# rpi-scripts

Scripts for the Raspberry Pi media box.

## find_actors.py

Walks a video folder and, for each video without one, writes `<video name>.actors.txt`
next to it with the cast (and characters) from TMDb. TV episodes get the episode's cast
including guest stars. It never overwrites or deletes files.

Setup on the Pi:

```sh
cp find_actors.py /buffalo/Python/find_actors.py && chmod 755 /buffalo/Python/find_actors.py
# TMDb v3 API key (not stored in this repo):
printf '%s' 'YOUR_TMDB_KEY' > ~/.tmdb_api_key && chmod 600 ~/.tmdb_api_key
crontab -e   # paste the line from crontab.example
```

Options: `--dry-run` (show what it would write), `--limit N`, `--retry-skipped`.
Videos it can't match go to `~/actors_unmatched.txt` and are retried after 30 days.
Log: `~/find_actors.log`.

## cec_vlc_remote.py

Lets the TV remote control VLC over HDMI-CEC (needs `python3-evdev`, `v4l-utils`).
While VLC is open: OK = play/pause, Right/Left = ±10 s, Up/Down = ±60 s,
Back = leave fullscreen (or stop).

```sh
sudo apt install python3-evdev v4l-utils
cp cec_vlc_remote.py ~/bin/ && chmod 755 ~/bin/cec_vlc_remote.py
mkdir -p ~/.config/systemd/user && cp cec-vlc-remote.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now cec-vlc-remote
```

> The TV remote service now lives in the **popcorn-pi** repo (`popcorn_remote.py`), which replaced
> `cec_vlc_remote.py` on the Pi. The copy here is kept for reference.
