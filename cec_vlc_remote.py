#!/usr/bin/python3 -I
"""TV remote -> VLC bridge for the Pi (HDMI-CEC).

The Pi's kernel turns CEC remote buttons from the TV into key events on
/dev/input/event0 ("vc4-hdmi-0").  While VLC is running, this grabs that
device (so the desktop doesn't also act on the keys) and sends VLC
MPRIS commands over the session D-Bus:

    OK            play / pause
    Right / Left  jump forward / back 10 s
    Up / Down     jump forward / back 60 s
    Back          leave fullscreen (or stop, if not fullscreen)
    Play/Pause/Stop/FF/Rewind are handled too, if the TV ever sends them.

When VLC is not running the device is released and keys behave as before.
Only controls VLC; never touches files.
"""
import os, re, select, subprocess, sys, time

import evdev
from evdev import ecodes as e

CEC_DEV = "/dev/cec0"
INPUT_NAME = "vc4-hdmi-0"
VLC = "org.mpris.MediaPlayer2.vlc"
OBJ = "/org/mpris/MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
SMALL, BIG = 10, 60  # seconds


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def dbus(*args, reply=False):
    cmd = ["dbus-send", "--session", "--type=method_call", f"--dest={VLC}", OBJ]
    if reply:
        cmd.insert(2, "--print-reply")
    r = subprocess.run(cmd + list(args), capture_output=True, text=True, timeout=5)
    return r.stdout


def vlc_running():
    r = subprocess.run(
        ["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.DBus",
         "/org/freedesktop/DBus", "org.freedesktop.DBus.NameHasOwner", f"string:{VLC}"],
        capture_output=True, text=True, timeout=5)
    return "boolean true" in r.stdout


def seek(sec):
    dbus(f"{PLAYER}.Seek", f"int64:{int(sec * 1_000_000)}")


def back():
    out = dbus("org.freedesktop.DBus.Properties.Get", "string:org.mpris.MediaPlayer2",
               "string:Fullscreen", reply=True)
    if "boolean true" in out:
        dbus("org.freedesktop.DBus.Properties.Set", "string:org.mpris.MediaPlayer2",
             "string:Fullscreen", "variant:boolean:false")
        return "fullscreen off"
    dbus(f"{PLAYER}.Stop")
    return "stop"


ACTIONS = {
    e.KEY_OK: ("play/pause", lambda: dbus(f"{PLAYER}.PlayPause")),
    e.KEY_ENTER: ("play/pause", lambda: dbus(f"{PLAYER}.PlayPause")),
    e.KEY_SELECT: ("play/pause", lambda: dbus(f"{PLAYER}.PlayPause")),
    e.KEY_PLAYPAUSE: ("play/pause", lambda: dbus(f"{PLAYER}.PlayPause")),
    e.KEY_PLAY: ("play", lambda: dbus(f"{PLAYER}.Play")),
    e.KEY_PAUSE: ("pause", lambda: dbus(f"{PLAYER}.Pause")),
    e.KEY_STOP: ("stop", lambda: dbus(f"{PLAYER}.Stop")),
    e.KEY_RIGHT: (f"+{SMALL}s", lambda: seek(SMALL)),
    e.KEY_LEFT: (f"-{SMALL}s", lambda: seek(-SMALL)),
    e.KEY_FASTFORWARD: (f"+{SMALL}s", lambda: seek(SMALL)),
    e.KEY_REWIND: (f"-{SMALL}s", lambda: seek(-SMALL)),
    e.KEY_UP: (f"+{BIG}s", lambda: seek(BIG)),
    e.KEY_DOWN: (f"-{BIG}s", lambda: seek(-BIG)),
    e.KEY_BACK: ("back", back),
    e.KEY_EXIT: ("back", back),
    e.KEY_ESC: ("back", back),
}


def cec_setup():
    """Register as a playback device so the TV sends us remote buttons."""
    subprocess.run(["cec-ctl", "-d", CEC_DEV, "--playback", "-o", "RaspberryPi"],
                   capture_output=True, timeout=15)


def announce_active():
    """Tell the TV the Pi is the active source (needed for key routing)."""
    out = subprocess.run(["cec-ctl", "-d", CEC_DEV], capture_output=True, text=True,
                         timeout=15).stdout
    m = re.search(r"Physical Address\s*:\s*([0-9a-f.]+)", out)
    if m and m.group(1) != "f.f.f.f":
        subprocess.run(["cec-ctl", "-d", CEC_DEV, "--active-source",
                        f"phys-addr={m.group(1)}"], capture_output=True, timeout=15)
        return m.group(1)
    return None


def find_device():
    for p in evdev.list_devices():
        d = evdev.InputDevice(p)
        if d.name == INPUT_NAME:
            return d
        d.close()
    return None


def main():
    cec_setup()
    log("started")
    dev, grabbed, last_check = None, False, 0.0
    while True:
        try:
            if dev is None:
                dev = find_device()
                if dev is None:
                    time.sleep(5)
                    continue
                log("listening on", dev.path)
            now = time.monotonic()
            if now - last_check > 2:
                last_check = now
                running = vlc_running()
                if running and not grabbed:
                    dev.grab(); grabbed = True
                    pa = announce_active()
                    log("VLC open: remote now controls VLC", f"(active source {pa})" if pa else "")
                elif not running and grabbed:
                    dev.ungrab(); grabbed = False
                    log("VLC closed: remote released")
            r, _, _ = select.select([dev.fd], [], [], 1.0)
            if not r:
                continue
            for ev in dev.read():
                if ev.type != e.EV_KEY or ev.value != 1 or not grabbed:
                    continue
                act = ACTIONS.get(ev.code)
                if act:
                    res = act[1]()
                    log(e.KEY.get(ev.code, ev.code), "->", res if isinstance(res, str) and act[0] == "back" else act[0])
        except (OSError, subprocess.SubprocessError) as ex:
            log("error:", ex, "- retrying")
            try:
                if dev is not None:
                    dev.close()
            except OSError:
                pass
            dev, grabbed = None, False
            time.sleep(3)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
