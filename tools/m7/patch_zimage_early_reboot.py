#!/usr/bin/env python3
"""Set an HTC restart reason before the ARM zImage decompressor starts."""

import argparse
import pathlib
import struct
import sys

NOP = 0xE1A00000
ORIGINAL = struct.pack("<8I", *([NOP] * 8))
RECOVERY = 0x77665502
REBOOT = 0x77665501
MAGICS = {"recovery": RECOVERY, "reboot": REBOOT}


def patched_prologue(magic):
    """Store `magic` at IMEM 0x2a03ff00, HTC's restart reason word."""
    movw = 0xE3003000 | ((magic & 0xF000) << 4) | (magic & 0xFFF)
    movt = 0xE3403000 | (((magic >> 16) & 0xF000) << 4) | ((magic >> 16) & 0xFFF)
    return struct.pack(
        "<8I",
        0xE30F0F00,  # movw r0, #0xff00
        0xE3420A03,  # movt r0, #0x2a03 -> 0x2a03ff00
        movw,
        movt,
        0xE5803000,  # str r3, [r0]
        0xF57FF04F,  # dsb sy
        NOP,
        NOP,
    )


PATCHED = patched_prologue(RECOVERY)
KNOWN_PATCHED = tuple(patched_prologue(magic) for magic in MAGICS.values())
LEGACY_PATCHED = struct.pack(
    "<8I",
    0xE30F065C,  # wrong IMEM offset used by the first diagnostic build
    0xE3420A03,
    0xE3053502,
    0xE3473766,
    0xE5803000,
    0xF57FF04F,
    NOP,
    NOP,
)


def patch_zimage(path, magic=RECOVERY):
    path = pathlib.Path(path)
    data = path.read_bytes()
    if len(data) < 64:
        raise ValueError("zImage is too short")
    wanted = patched_prologue(magic)
    if data[:32] == wanted:
        return False
    if data[:32] not in (ORIGINAL, LEGACY_PATCHED, *KNOWN_PATCHED):
        raise ValueError("unexpected zImage entry prologue")
    path.write_bytes(wanted + data[32:])
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zimage", type=pathlib.Path)
    parser.add_argument("--forbid-patched", action="store_true")
    parser.add_argument("--magic", choices=sorted(MAGICS), default="recovery")
    args = parser.parse_args()
    try:
        if args.forbid_patched:
            if pathlib.Path(args.zimage).read_bytes()[:32] in (*KNOWN_PATCHED, LEGACY_PATCHED):
                parser.error("build directory contains an early-patched zImage; rebuild it")
            return 0
        changed = patch_zimage(args.zimage, MAGICS[args.magic])
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"early {args.magic} patch applied" if changed else f"early {args.magic} patch already present")
    return 0


if __name__ == "__main__":
    sys.exit(main())
