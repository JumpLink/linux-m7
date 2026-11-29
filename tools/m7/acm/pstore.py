#!/usr/bin/env python3
"""Upload the fixed M7 RAM reader and capture Pstore over the ACM console."""

import base64
import hashlib
import os
import pathlib
import re
import select
import sys
import time

sys.path.insert(0, "/home/jumplink/Projekte/linux-m7/tools/m7")
from capture_serial import close_tty, complete_block, configure_tty  # noqa: E402

READER = pathlib.Path("/tmp/m7-build-probe123/readmem")
EXPECTED_SIZE = 0x100000
BASE64_LINE = re.compile(rb"[A-Za-z0-9+/]+={0,2}\Z")


def output_lines(data):
    lines = []
    for raw in data.splitlines():
        line = raw.strip()
        while line.startswith(b"/ #"):
            line = line[3:].lstrip()
        lines.append(line)
    return lines


def wait_for_line(fd, data, marker, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if marker in output_lines(data):
            return marker
        remaining = deadline - time.monotonic()
        readable, _, _ = select.select([fd], [], [], min(0.2, remaining))
        if not readable:
            continue
        chunk = os.read(fd, 65536)
        if not chunk:
            raise RuntimeError("ACM disconnected")
        data.extend(chunk)
    raise TimeoutError(f"missing marker {marker!r}")


def main():
    tty, log_path, output_dir = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
    output_dir.mkdir(parents=True, exist_ok=True)
    raw_log = log_path.open("wb", buffering=0)
    fd = os.open(tty, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    if not configure_tty(fd):
        close_tty(fd, 1.0)
        raise SystemExit("stale ACM node")

    data = bytearray()
    try:
        os.write(fd, b"\x03\n")
        time.sleep(0.2)
        encoded = base64.b64encode(READER.read_bytes())
        payload = b"\n".join(encoded[i:i + 76] for i in range(0, len(encoded), 76))
        command = (
            b"rm -f /tmp/m7-readmem /tmp/m7-readmem.b64 /tmp/m7-pstore.bin\n"
            b"base64 -d > /tmp/m7-readmem <<'M7_READMEM_EOF'\n"
            + payload
            + b"\nM7_READMEM_EOF\n"
            b"chmod 755 /tmp/m7-readmem\n"
            b"echo M7_UPLOAD_DONE rc=$?\n"
        )
        os.write(fd, command)
        wait_for_line(fd, data, b"M7_UPLOAD_DONE rc=0", 15)

        command = (
            b"echo M7_PSTORE_BEGIN\n"
            b"/tmp/m7-readmem > /tmp/m7-pstore.bin\n"
            b"rc=$?\n"
            b"wc -c < /tmp/m7-pstore.bin\n"
            b"sha256sum /tmp/m7-pstore.bin\n"
            b"base64 /tmp/m7-pstore.bin\n"
            b"echo M7_PSTORE_END rc=$rc\n"
        )
        os.write(fd, command)
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            if b"M7_PSTORE_END rc=0" in output_lines(data):
                break
            remaining = deadline - time.monotonic()
            readable, _, _ = select.select([fd], [], [], min(0.2, remaining))
            if not readable:
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                raise RuntimeError("ACM disconnected during Pstore read")
            data.extend(chunk)
            raw_log.write(chunk)
        else:
            raise TimeoutError("Pstore transfer did not finish")

        block = complete_block(data, b"M7_PSTORE_BEGIN", b"M7_PSTORE_END rc=0")
        if block is None:
            raise RuntimeError("no complete Pstore block")
        lines = [line.strip() for line in block.splitlines()]
        size_line = next((line for line in lines if line.isdigit()), None)
        if size_line is None or int(size_line) != EXPECTED_SIZE:
            raise RuntimeError(f"unexpected device size: {size_line!r}")
        sha_line = next((line for line in lines if re.fullmatch(rb"[0-9a-f]{64}  /tmp/m7-pstore.bin", line)), None)
        if sha_line is None:
            raise RuntimeError("missing device SHA-256")
        device_sha = sha_line.split()[0].decode()

        encoded_lines = [line for line in lines if len(line) % 4 == 0 and BASE64_LINE.fullmatch(line)]
        encoded_data = b"".join(encoded_lines)
        expected_encoded = 4 * ((EXPECTED_SIZE + 2) // 3)
        if len(encoded_data) < expected_encoded:
            raise RuntimeError(f"short base64 payload: {len(encoded_data)} of {expected_encoded}")
        dump = base64.b64decode(encoded_data[:expected_encoded], validate=True)
        if len(dump) != EXPECTED_SIZE:
            raise RuntimeError(f"short decoded dump: {len(dump)}")
        host_sha = hashlib.sha256(dump).hexdigest()
        if host_sha != device_sha:
            raise RuntimeError(f"SHA-256 mismatch: device={device_sha} host={host_sha}")

        dump_path = output_dir / "pstore.bin"
        dump_path.write_bytes(dump)
        (output_dir / "pstore.sha256").write_text(f"{host_sha}  pstore.bin\n")
        print(f"pstore_size={len(dump)}")
        print(f"pstore_sha256={host_sha}")
        print(f"serial_log={log_path}")
        print(f"output={output_dir}")
    finally:
        raw_log.close()
        close_tty(fd, 1.0)


if __name__ == "__main__":
    main()
