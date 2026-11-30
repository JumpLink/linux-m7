#!/usr/bin/env python3
"""Upload a file to the M7 ACM shell: m7-put.py LOCAL REMOTE [--tty T]."""
import base64, hashlib, os, pathlib, select, sys, time, uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from capture_serial import close_tty, configure_tty, find_m7_tty, verify_m7_identity  # noqa: E402

CHUNK = 24576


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


def wait_for(fd, marker, timeout):
    sink = bytearray()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if marker in sink:
            return sink
        if select.select([fd], [], [], 0.2)[0]:
            c = os.read(fd, 65536)
            if not c:
                raise SystemExit("ACM disconnected")
            sink.extend(c)
    raise SystemExit(f"timeout waiting for {marker!r}: {bytes(sink[-200:])!r}")


def write_all(fd, data):
    view = memoryview(data)
    while view:
        try:
            n = os.write(fd, view)
            view = view[n:]
        except BlockingIOError:
            select.select([], [fd], [], 1)


def main():
    local, remote = sys.argv[1], sys.argv[2]
    tty = (
        sys.argv[4]
        if len(sys.argv) > 4 and sys.argv[3] == "--tty"
        else os.environ.get("M7_TTY") or find_m7_tty()
    )
    data = open(local, "rb").read()
    fd = open_tty(tty)
    try:
        write_all(fd, b"\x03\n")
        time.sleep(0.3)
        while select.select([fd], [], [], 0.2)[0]:
            os.read(fd, 65536)
        if not verify_m7_identity(fd):
            raise SystemExit("refusing: tty is not the HTC One M7")
        tag = uuid.uuid4().hex[:6]
        write_all(fd, f"stty -echo 2>/dev/null; rm -f {remote}; echo RDY{tag}\n".encode())
        wait_for(fd, f"RDY{tag}".encode() + b"\r\n", 10)
        start = time.monotonic()
        for i in range(0, len(data), CHUNK):
            b64 = base64.b64encode(data[i:i + CHUNK])
            body = b"\n".join(b64[j:j + 76] for j in range(0, len(b64), 76))
            write_all(fd, b"base64 -d >> " + remote.encode() + b" <<'M7EOF'\n" + body
                      + f"\nM7EOF\necho CK{tag}{i}\n".encode())
            wait_for(fd, f"CK{tag}{i}".encode() + b"\r\n", 30)
        write_all(fd, f"sha256sum {remote}; echo END{tag}\n".encode())
        out = wait_for(fd, f"END{tag}".encode() + b"\r\n", 30).decode("utf-8", "replace")
        want = hashlib.sha256(data).hexdigest()
        ok = want in out
        print(("OK " if ok else "MISMATCH ") + want, f"{len(data)} bytes in {time.monotonic()-start:.0f}s")
        write_all(fd, b"stty echo 2>/dev/null\n")
        sys.exit(0 if ok else 1)
    finally:
        close_tty(fd, 1.0)


main()
