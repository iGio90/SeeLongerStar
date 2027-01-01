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
