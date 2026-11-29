#!/usr/bin/env python3
"""Leave Qualcomm 9008 download mode with a Sahara RESET. Writes nothing to flash.

usage: m7-sahara-reset.py /dev/bus/usb/BBB/DDD
"""
import ctypes
import fcntl
import os
import struct
import sys

USBDEVFS_CLAIMINTERFACE = 0x8004550F
USBDEVFS_BULK = 0xC0185502


class Bulk(ctypes.Structure):
    _fields_ = [("ep", ctypes.c_uint), ("len", ctypes.c_uint),
                ("timeout", ctypes.c_uint), ("data", ctypes.c_void_p)]


def bulk(fd, ep, data=None, size=0, timeout=3000):
    buf = ctypes.create_string_buffer(data if data is not None else size, size or len(data))
    req = Bulk(ep, len(buf), timeout, ctypes.cast(buf, ctypes.c_void_p))
    n = fcntl.ioctl(fd, USBDEVFS_BULK, req)
    return buf.raw[:n] if ep & 0x80 else n



def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return (~crc) & 0xFFFF


def frame(payload):
    body = payload + struct.pack("<H", crc16(payload))
    out = bytearray([0x7E])
    for b in body:
        out += bytes([0x7D, b ^ 0x20]) if b in (0x7E, 0x7D) else bytes([b])
    out.append(0x7E)
    return bytes(out)


fd = os.open(sys.argv[1], os.O_RDWR)
fcntl.ioctl(fd, USBDEVFS_CLAIMINTERFACE, ctypes.c_uint(0))
print("sent", bulk(fd, 0x01, frame(b"\x06")), "bytes (DMSS NOP)")
try:
    print("reply", bulk(fd, 0x81, size=0x200, timeout=3000).hex())
except OSError as error:
    print("no reply:", error)
if len(sys.argv) > 2 and sys.argv[2] == "reset":
    print("sent", bulk(fd, 0x01, frame(b"\x0a")), "bytes (DLOAD reset)")
    try:
        print("reply", bulk(fd, 0x81, size=0x200, timeout=3000).hex())
    except OSError as error:
        print("no reply:", error)
