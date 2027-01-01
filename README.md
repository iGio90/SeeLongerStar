# SeeLongerStar

**Single frames of 180, 240 and 300 seconds with a ZWO Seestar S50 Pro.** The app stops at 60 s, and at 120 s with its hidden switch. The sensor can do more.

Experimental. Tried on one telescope: an S50 Pro with firmware 10.03. At your own risk, on your own telescope. Not affiliated with ZWO.

> **It does not guide, and at these lengths you will most likely want guiding.** The gears of the S50 Pros we measured swing the picture by 3 to 14 arcseconds, over and over, in about 16 minutes, and any error in the polar alignment adds a steady drift. On our telescope that turned the stars of 300 s frames into short lines.
> Guiding for the Seestar is what **[SeeBetterStar](https://github.com/iGio90/SeeBetterStar)** is about.

## Why this exists

We wanted longer frames for narrow filters, where the sky is so dark that the camera's own noise counts. The telescope accepts a request for 300 s, but no picture ever comes back. We wanted to know why.

## Why the telescope stops at 119.3 s

- The main camera of our S50 Pro is an OmniVision OV08B10 (sold as OS08B10). Its driver counts an exposure in sensor lines and stops at 65,527 of them. At the normal clock that is **119.3 s**.
- Ask for more and the sensor still ends at 119.3 s. ZWO's camera library throws away a frame that comes more than a second too early and waits for the next one, which is too short again. So nothing arrives. With the slower clock the picture comes late enough to pass: a 300 s frame took 304 s in all.
- The number of lines is fixed, but the length of one line is not. It hangs on the sensor's clock, and register `0x0328` divides that clock. A slower clock makes each line longer, and the same 65,527 lines take longer.

| `0x0328` | Clock | Ask the telescope for | Real light |
|---|---|---|---|
| `0x05` (normal) | 1x | up to 119 s | up to 119.3 s |
| `0x08` | 1/1.5 | 179.5 s | 178.9 s |
| `0x0b` | 1/2 | 239.2 s | 238.6 s |
| `0x0e` | 1/2.5 | 300.5 s | 298.2 s |

We took 27 such frames in the night of 29 to 30 December 2026, 15 of them in a row on the Owl Nebula with our guider running.

**Nothing is flashed or installed.** The driver writes all its registers again at every start of the sensor, so the slow clock holds for one exposure only. If a run is cut off, by a lost Wi-Fi for example, the exposure time, the gain or the page can stay changed: the script tries again over a new connection and tells you. The exposure time and the gain you can set again in the app; a restart resets the sensor.

## What it brings, honestly

- **Little, for most people.** For the same total time, 300 s frames went 0.00 to 0.09 magnitudes deeper than 120 s frames, calculated for the skies we recorded. It pays most with narrow filters under a dark sky.
- **A bad frame costs five minutes** instead of two.
- **Very bright stars clip lower.** At the slower clock the cores of strongly overexposed stars read a flat value of about 41,000 to 46,000 instead of 65,520. A program that looks for 65,520 misses them, and their colour goes wrong.
- **Take darks of the same length.** Warm pixels grow with the time. Do it in a dark place: the closed arm lets light in, and a 300 s "dark" in a room by day comes out completely white.
- **No live stacking.** These are single pictures. You stack them yourself.

## How it is done

Everything goes through the telescope's own control connection (TCP 4700), signed in like the official app. Three steps for each frame:

1. On the page `preview`, set the exposure: `set_control_value {"name": "Exposure", "val": 300500000}` (microseconds). This path has no list of allowed times, unlike the stacking.
2. Send `start_exposure`. As soon as the sensor runs, a small script on the telescope slows its clock. We start that script just before, in the background, with the method `popen`.
3. When the telescope reports the exposure as complete, send `save_image`. The FITS file lies in the folder `Preview` of the telescope's storage.

This is the script for the telescope, `slow_clock.sh`. It changes nothing unless the sensor is the right one, in the right mode and at its normal clock. If a write fails half-way, it puts the old value back and checks it:

```sh
#!/bin/sh
# Runs ON the telescope, started by seelongerstar.py. Waits for the next exposure, then slows the
# sensor's clock for that one exposure.  usage: sh slow_clock.sh 08|0b|0e   (normal value: 05)
new=$1
case "$new" in 08|0b|0e) ;; *) echo "BAD: use 08, 0b or 0e; nothing changed"; exit 2 ;; esac
r() { i2ctransfer -y -f 5 w2@0x36 "0x${1%??}" "0x${1#??}" "r${2:-1}" 2>/dev/null; }
w() { i2ctransfer -y -f 5 w3@0x36 "0x${1%??}" "0x${1#??}" "0x$2" 2>/dev/null; }
no() { echo "BAD: $1; nothing changed"; exit 1; }
[ "$(r 300a 3)" = "0x53 0x08 0x42" ] || no "this is not the OV08B10 sensor"
[ "$(r 0100)" = "0x00" ] || no "the sensor is already running"
echo READY
n=0
until [ "$(r 0100)" = "0x01" ]; do                  # 0x0100 = 1: the exposure has begun
  n=$((n+1)); [ $n -gt 200 ] && no "no exposure seen in 20 s"
  sleep 0.1
done
sleep 0.15
[ "$(r 380c 2)" = "0xff 0xfe" ] || no "the sensor is not in its long-exposure mode"
[ "$(r 0328)" = "0x05" ] || no "the clock is not at its normal value"
[ "$(r 0100)" = "0x01" ] || no "the exposure ended at once"
undo() {
  trap '' INT TERM HUP
  w 0100 00; w 0328 05; back=$(r 0328); w 0100 01
  [ "$back" = "0x05" ] && echo "BAD: $1; normal value written back" || echo "BAD: $1; the normal value did NOT go back, restart the telescope"
  exit 1
}
trap 'undo interrupted' INT TERM HUP                # from here on the sensor is touched
w 0100 00 || undo "a write failed"
w 0328 "$new" || undo "a write failed"
[ "$(r 0328)" = "0x$new" ] || undo "the sensor did not take the value"
w 0100 01 || undo "a write failed"
trap - INT TERM HUP
echo "OK 0x0328: 05 to $new"
```

The sensor is at address `0x36` on I2C bus 5. The account of the connection may use that bus.

## Use it

You need Python 3.8 or newer, a computer in the same network, and the official Seestar app: installed on a Mac, or its Android file. The sign-in key is read from **your** app. No key is in this repository.

```
python3 seelongerstar.py 300
python3 seelongerstar.py 300 --count 5 --gain 100 --host 192.168.1.50
python3 seelongerstar.py 180 --app Seestar.apk
```

Close the Seestar app first. The telescope has to be tracking in EQ mode on your target; set that up in the app before.

| File | What it is |
|---|---|
| `seelongerstar.py` | takes the frames and puts exposure, gain and page back |
| `slow_clock.sh` | runs on the telescope for one exposure |
| `seestar_link.py` | the signed-in connection; by itself it shows or switches ZWO's hidden 90 and 120 s |

## For your AI

Point it at this page. What it must keep:

- Check model, firmware and chip id first, and refuse everything else. Other Seestars and other firmware have other sensors, other limits, or both.
- Use only the three values in the table. We tried no others for long frames.
- Start it through `seelongerstar.py`: the shell script alone checks neither the model nor the firmware.
- When a check fails before the first write, write nothing at all. Write `05` back only after your own write, and read it to be sure.
- One exposure at a time. The value has to be set again for each one.
- Put the exposure, the gain and the page back at the end, also after an error.
