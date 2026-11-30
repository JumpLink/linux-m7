#!/usr/bin/env python3
"""Tiny ACM shell helper: python3 m7-ser.py [--tty T] [--timeout S] 'command'"""
import os, pathlib, select, sys, time, uuid
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from capture_serial import close_tty, configure_tty, find_m7_tty, verify_m7_identity, write_all  # noqa: E402


def open_tty(tty):
    for _ in range(100):
        try:
            fd = os.open(tty, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            break
        except OSError:
            time.sleep(0.2)
    else:
        raise SystemExit("cannot open tty")
    if not configure_tty(fd):
        raise SystemExit("stale tty")
    return fd


def read_until(fd, marker, timeout, sink):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if marker in sink:
            return True
        r, _, _ = select.select([fd], [], [], 0.2)
        if r:
            c = os.read(fd, 65536)
            if not c:
                raise SystemExit("ACM disconnected")
            sink.extend(c)
    return False


def run(fd, cmd, timeout=30):
    tag = uuid.uuid4().hex[:8]
    done = f"M7DONE{tag}".encode()
    sink = bytearray()
    write_all(fd, f"{cmd}\necho M7DONE{tag}:$?\n".encode())
    ok = read_until(fd, done + b":", timeout, sink)
    # wait for rc digits and newline
    read_until(fd, b"\r\n", 2, bytearray(sink[sink.rfind(done):]) if ok else bytearray())
    text = sink.decode("utf-8", "replace")
    return ok, text


if __name__ == "__main__":
    args = sys.argv[1:]
    tty, timeout = os.environ.get("M7_TTY") or find_m7_tty(), 30
    while args and args[0].startswith("--"):
        k = args.pop(0)
        v = args.pop(0)
        if k == "--tty":
            tty = v
        elif k == "--timeout":
            timeout = float(v)
    fd = open_tty(tty)
    try:
        os.write(fd, b"\x03\n")
        time.sleep(0.3)
        while select.select([fd], [], [], 0.2)[0]:
            os.read(fd, 65536)
        if not verify_m7_identity(fd):
            raise SystemExit("refusing: tty is not the HTC One M7")
        ok, text = run(fd, args[0], timeout)
        print(text)
        print("OK" if ok else "TIMEOUT")
    finally:
        close_tty(fd, 1.0)
