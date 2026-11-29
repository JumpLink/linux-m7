#!/bin/sh
DIR=$(cd "$(dirname "$0")" && pwd)
# Hardware-reset the phone back into the flashed image: stop the watchdog pet loop and wait for the bite.
python3 "$DIR/ser.py" --timeout 10 'for d in /proc/[0-9]*; do p=${d#/proc/}; [ "$p" = 1 ] && continue; c=$(tr "\0" " " < $d/cmdline 2>/dev/null); [ "$c" = "/bin/busybox sh /init " ] && kill $p; done; echo pet-stopped' 2>&1 | tail -2
for i in $(seq 1 40); do sleep 3; lsusb | grep -qE '0525' || break; done
for i in $(seq 1 60); do sleep 3; lsusb | grep -qE '0525' && break; done
sleep 12; lsusb | grep -E '0525|05c6|0bb4'
