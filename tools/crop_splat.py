#!/usr/bin/env python3
"""Tidy a phone splat (.spz) before it goes on Explore: cut the strays, keep the subject.

  python3 tools/crop_splat.py IN.spz OUT.spz [--keep 96] [--max-size 0.35] [--min-alpha 0.06]

A capture straight out of Scaniverse carries sky, far ground and huge soft blobs around the
subject. On Explore, where one piece sits alone on the stage, those blobs cover the label and
the buttons. This keeps the points inside the middle --keep percent along each axis, and drops
any point larger than --max-size metres or fainter than --min-alpha. Colour and the
view-dependent shading are kept as they were. The original file is never changed: keep it, the
cut can always be made again with other numbers.
"""
import argparse, gzip, struct, sys

import numpy as np

SH_DIM = {0: 0, 1: 3, 2: 8, 3: 15}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("--keep", type=float, default=96.0)
    ap.add_argument("--max-size", type=float, default=0.35)
    ap.add_argument("--min-alpha", type=float, default=0.06)
    a = ap.parse_args()

    raw = gzip.open(a.src).read()
    magic, ver, n, sh, frac, flags, _ = struct.unpack("<IIIBBBB", raw[:16])
    if magic != 0x5053474E or ver != 2:
        sys.exit(f"not a version 2 .spz (magic {magic:#x}, version {ver}); export it again from Scaniverse")
    widths = [9, 1, 3, 3, 3, SH_DIM[sh] * 3]            # bytes per point: place, alpha, colour, size, turn, shading
    if len(raw) != 16 + n * sum(widths):
        sys.exit("file length does not match its header")
    parts, o = [], 16
    for w in widths:
        parts.append(np.frombuffer(raw, np.uint8, n * w, o).reshape(n, w) if w else None)
        o += n * w

    p = parts[0].reshape(n, 3, 3).astype(np.int32)
    xyz = p[:, :, 0] | (p[:, :, 1] << 8) | (p[:, :, 2] << 16)
    xyz = np.where(xyz & 0x800000, xyz - 0x1000000, xyz) / float(1 << frac)
    alpha = parts[1][:, 0] / 255.0
    size = np.exp(parts[3].max(axis=1) / 16.0 - 10.0)

    ok = (alpha >= a.min_alpha) & (size <= a.max_size)
    edge = (100.0 - a.keep) / 2.0
    lo, hi = np.percentile(xyz[ok], edge, axis=0), np.percentile(xyz[ok], 100.0 - edge, axis=0)
    ok &= ((xyz >= lo) & (xyz <= hi)).all(axis=1)

    m = int(ok.sum())
    head = struct.pack("<IIIBBBB", magic, ver, m, sh, frac, flags, 0)
    body = b"".join(x[ok].tobytes() for x in parts if x is not None)
    with open(a.dst, "wb") as f:
        f.write(gzip.compress(head + body, 9))
    import os
    print(f"{n} points -> {m}; box {np.round(hi - lo, 2)} m; {os.path.getsize(a.dst) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
