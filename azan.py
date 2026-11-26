"""
AzanCast - plays the Adhan on Google Home / Chromecast devices at prayer times.

Usage:
  python azan.py            run the daemon (loops forever)
  python azan.py --list     discover Cast devices on the network
  python azan.py --times    print today's prayer times and exit
  python azan.py --test     play the Adhan on all configured devices now

Settings live in config.json next to this file.
"""
import argparse
import json
import logging
import sys
import threading
import time
from datetime import date, datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

from shalat import PrayTimes

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.json"
log = logging.getLogger("azan")


# ---------------------------------------------------------------- setup
def load_config():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def setup_logging(console):
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    fh = RotatingFileHandler(BASE / "azan.log", maxBytes=500_000,
                             backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)
    if console:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        log.addHandler(sh)


# ---------------------------------------------------------- prayer times
def compute_times(cfg, day):
    """Return {'fajr': datetime, ...} for the given date."""
    loc = cfg["location"]
    # UTC offset for that day, already includes DST, so pass dst=0
    tz = datetime.combine(day, datetime.min.time().replace(hour=12)) \
        .astimezone().utcoffset().total_seconds() / 3600

    pt = PrayTimes()
    pt.setMethod(cfg.get("method", "ISNA"))
    if cfg.get("asr"):                      # "Standard" or "Hanafi"
        pt.adjust({"asr": cfg["asr"]})
    if cfg.get("highLats"):
        pt.adjust({"highLats": cfg["highLats"]})
    for name, minutes in cfg.get("tune", {}).items():
        pt.offset[name.lower()] = minutes   # per-prayer minute offsets

    raw = pt.getTimes(day, (loc["latitude"], loc["longitude"]), tz, 0, "24h")
    out = {}
    for name, val in raw.items():
        try:
            h, m = val.split(":")
            out[name] = datetime.combine(day, datetime.min.time()).replace(
                hour=int(h), minute=int(m))
        except ValueError:
            pass                            # '-----' = not computable
    return out


def print_times(cfg, times, day):
    log.info("Prayer times for %s on %s", cfg["location"].get("name", ""), day)
    for n in ("fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha"):
        if n in times:
            log.info("  %-8s %s", n.capitalize(), times[n].strftime("%H:%M"))


# ------------------------------------------------------------- casting
def _stop_discovery(browser):
    try:
        browser.stop_discovery()
    except AttributeError:
        import pychromecast
        pychromecast.discovery.stop_discovery(browser)


class _MediaListener:
    """Tracks the device's real playback state."""
    def __init__(self, name):
        self.name = name
        self.state = None
        self.reason = None
        self.started = False
        self.failed = False

    def new_media_status(self, status):
        self.state = status.player_state
        self.reason = status.idle_reason
        if self.state in ("PLAYING", "BUFFERING"):
            self.started = True

    def load_media_failed(self, item, error_code):
        self.failed = True
        log.error("%s: device rejected the media (error %s)", self.name, error_code)


def _play_on(cast, cfg):
    """Play the Adhan and STAY CONNECTED until it finishes.
    Disconnecting early makes the device drop the audio."""
    name = cast.name
    max_secs = cfg.get("maxPlaySeconds", 300)
    try:
        cast.wait(timeout=15)
        if cfg.get("volume") is not None:
            cast.set_volume(float(cfg["volume"]))
            cast.set_volume_muted(False)
        mc = cast.media_controller
        listener = _MediaListener(name)
        mc.register_status_listener(listener)
        mc.play_media(cfg["audioUrl"], cfg.get("contentType", "audio/mpeg"))
        mc.block_until_active(timeout=15)

        # wait for the device to actually start playing
        deadline = time.time() + 20
        while not listener.started and not listener.failed and time.time() < deadline:
            time.sleep(0.5)
        if not listener.started:
            log.warning("%s: playback never started", name)
            return
        log.info("%s: playing", name)

        # keep the connection open until the audio finishes
        deadline = time.time() + max_secs
        while time.time() < deadline:
            if listener.state == "IDLE":
                break
            time.sleep(1)
        log.info("%s: finished (%s)", name, listener.reason or "timeout")
    except Exception:
        log.exception("Failed to play on %s", name)
    finally:
        try:
            cast.disconnect(timeout=5)
        except Exception:
            pass


def cast_adhan(cfg, prayer):
    import pychromecast
    names = [d["name"] for d in cfg["devices"]]
    log.info("%s: casting to %s", prayer, ", ".join(names))
    casts, browser = pychromecast.get_listed_chromecasts(
        friendly_names=names, timeout=cfg.get("discoveryTimeout", 10))
    try:
        found = {c.name for c in casts}
        for n in names:
            if n not in found:
                log.warning("Device not found on network: %s", n)
        threads = [threading.Thread(target=_play_on, args=(c, cfg), daemon=True)
                   for c in casts]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=cfg.get("maxPlaySeconds", 300) + 60)
    finally:
        _stop_discovery(browser)


def list_devices():
    import pychromecast
    casts, browser = pychromecast.get_chromecasts(timeout=10)
    for c in casts:
        print("%-25s %s" % (c.name, c.cast_info.model_name))
    _stop_discovery(browser)


# ---------------------------------------------------------------- daemon
def run(cfg):
    active = {p.lower() for p in cfg.get("activeTimes",
              ["Dhuhr", "Asr", "Maghrib", "Isha"])}
    window = timedelta(seconds=90)          # grace window to catch the minute
    current_day, times, played = None, {}, set()
    log.info("AzanCast started")

    while True:
        now = datetime.now()
        if now.date() != current_day:       # new day (or first run)
            current_day = now.date()
            times = compute_times(cfg, current_day)
            played = set()
            print_times(cfg, times, current_day)

        for name in active:
            t = times.get(name)
            if t and name not in played and timedelta(0) <= now - t < window:
                played.add(name)
                threading.Thread(target=cast_adhan, args=(cfg, name.capitalize()),
                                 daemon=True).start()
        time.sleep(10)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--times", action="store_true")
    ap.add_argument("--test", action="store_true")
    args = ap.parse_args()

    interactive = args.list or args.times or args.test or sys.stdout is not None
    setup_logging(console=interactive and sys.stdout is not None)
    cfg = load_config()

    if args.list:
        list_devices()
    elif args.times:
        print_times(cfg, compute_times(cfg, date.today()), date.today())
    elif args.test:
        cast_adhan(cfg, "Test")
    else:
        while True:                         # never die on a transient error
            try:
                run(cfg)
            except Exception:
                log.exception("Main loop crashed, restarting in 30s")
                time.sleep(30)


if __name__ == "__main__":
    main()
