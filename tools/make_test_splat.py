#!/usr/bin/env python3
"""Draw a small Gaussian splat of a painted jar, to check Explore's splat viewer without anyone's scan.

  python3 tools/make_test_splat.py            # writes media/splats/splat-test-jar.spz

The result is a real .spz (the format Scaniverse exports), about 60,000 points, with a few strays
far from the jar on purpose: a phone capture always has them, and the page must still frame the
subject. To see it on Explore, set "approved": true on splat-test-jar in ref/splats.json, build,
look, and set it back to false. It is a test piece and never goes live.
"""
import gzip, math, os, random, struct

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "media", "splats", "splat-test-jar.spz")
FRAC = 12                      # fixed-point bits after the point, as Scaniverse writes them


def radius(t):
    """Jar profile: t is height from 0 (foot) to 1 (lip)."""
    if t < 0.08:
        return 0.16 + t * 0.6
    if t < 0.7:
        return 0.21 + 0.24 * math.sin((t - 0.08) / 0.62 * math.pi) ** 0.8
    if t < 0.88:
        return 0.21 - (t - 0.7) * 0.5
    return 0.12 + (t - 0.88) * 0.7


def colour(t, a):
    clay = (0.71, 0.40, 0.25)
    if 0.42 < t < 0.47 or 0.60 < t < 0.63:
        return (0.16, 0.10, 0.08)                       # painted bands
    if 0.47 <= t <= 0.60 and int(a / (math.pi / 7)) % 2 == 0 and abs((t - 0.535)) < 0.05:
        return (0.93, 0.87, 0.74)                       # a row of pale lozenges
    k = 0.9 + 0.2 * random.random()
    return tuple(min(1.0, c * k) for c in clay)


def main():
    random.seed(7)
    pts = []                                            # x, y, z, alpha, r, g, b, scale
    for _ in range(56000):
        t, a = random.random(), random.random() * 2 * math.pi
        r = radius(t) + random.gauss(0, 0.002)
        pts.append((r * math.cos(a), t * 1.2, r * math.sin(a), 0.95, *colour(t, a), 0.011))
    for _ in range(4000):                               # the ground it stands on
        d, a = math.sqrt(random.random()) * 0.75, random.random() * 2 * math.pi
        g = 0.55 + 0.1 * random.random()
        pts.append((d * math.cos(a), 0.0, d * math.sin(a), 0.6 * (1 - d / 0.75) + 0.05, g, g * 0.9, g * 0.75, 0.02))
    for _ in range(300):                                # strays, far away
        pts.append((random.uniform(-9, 9), random.uniform(-2, 7), random.uniform(-9, 9), 0.3, 0.6, 0.6, 0.65, 0.05))

    n = len(pts)
    pos, alpha, col, scl, rot = bytearray(), bytearray(), bytearray(), bytearray(), bytearray()
    for x, y, z, al, r, g, b, s in pts:
        for v in (x, y, z):                             # .spz is y-up
            i = int(round(v * (1 << FRAC))) & 0xFFFFFF
            pos += bytes((i & 255, (i >> 8) & 255, (i >> 16) & 255))
        alpha.append(int(round(al * 255)))
        for c in (r, g, b):                             # stored as the base colour term, scaled
            dc = (c - 0.5) / 0.2820948
            col.append(max(0, min(255, int(round((dc * 0.15 + 0.5) * 255)))))
        scl += bytes([max(0, min(255, int(round((math.log(s) + 10) * 16))))] * 3)
        rot += bytes((128, 128, 128))                   # no turn: x, y, z of the quaternion at zero
    head = struct.pack("<IIIBBBB", 0x5053474E, 2, n, 0, FRAC, 0, 0)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "wb") as f:
        f.write(gzip.compress(head + bytes(pos) + bytes(alpha) + bytes(col) + bytes(scl) + bytes(rot)))
    print(f"wrote {OUT}: {n} points, {os.path.getsize(OUT) // 1024} KB")


if __name__ == "__main__":
    main()
