# AzanCast

A small Windows 10 background program that plays the Adhan on your Google Home / Chromecast devices at prayer times.

It is a Windows re-implementation of the original Linux `azan.py` script. Prayer times are calculated locally by `shalat.py` (the PrayTimes.org calculator), so no internet service is needed for the times themselves.

## Files

| File | Purpose |
|------|---------|
| `azan.py` | The daemon: calculates times, waits, casts the Adhan |
| `shalat.py` | PrayTimes calculator (unmodified, by PrayTimes.org) |
| `config.json` | All settings: location, method, devices, audio URL |
| `debug_cast.py` | Diagnostic tool for casting problems |
| `install.ps1` | Installs dependencies and registers the background task |
| `uninstall.ps1` | Removes the background task |
| `requirements.txt` | Python dependencies (`pychromecast`) |
| `azan.log` | Created at runtime; rotating log (about 500 KB x 3) |

## Requirements

- Windows 10
- Python 3 for Windows, installed with "Add Python to PATH" ticked (the `py` launcher must work)
- The PC and your Google Home devices on the same network and subnet (no VPN, no guest-network isolation)

## Setup

1. Put all the files in one folder, for example `C:\AzanCast`.
2. Edit `config.json` (see [Configuration](#configuration)). At minimum set your location and your device names.
3. Open PowerShell in that folder and run:
   ```powershell
   .\install.ps1
   ```
   If PowerShell refuses to run the script, run this first, then retry:
   ```powershell
   Set-ExecutionPolicy -Scope Process Bypass
   ```
4. When Windows Firewall asks, allow Python on **private networks**. Without this, devices will not be discovered.
5. Verify before trusting it:
   ```powershell
   .venv\Scripts\python azan.py --list     # are my devices found?
   .venv\Scripts\python azan.py --times    # are today's times right?
   .venv\Scripts\python azan.py --test     # play the Adhan now
   ```

The installer creates a virtualenv in `.venv`, installs dependencies, and registers a hidden Scheduled Task named **AzanCast** that:

- starts when you log on,
- restarts automatically (every minute, up to 999 times) if it dies,
- keeps running on battery and has no time limit.

It runs when you **log on**, not at boot. If the PC restarts and sits at the login screen, nothing will play until you sign in.

To stop and remove it: `.\uninstall.ps1`.

## Configuration

`config.json`:

```json
{
  "location": { "name": "Sammamish, WA", "latitude": 47.6163, "longitude": -122.0356 },
  "method": "ISNA",
  "asr": "Standard",
  "tune": {},
  "activeTimes": ["Dhuhr", "Asr", "Maghrib", "Isha"],
  "audioUrl": "https://storage.googleapis.com/azan-audio-0000001/Adhan01.mp3",
  "contentType": "audio/mpeg",
  "volume": null,
  "maxPlaySeconds": 300,
  "discoveryTimeout": 10,
  "devices": [ { "name": "Master Mini" }, { "name": "Office Hub" } ]
}
```

| Key | Meaning |
|-----|---------|
| `location` | Latitude/longitude used for the calculation. `name` is only for logs. |
| `method` | Calculation method: `MWL`, `ISNA`, `Egypt`, `Makkah`, `Karachi`, `Tehran`, `Jafari` |
| `asr` | `Standard` or `Hanafi` |
| `highLats` | Optional, for high latitudes: `NightMiddle`, `OneSeventh`, `AngleBased`, `None` |
| `tune` | Per-prayer offsets in minutes, e.g. `{ "Fajr": 2, "Isha": -1 }`. Useful to match your local mosque. |
| `activeTimes` | Which prayers trigger the Adhan. Add `"Fajr"` if you want it. |
| `audioUrl` | Must be a direct, publicly reachable HTTP(S) link to an audio file (see Notes) |
| `contentType` | MIME type sent to the device. Try `video/mp4` if `audio/mpeg` fails. |
| `volume` | `null` to leave the device volume alone, or `0.0`-`1.0` to set it (also unmutes) |
| `maxPlaySeconds` | Safety limit for how long to wait for the audio to finish. Raise it if your file is longer than 5 minutes. |
| `discoveryTimeout` | Seconds to search the network for devices |
| `devices` | Cast device names, exactly as shown in the Google Home app (use `--list`) |

Restart the task after editing the config:

```powershell
Stop-ScheduledTask AzanCast; Start-ScheduledTask AzanCast
```

## How it works

1. **Startup.** `azan.py` reads `config.json` and starts logging to `azan.log`.
2. **Times.** At startup and on each new calendar day it calls `shalat.py` to compute the day's prayer times from the coordinates and method. The UTC offset is taken from Windows for that specific date, so daylight saving changes are handled automatically. **The PC's time zone must match the configured location.**
3. **Waiting.** A loop checks the clock every 10 seconds. When the current time is within 90 seconds after a prayer in `activeTimes`, that prayer is triggered once (remembered for the day, so there are no repeats). The grace window means a brief delay or the loop waking from sleep will not cause a missed or doubled Adhan, but prayers that passed while the PC was asleep are skipped.
4. **Casting.** The cast job runs in its own thread so the clock loop is never blocked:
   - Discovers all configured devices in one network scan (mDNS, using `pychromecast`).
   - Starts one thread per device, in parallel.
   - Each thread sets volume (if configured), tells the device to load `audioUrl` in the Default Media Receiver, waits until the device reports it is actually playing, then **stays connected until the audio finishes** (or `maxPlaySeconds` passes) and disconnects.
   - Staying connected matters: disconnecting immediately makes the device drop the audio.
5. **Resilience.** The main loop restarts itself after an unexpected error, and the Scheduled Task restarts the whole process if it exits.

## Command line

| Command | Does |
|---------|------|
| `azan.py` | Run the daemon (what the Scheduled Task runs) |
| `azan.py --list` | List Cast devices found on the network |
| `azan.py --times` | Print today's prayer times and exit |
| `azan.py --test` | Play the Adhan on all configured devices now |

Use `.venv\Scripts\python` (not the system Python) so the dependencies are found.

## Debugging

**First, read the log:** `azan.log` in the install folder. Normal output per prayer looks like:

```
Dhuhr: casting to Master Mini, Office Hub
Master Mini: playing
Master Mini: finished (FINISHED)
```

Warnings to look for: `Device not found on network`, `playback never started`, `device rejected the media`.

**Check the task is running:**

```powershell
Get-ScheduledTask AzanCast | Get-ScheduledTaskInfo
```

**Run the diagnostic tool** when a device does not play:

```powershell
.venv\Scripts\python debug_cast.py --device "Master Mini"
```

It checks the audio URL from your PC, lists discovered devices, tests the TCP connection to the device, plays the audio while printing every status update, and ends with a verdict. Options:

| Option | Use |
|--------|-----|
| `--device NAME` | Device to test (default: first in config) |
| `--url URL` | Try a different audio file |
| `--content-type TYPE` | Try `video/mp4` or `audio/mp3` |
| `--volume 0.6` | Set volume and unmute |
| `--reset` | Quit whatever app the device is running first |
| `--wait N` | Seconds to watch (default 40) |
| `--verbose` | Show pychromecast debug logs |

**Common problems**

| Symptom | Likely cause and fix |
|---------|---------------------|
| Device not found | Name does not match exactly (use `--list`); Windows Firewall blocking Python (allow on private networks); VPN or different subnet; increase `discoveryTimeout` |
| `LOAD FAILED` / idle reason `ERROR` | Device cannot fetch or decode the file. Check the URL in `debug_cast.py` section 1, try another `contentType`, or host the file elsewhere |
| State reaches `PLAYING` but silent | Device volume is 0 or muted. Set `volume` in config |
| Times are off by an hour or more | PC time zone does not match the configured location, or wrong coordinates |
| Times differ from your mosque | Try another `method`, or use `tune` offsets |
| Nothing after reboot | The task starts at logon; sign in. Check `Get-ScheduledTask AzanCast` |
| Adhan cuts off | Raise `maxPlaySeconds` |
| Works with `--test`, not at prayer time | Check `azan.log` for the computed times and whether the task was running |

## Notes

- `audioUrl` must be a direct link the speakers can fetch from the internet. Cloud-storage "share" pages (for example Google Drive viewer links) return HTML, not audio, and will fail. `debug_cast.py` warns when it sees HTML.
- Prayer times are calculated, not downloaded, so they work offline. Casting needs the local network, and the audio file needs internet access from the speakers.
- `shalat.py` is the PrayTimes.org calculator (LGPL v3). Keep its copyright block intact.
