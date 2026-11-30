#!/usr/bin/env python3
"""Capture the M7 USB ACM console and parse its benchmark ready marker."""

import argparse
import errno
import glob
import json
import os
import pathlib
import select
import signal
import subprocess
import sys
import termios
import time
import uuid


class _CloseTimeout(Exception):
    pass


def _tty_properties(tty):
    result = subprocess.run(
        ["udevadm", "info", "--query=property", "--name", tty],
        text=True,
        capture_output=True,
        timeout=2,
        check=False,
    )
    if result.returncode:
        return {}
    return dict(
        line.split("=", 1)
        for line in result.stdout.splitlines()
        if "=" in line
    )


def find_m7_tty(timeout=30.0):
    """Find the M7 by its gadget identity, never by ttyACM number or mtime."""
    deadline = time.monotonic() + timeout
    while True:
        matches = []
        for tty in sorted(glob.glob("/dev/ttyACM*")):
            props = _tty_properties(tty)
            if (
                props.get("ID_MODEL") == "Gadget_Serial_v2.4"
                and "_with_ci_hdrc_msm_" in props.get("ID_SERIAL", "")
            ):
                matches.append(tty)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise RuntimeError(f"ambiguous M7 ACM devices: {', '.join(matches)}")
        if time.monotonic() >= deadline:
            raise RuntimeError("no M7 ACM device found")
        time.sleep(min(0.2, max(0, deadline - time.monotonic())))


def write_all(fd, data):
    """Write a complete command, retrying a nonblocking tty's EAGAIN."""
    view = memoryview(data)
    while view:
        try:
            written = os.write(fd, view)
        except BlockingIOError:
            select.select([], [fd], [], 0.2)
            continue
        if written <= 0:
            raise OSError(errno.EIO, "short tty write")
        view = view[written:]


def verify_m7_identity(fd, timeout=5.0):
    """Refuse shell commands unless the open tty identifies as the M7."""
    marker = f"M7IDENT{uuid.uuid4().hex[:8]}".encode()
    write_all(
        fd,
        f"echo {marker}BEGIN; cat /proc/device-tree/model; echo {marker}END\n".encode(),
    )
    sink = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        readable, _, _ = select.select([fd], [], [], 0.2)
        if not readable:
            continue
        chunk = os.read(fd, 65536)
        if not chunk:
            return False
        sink.extend(chunk)
        begin = sink.find(marker + b"BEGIN")
        end = sink.find(marker + b"END")
        if begin >= 0 and end > begin:
            return b"HTC One M7 (m7ul)" in sink[begin:end]
    return False


# BusyBox ash truncates a serial input line at roughly 1 KiB on the M7. Keep
# every probe command independently executable instead of building one long
# shell line that the console silently cuts in half.
HOST_PROBE_COMMANDS = (
    b"echo M7_HOST_PROBE_BEGIN",
    b"echo M7_KERNEL=$(uname -r)",
    b"echo M7_CMDLINE=$(cat /proc/cmdline)",
    b"echo M7_DT_MODEL=$(cat /proc/device-tree/model)",
    b"echo M7_DT_COMPATIBLE=$(tr '\\0' ' ' < /proc/device-tree/compatible)",
    b"echo M7_UPTIME=$(cut -d' ' -f1 /proc/uptime)",
    b"test -e /dev/fb0 && echo M7_DISPLAY_PRESENT=yes || echo M7_DISPLAY_PRESENT=no",
    b"test -e /m7-autoload-display && echo M7_DISPLAY_AUTOLOAD=yes || echo M7_DISPLAY_AUTOLOAD=no",
    b"echo M7_FB_SIZE=$(cat /sys/class/graphics/fb0/virtual_size 2>/dev/null)",
    b"echo M7_UDC=$(ls /sys/class/udc | head -n1)",
    b"echo M7_UDC_STATE=$(cat /sys/class/udc/*/state 2>/dev/null)",
    b"grep -q mmcblk /proc/partitions && echo M7_EMMC_PRESENT=yes || echo M7_EMMC_PRESENT=no",
    b"ls /sys/bus/i2c/devices/*-0020 >/dev/null 2>&1 && echo M7_TOUCH_PRESENT=yes || echo M7_TOUCH_PRESENT=no",
    b"echo M7_TOUCH_DRIVER=$(cat /sys/bus/i2c/devices/*-0020/uevent 2>/dev/null | grep '^DRIVER=' | cut -d= -f2)",
    b"echo M7_INPUT_DEVICES=$(ls /sys/class/input 2>/dev/null | tr '\\n' ' ')",
    b"echo M7_INPUT_NAMES=$(grep '^N: Name=' /proc/bus/input/devices 2>/dev/null | tr '\\n' ' ')",
    b"test -d /sys/class/net/wlan0 && echo M7_WLAN_PRESENT=yes || echo M7_WLAN_PRESENT=no",
    b"echo M7_WLAN_STATE=$(cat /sys/class/net/wlan0/operstate 2>/dev/null)",
    b"test -d /sys/bus/amba/devices/12180000.mmc && echo M7_SDCC3_PRESENT=yes || echo M7_SDCC3_PRESENT=no",
    b"echo M7_SDCC3_DRIVER=$(cat /sys/bus/amba/devices/12180000.mmc/uevent 2>/dev/null | grep '^DRIVER=' | cut -d= -f2)",
    b"echo M7_MMC_HOSTS=$(ls /sys/class/mmc_host 2>/dev/null | tr '\\n' ' ')",
    b"mount -t debugfs none /sys/kernel/debug 2>/dev/null",
    b"echo M7_DEFERRED=$(grep -E '12180000|wlan|mmc' /sys/kernel/debug/devices_deferred 2>/dev/null | tr '\\n' ' ')",
    b"echo M7_HOST_PROBE_END",
)
WLAN_DIAGNOSTIC_COMMANDS = (
    b"echo M7_WLAN_DIAG_BEGIN",
    b"grep -E 'gpiochip|gpio38' /sys/kernel/debug/gpio",
    b"cat /sys/kernel/debug/pinctrl/*/pins",
    b"grep -E 'ssbi|pm8xxx|brcmf| 57:' /proc/interrupts",
    b"ls -l /sys/kernel/debug/irq/irqs/57 2>/dev/null",
    b"echo M7_WLAN_DIAG_END",
)
DMESG_COMMAND = b"echo M7_DMESG_BEGIN; dmesg; echo M7_DMESG_END\n"


def host_probe_commands(wlan_diagnostics=False):
    """Insert optional read-only WLAN diagnostics before the probe terminator."""
    if not wlan_diagnostics:
        return HOST_PROBE_COMMANDS
    return (
        *HOST_PROBE_COMMANDS[:-1],
        *WLAN_DIAGNOSTIC_COMMANDS,
        HOST_PROBE_COMMANDS[-1],
    )


def host_probe_satisfied(ready, probe_source, probe, require_wlan, require_display=False):
    """Return whether the live probe meets this run's acceptance criteria."""
    if not (ready and probe_source == "host"):
        return False
    if require_wlan and probe.get("M7_WLAN_PRESENT") != "yes":
        return False
    return not require_display or probe.get("M7_DISPLAY_PRESENT") == "yes"


def close_tty(fd, timeout):
    """Close a CDC ACM descriptor without waiting indefinitely for USB drain."""
    if timeout <= 0:
        raise ValueError("close timeout must be positive")

    def interrupt_close(signum, frame):
        raise _CloseTimeout

    previous_handler = signal.signal(signal.SIGALRM, interrupt_close)
    previous_timer = signal.getitimer(signal.ITIMER_REAL)
    started = time.monotonic()
    signal.setitimer(signal.ITIMER_REAL, timeout)
    try:
        os.close(fd)
    except _CloseTimeout:
        return False
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        if previous_timer[0] > 0:
            remaining = max(0, previous_timer[0] - (time.monotonic() - started))
            signal.setitimer(signal.ITIMER_REAL, remaining, previous_timer[1])
    return True


def output_line(line):
    """Strip BusyBox prompts that share a line with command output."""
    line = line.strip()
    while line.startswith(b"/ #"):
        line = line[3:].lstrip()
    return line


def complete_block(data, begin, end):
    """Return the last block delimited by output lines, ignoring shell prompts."""
    lines = [output_line(line) for line in data.splitlines()]
    block = None
    for index, line in enumerate(lines):
        if line != begin:
            continue
        for end_index in range(index + 1, len(lines)):
            if lines[end_index] == end:
                block = b"\n".join(lines[index + 1 : end_index])
                break
    return block


def has_complete_dmesg(data):
    """Return whether one complete delimited kernel-log block was captured."""
    return complete_block(data, b"M7_DMESG_BEGIN", b"M7_DMESG_END") is not None


def shell_ready(data):
    """Return whether init finished or the interactive shell published a prompt."""
    if complete_block(data, b"M7_READY_BEGIN", b"M7_READY_END") is not None:
        return True
    return b"/ #" in data[-512:]


def parse_probe(data):
    """Prefer the live host probe over the earlier initramfs snapshot."""
    probe = {}
    ready = False
    source = None
    for name, begin, end in (
        ("host", b"M7_HOST_PROBE_BEGIN", b"M7_HOST_PROBE_END"),
        ("initramfs", b"M7_READY_BEGIN", b"M7_READY_END"),
    ):
        block = complete_block(data, begin, end)
        if block is None:
            continue
        for line in block.decode("utf-8", "replace").splitlines():
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key.startswith("M7_"):
                probe[key] = value.strip()
        ready = True
        source = name
        break
    diagnostics = complete_block(data, b"M7_WLAN_DIAG_BEGIN", b"M7_WLAN_DIAG_END")
    if diagnostics is not None:
        probe["M7_WLAN_DIAGNOSTICS"] = diagnostics.decode("utf-8", "replace")
    return ready, probe, source


# EACCES: udev needs a moment to hand a fresh ttyACM node to the dialout group.
TRANSIENT_TTY_ERRNOS = {
    errno.EACCES,
    errno.EAGAIN,
    errno.EBUSY,
    errno.EIO,
    errno.ENODEV,
    errno.ENOENT,
    errno.ENXIO,
}


def transient_tty_error(error):
    """Return whether an ACM operation can succeed after USB re-enumeration."""
    if isinstance(error, termios.error):
        return bool(error.args) and error.args[0] in TRANSIENT_TTY_ERRNOS
    return isinstance(error, OSError) and error.errno in TRANSIENT_TTY_ERRNOS


def configure_tty(fd):
    """Apply raw 115200 settings, returning False for a disconnected ACM."""
    try:
        attrs = termios.tcgetattr(fd)
        desired = attrs.copy()
        desired[6] = attrs[6].copy()
        desired[0] = 0
        desired[1] = 0
        desired[2] = (
            attrs[2] & ~(termios.CSIZE | termios.PARENB | termios.CSTOPB | termios.CRTSCTS)
        ) | termios.CS8 | termios.CREAD | termios.CLOCAL
        desired[3] = attrs[3] & ~(termios.ECHO | termios.ICANON | termios.IEXTEN)
        desired[4] = termios.B115200
        desired[5] = termios.B115200
        desired[6][termios.VMIN] = 0
        desired[6][termios.VTIME] = 0
        if attrs != desired:
            termios.tcsetattr(fd, termios.TCSANOW, desired)
    except (OSError, termios.error) as error:
        if transient_tty_error(error):
            return False
        raise
    return True


def capture_console(
    tty,
    log,
    duration,
    require_wlan=False,
    require_display=False,
    wlan_diagnostics=False,
    close_timeout=1.0,
):
    """Capture across stale ACM nodes and USB reconnects until the deadline."""
    if duration <= 0:
        raise ValueError("duration must be positive")

    data = bytearray()
    bytes_captured = 0
    probe = {}
    ready = False
    probe_source = None
    started = time.monotonic()
    deadline = started + duration
    next_probe = None
    dmesg_requested = False
    fd = None
    configured = False
    log_path = pathlib.Path(log)
    probe_command = b"\n".join(host_probe_commands(wlan_diagnostics)) + b"\n"

    def disconnect():
        nonlocal fd, configured, next_probe, dmesg_requested
        nonlocal ready, probe, probe_source

        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        fd = None
        configured = False
        next_probe = None
        dmesg_requested = False
        ready = False
        probe = {}
        probe_source = None
        data.clear()

    with log_path.open("wb", buffering=0) as output:
        while time.monotonic() < deadline:
            if fd is None:
                try:
                    fd = os.open(tty, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
                except OSError as error:
                    if not transient_tty_error(error):
                        raise
                    remaining = max(0, deadline - time.monotonic())
                    time.sleep(min(0.1, remaining))
                    continue
                configured = False

            if not configured:
                if not configure_tty(fd):
                    disconnect()
                    continue
                configured = True
                # A previous monitor may have left cat /proc/kmsg in the
                # foreground. ISIG stays enabled so Ctrl-C interrupts it.
                try:
                    write_all(fd, b"\x03\n")
                except OSError as error:
                    if not transient_tty_error(error):
                        raise
                    disconnect()
                    continue

            now = time.monotonic()
            if next_probe is None and shell_ready(data):
                next_probe = now + 0.1
            if (
                next_probe is not None
                and not host_probe_satisfied(
                    ready, probe_source, probe, require_wlan, require_display,
                )
                and now >= next_probe
            ):
                try:
                    write_all(fd, probe_command)
                except OSError as error:
                    if not transient_tty_error(error):
                        raise
                    disconnect()
                    continue
                next_probe = now + 2

            if (
                fd is not None
                and not dmesg_requested
                and shell_ready(data)
                and time.monotonic() >= deadline - min(2.0, duration / 2)
            ):
                try:
                    os.write(fd, DMESG_COMMAND)
                except OSError as error:
                    if not transient_tty_error(error):
                        raise
                    disconnect()
                    continue
                dmesg_requested = True
                deadline = time.monotonic() + 5

            remaining = max(0, deadline - time.monotonic())
            try:
                readable, _, _ = select.select([fd], [], [], min(0.2, remaining))
            except InterruptedError:
                continue
            except OSError as error:
                if not transient_tty_error(error):
                    raise
                disconnect()
                continue
            if not readable:
                continue
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                continue
            except OSError as error:
                if not transient_tty_error(error):
                    raise
                disconnect()
                continue
            if not chunk:
                disconnect()
                continue
            data.extend(chunk)
            bytes_captured += len(chunk)
            output.write(chunk)

            ready, probe, probe_source = parse_probe(data)
            if (
                probe_source == "host"
                and not dmesg_requested
                and host_probe_satisfied(
                    ready, probe_source, probe, require_wlan, require_display,
                )
            ):
                try:
                    os.write(fd, DMESG_COMMAND)
                except OSError as error:
                    if not transient_tty_error(error):
                        raise
                    disconnect()
                    continue
                dmesg_requested = True

    if fd is not None:
        try:
            termios.tcflush(fd, termios.TCOFLUSH)
        except OSError:
            pass
        closed = close_tty(fd, close_timeout)
        if not closed:
            print(
                "warning: ACM close timed out; releasing the descriptor on exit",
                file=sys.stderr,
            )
    else:
        closed = True

    wlan_ready = probe.get("M7_WLAN_PRESENT") == "yes"
    display_ready = probe.get("M7_DISPLAY_PRESENT") == "yes"
    return {
        "ready": ready,
        "probe_source": probe_source,
        "wlan_ready": wlan_ready,
        "display_ready": display_ready,
        "probe": probe,
        "bytes": bytes_captured,
        "dmesg_captured": has_complete_dmesg(data),
        "tty_closed": closed,
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tty")
    parser.add_argument("log")
    parser.add_argument("--duration", type=float, default=30)
    parser.add_argument(
        "--require-wlan",
        action="store_true",
        help="fail unless the live probe reports wlan0",
    )
    parser.add_argument(
        "--require-display",
        action="store_true",
        help="fail unless the live probe reports /dev/fb0",
    )
    parser.add_argument(
        "--wlan-diagnostics",
        action="store_true",
        help="append read-only GPIO, pinctrl and IRQ diagnostics",
    )
    parser.add_argument(
        "--close-timeout",
        type=float,
        default=1.0,
        help="maximum seconds to wait for the final ACM close",
    )
    args = parser.parse_args()

    result = capture_console(
        args.tty,
        args.log,
        args.duration,
        require_wlan=args.require_wlan,
        require_display=args.require_display,
        wlan_diagnostics=args.wlan_diagnostics,
        close_timeout=args.close_timeout,
    )
    wlan_ready = result["wlan_ready"]
    display_ready = result["display_ready"]
    ready = result["ready"]
    probe_source = result["probe_source"]
    pathlib.Path(args.log + ".json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    if args.require_wlan and not (
        ready and probe_source == "host" and wlan_ready
    ):
        return 1
    if args.require_display and not (
        ready and probe_source == "host" and display_ready
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
