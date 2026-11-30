#!/bin/sh
DIR=$(cd "$(dirname "$0")" && pwd)
# Hardware-reset the phone back into the flashed image: stop the watchdog pet loop and wait for the bite.
tty=$(python3 "$DIR/find_tty.py" --timeout 180) || exit 1
export M7_TTY="$tty"
python3 "$DIR/ser.py" --timeout 10 'for d in /proc/[0-9]*; do p=${d#/proc/}; [ "$p" = 1 ] && continue; c=$(tr "\0" " " < $d/cmdline 2>/dev/null); [ "$c" = "/bin/busybox sh /init " ] && kill $p; done; echo pet-stopped' 2>&1 | tail -2
for i in $(seq 1 40); do python3 "$DIR/find_tty.py" --timeout 0 >/dev/null 2>&1 || break; sleep 3; done
for i in $(seq 1 60); do python3 "$DIR/find_tty.py" --timeout 1 >/dev/null 2>&1 && break; sleep 3; done
sleep 12
python3 "$DIR/find_tty.py" --timeout 5 || true
