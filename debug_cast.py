"""
Debug helper for AzanCast: shows what a Cast device REALLY does with the audio.

  python debug_cast.py                      # first device in config.json
  python debug_cast.py --device "Master Hub"
  python debug_cast.py --content-type video/mp4
  python debug_cast.py --volume 0.6 --reset --verbose
  python debug_cast.py --url https://example.com/other.mp3

It stays connected and prints every status update for --wait seconds
(the real script disconnects right after "playing", which is a suspect).
"""
import argparse
import json
import platform
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent


def hdr(t):
    print("\n=== %s ===" % t)


def check_url(url):
    hdr("1. Audio URL check (from this PC)")
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, method=method,
                                     headers={"Range": "bytes=0-1023"} if method == "GET" else {})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                print("%s -> HTTP %s" % (method, r.status))
                print("  final URL     :", r.geturl())
                print("  Content-Type  :", r.headers.get("Content-Type"))
                print("  Content-Length:", r.headers.get("Content-Length"))
                print("  CORS header   :", r.headers.get("Access-Control-Allow-Origin"))
                if method == "GET":
                    head = r.read(16)
                    print("  first bytes   :", head[:16])
                    if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
                        print("  -> looks like a real MP3")
                    elif head.lstrip().startswith(b"<"):
                        print("  -> !!! This is an HTML page, not audio (bad share link?)")
                return
        except urllib.error.HTTPError as e:
            print("%s -> HTTP %s %s" % (method, e.code, e.reason))
        except Exception as e:
            print("%s -> FAILED: %s" % (method, e))


def stop_discovery(browser):
    try:
        browser.stop_discovery()
    except AttributeError:
        import pychromecast
        pychromecast.discovery.stop_discovery(browser)


class MediaL:
    def new_media_status(self, s):
        print("[media] state=%s idle_reason=%s type=%s dur=%s t=%s id=%s" % (
            s.player_state, s.idle_reason, s.content_type, s.duration,
            s.current_time, (s.content_id or "")[:60]))
        MediaL.last = s
        if s.player_state in ("PLAYING", "BUFFERING"):
            MediaL.seen_playing = True
    def load_media_failed(self, item, error_code):
        print("[media] !!! LOAD FAILED item=%s error_code=%s" % (item, error_code))
        MediaL.failed = True
    last = None
    seen_playing = False
    failed = False


class CastL:
    def new_cast_status(self, s):
        print("[cast ] app=%s id=%s volume=%.2f muted=%s status=%s" % (
            s.display_name, s.app_id, s.volume_level, s.volume_muted, s.status_text))


class ConnL:
    def new_connection_status(self, s):
        print("[conn ] %s" % (s.status,))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device")
    ap.add_argument("--url")
    ap.add_argument("--content-type", default="audio/mpeg")
    ap.add_argument("--volume", type=float, help="set volume 0.0-1.0 and unmute")
    ap.add_argument("--reset", action="store_true", help="quit running app first")
    ap.add_argument("--wait", type=int, default=40, help="seconds to watch status")
    ap.add_argument("--verbose", action="store_true", help="pychromecast debug logs")
    a = ap.parse_args()

    cfg = json.load(open(BASE / "config.json", encoding="utf-8"))
    device = a.device or cfg["devices"][0]["name"]
    url = a.url or cfg["audioUrl"]

    hdr("0. Environment")
    print("Python      :", sys.version.split()[0], platform.platform())
    try:
        import pychromecast
        print("pychromecast:", getattr(pychromecast, "__version__", "unknown"))
    except ImportError:
        print("pychromecast not installed in this Python. Use .venv\\Scripts\\python")
        return
    if a.verbose:
        import logging
        logging.basicConfig(level=logging.DEBUG)
        logging.getLogger("zeroconf").setLevel(logging.INFO)
    print("Device      :", device)
    print("URL         :", url)
    print("Content-Type:", a.content_type)

    check_url(url)

    hdr("2. Discovery")
    casts, browser = pychromecast.get_chromecasts(timeout=12)
    target = None
    for c in casts:
        ci = c.cast_info
        mark = "  <== target" if c.name == device else ""
        print("  %-22s %-18s %s:%s%s" % (c.name, ci.model_name, ci.host, ci.port, mark))
        if c.name == device:
            target = c
    if not casts:
        print("  nothing found: firewall / wrong network / VPN? (mDNS needs UDP 5353)")
    if target is None:
        print("\nTarget device not found. Check the exact name above.")
        stop_discovery(browser)
        return

    hdr("3. TCP reachability of the device (port %s)" % target.cast_info.port)
    try:
        socket.create_connection((target.cast_info.host, target.cast_info.port), 5).close()
        print("OK")
    except Exception as e:
        print("FAILED:", e, "-> firewall or network isolation")

    hdr("4. Connect and play")
    target.register_connection_listener(ConnL())
    target.register_status_listener(CastL())
    mc = target.media_controller
    mc.register_status_listener(MediaL())
    target.wait(timeout=20)
    print("Connected. Status:", target.status)

    if a.reset and target.app_id:
        print("Quitting current app...")
        target.quit_app()
        time.sleep(4)
    if a.volume is not None:
        target.set_volume(a.volume)
        target.set_volume_muted(False)
        print("Volume set to", a.volume)

    mc.play_media(url, a.content_type)
    mc.block_until_active(timeout=15)
    print("block_until_active returned (app launched; this does NOT prove audio plays)")

    for _ in range(a.wait // 2):
        time.sleep(2)
        if MediaL.failed:
            break
    s = MediaL.last

    hdr("5. Verdict")
    if MediaL.failed:
        print("LOAD FAILED: device rejected the media. Check URL/content-type (section 1),")
        print("try --content-type video/mp4 or audio/mp3, or host the file elsewhere.")
    elif s is None:
        print("No media status ever arrived: device never accepted the load request.")
    elif MediaL.seen_playing:
        print("Device DID play (state reached PLAYING/BUFFERING), last state: %s." % s.player_state)
        print("If you heard it here but not with azan.py --test, the cause is the immediate")
        print("disconnect in azan.py. If you heard nothing, check volume/mute (cast line).")
    else:
        print("Never reached PLAYING. Last state=%s idle_reason=%s" % (s.player_state, s.idle_reason))
        if s.idle_reason == "ERROR":
            print("idle_reason ERROR = device could not fetch/decode the file.")

    target.disconnect(timeout=5)
    stop_discovery(browser)


if __name__ == "__main__":
    main()
