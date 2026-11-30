#!/usr/bin/env python3
"""Prove that the unfs3 export answers MNT, LOOKUP and READ for the M7 root.

Runs on the workstation before a flash, so a broken export costs no boot cycle.

Usage: check.py [host] [mount-port] [nfs-port] [export] [file]
"""

import socket
import struct
import sys

HOST = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
MOUNT_PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 20048
NFS_PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 20490
EXPORT = sys.argv[4] if len(sys.argv) > 4 else "/export"
SAMPLE = sys.argv[5] if len(sys.argv) > 5 else "etc/debian_version"

MOUNT_PROG, MOUNT_VERS = 100005, 3
NFS_PROG, NFS_VERS = 100003, 3
NFS3_OK = 0
NF3REG, NF3DIR = 1, 2


def pad(data):
    return data + b"\0" * ((4 - len(data) % 4) % 4)


def string(text):
    raw = text.encode() if isinstance(text, str) else text
    return struct.pack(">I", len(raw)) + pad(raw)


def fhandle(raw):
    return struct.pack(">I", len(raw)) + pad(raw)


class Rpc:
    def __init__(self, port):
        self.sock = socket.create_connection((HOST, port), timeout=10)
        self.xid = 0

    def call(self, prog, vers, proc, args=b""):
        self.xid += 1
        body = (
            struct.pack(">IIIIII", self.xid, 0, 2, prog, vers, proc)
            + struct.pack(">II", 0, 0)  # null credentials
            + struct.pack(">II", 0, 0)  # null verifier
            + args
        )
        self.sock.sendall(struct.pack(">I", 0x80000000 | len(body)) + body)
        head = self.sock.recv(4)
        if len(head) < 4:
            raise SystemExit("check: short record mark")
        (mark,) = struct.unpack(">I", head)
        need = mark & 0x7FFFFFFF
        buf = b""
        while len(buf) < need:
            chunk = self.sock.recv(need - len(buf))
            if not chunk:
                raise SystemExit("check: short RPC reply")
            buf += chunk
        xid, mtype, replystat = struct.unpack(">III", buf[:12])
        if xid != self.xid or mtype != 1:
            raise SystemExit(f"check: bad reply xid={xid} type={mtype}")
        if replystat != 0:
            raise SystemExit(f"check: RPC rejected, stat={replystat}")
        off = 12
        _flavor, verf_len = struct.unpack(">II", buf[off:off + 8])
        off += 8 + verf_len
        (accept,) = struct.unpack(">I", buf[off:off + 4])
        off += 4
        if accept != 0:
            raise SystemExit(f"check: RPC accept_stat={accept}")
        return buf[off:]


def lookup(nfs, parent, name):
    reply = nfs.call(NFS_PROG, NFS_VERS, 3, fhandle(parent) + string(name))
    (status,) = struct.unpack(">I", reply[:4])
    if status != NFS3_OK:
        raise SystemExit(f"check: LOOKUP({name}) failed, status={status}")
    (length,) = struct.unpack(">I", reply[4:8])
    return reply[8:8 + length]


def getattr_type(nfs, handle):
    reply = nfs.call(NFS_PROG, NFS_VERS, 1, fhandle(handle))
    (status,) = struct.unpack(">I", reply[:4])
    if status != NFS3_OK:
        raise SystemExit(f"check: GETATTR failed, status={status}")
    (file_type,) = struct.unpack(">I", reply[4:8])
    return file_type


def main():
    mount = Rpc(MOUNT_PORT)
    mount.call(MOUNT_PROG, MOUNT_VERS, 0)
    reply = mount.call(MOUNT_PROG, MOUNT_VERS, 1, string(EXPORT))
    (status,) = struct.unpack(">I", reply[:4])
    if status != 0:
        raise SystemExit(
            f"check: MNT {EXPORT} failed, status={status} "
            "(13 = ACCESS: check the insecure export option)"
        )
    (length,) = struct.unpack(">I", reply[4:8])
    root = reply[8:8 + length]
    print(f"mnt={EXPORT} fhandle={length}B")

    nfs = Rpc(NFS_PORT)
    nfs.call(NFS_PROG, NFS_VERS, 0)
    ftype = getattr_type(nfs, root)
    if ftype != NF3DIR:
        raise SystemExit(f"check: export root is not a directory (type={ftype})")
    print("getattr_root=dir")

    current = root
    for part in SAMPLE.split("/"):
        current = lookup(nfs, current, part)
    if getattr_type(nfs, current) != NF3REG:
        raise SystemExit(f"check: {SAMPLE} is not a regular file")
    print(f"lookup={SAMPLE}")

    reply = nfs.call(NFS_PROG, NFS_VERS, 6, fhandle(current) + struct.pack(">QI", 0, 512))
    (status,) = struct.unpack(">I", reply[:4])
    if status != NFS3_OK:
        raise SystemExit(f"check: READ({SAMPLE}) failed, status={status}")
    off = 4
    (attr_present,) = struct.unpack(">I", reply[off:off + 4])
    off += 4
    if attr_present:
        off += 84  # fattr3
    (count, _eof) = struct.unpack(">II", reply[off:off + 8])
    off += 8
    (data_len,) = struct.unpack(">I", reply[off:off + 4])
    off += 4
    if count == 0 or data_len != count:
        raise SystemExit(f"check: READ({SAMPLE}) returned no data (count={count})")
    print(f"read={SAMPLE} bytes={count} head={reply[off:off + count]!r}")
    print("netroot-export-ok")


main()
