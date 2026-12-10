"""📷 QR codes as SVG (2.57) – for the 2FA setup (otpauth://…) without an extra package.

Byte mode, error correction level M, versions 1–10 (up to 213 bytes – an otpauth address needs about 120). The mask is chosen
with the penalty rules of ISO/IEC 18004, so any phone camera and authenticator app reads it. Checked in the tests by decoding.
"""
from __future__ import annotations

from typing import List, Optional

# version: (data codewords per block of group 1, blocks of group 1, of group 2 (one codeword more), EC codewords per block)
_BLOCKS = {1: (16, 1, 0, 10), 2: (28, 1, 0, 16), 3: (44, 1, 0, 26), 4: (32, 2, 0, 18), 5: (43, 2, 0, 24), 6: (27, 4, 0, 16),
           7: (31, 4, 0, 18), 8: (38, 2, 2, 22), 9: (36, 3, 2, 22), 10: (43, 4, 1, 26)}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46],
          10: [6, 28, 50]}

_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _mul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs(data: List[int], n: int) -> List[int]:
    gen = [1]
    for i in range(n):
        nxt = [0] * (len(gen) + 1)
        for j, g in enumerate(gen):
            nxt[j] ^= g
            nxt[j + 1] ^= _mul(g, _EXP[i])
        gen = nxt
    rem = list(data) + [0] * n
    for i in range(len(data)):
        c = rem[i]
        if c:
            for j in range(1, len(gen)):
                rem[i + j] ^= _mul(gen[j], c)
    return rem[len(data):]


def _bch(value: int, poly: int, bits: int) -> int:
    v = value << bits
    plen = poly.bit_length()
    while v.bit_length() >= plen:
        v ^= poly << (v.bit_length() - plen)
    return (value << bits) | v


def _capacity(ver: int) -> int:
    d, b1, b2, _ = _BLOCKS[ver]
    return d * b1 + (d + 1) * b2


def _codewords(data: bytes, ver: int) -> List[int]:
    bits: List[int] = []

    def put(v: int, n: int) -> None:
        bits.extend((v >> (n - 1 - i)) & 1 for i in range(n))
    put(0b0100, 4)
    put(len(data), 8 if ver < 10 else 16)
    for b in data:
        put(b, 8)
    cap = _capacity(ver) * 8
    put(0, min(4, cap - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    while len(words) < _capacity(ver):
        words.append(pad[(len(words) - len(bits) // 8) % 2])
    d, b1, b2, ec = _BLOCKS[ver]
    blocks, pos = [], 0
    for i in range(b1 + b2):
        n = d + (1 if i >= b1 else 0)
        blocks.append(words[pos:pos + n])
        pos += n
    ecs = [_rs(b, ec) for b in blocks]
    out = []
    for i in range(d + 1):
        out += [b[i] for b in blocks if i < len(b)]
    for i in range(ec):
        out += [e[i] for e in ecs]
    return out


_MASKS = [lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0, lambda r, c: (r + c) % 3 == 0,
          lambda r, c: (r // 2 + c // 3) % 2 == 0, lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
          lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0, lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0]


def _base(ver: int):
    n = 17 + 4 * ver
    m: List[List[Optional[int]]] = [[None] * n for _ in range(n)]

    def finder(r0: int, c0: int) -> None:
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = r0 + r, c0 + c
                if 0 <= rr < n and 0 <= cc < n:
                    on = 0 <= r <= 6 and 0 <= c <= 6 and (r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4))
                    m[rr][cc] = 1 if on else 0
    finder(0, 0)
    finder(0, n - 7)
    finder(n - 7, 0)
    for i in range(8, n - 8):
        m[6][i] = m[i][6] = 1 if i % 2 == 0 else 0
    pos = _ALIGN[ver]
    for r in pos:
        for c in pos:
            if (r, c) in ((pos[0], pos[0]), (pos[0], pos[-1]), (pos[-1], pos[0])):   # under a finder
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    m[r + dr][c + dc] = 1 if max(abs(dr), abs(dc)) != 1 else 0
    m[n - 8][8] = 1                                          # dark module
    for i in range(9):                                       # format areas (reserved)
        if m[8][i] is None:
            m[8][i] = 0
        if m[i][8] is None:
            m[i][8] = 0
    for i in range(8):
        m[8][n - 1 - i] = 0
        m[n - 1 - i][8] = 0 if m[n - 1 - i][8] is None else m[n - 1 - i][8]
    if ver >= 7:
        for i in range(6):
            for j in range(3):
                m[i][n - 11 + j] = 0
                m[n - 11 + j][i] = 0
    return m


def _place(m, words: List[int], mask: int, ver: int):
    n = len(m)
    reserved = [[v is not None for v in row] for row in m]
    out = [row[:] for row in m]
    bits = [(w >> (7 - i)) & 1 for w in words for i in range(8)]
    k, col, up = 0, n - 1, True
    while col > 0:
        if col == 6:
            col -= 1
        for i in range(n):
            r = n - 1 - i if up else i
            for c in (col, col - 1):
                if reserved[r][c]:
                    continue
                b = bits[k] if k < len(bits) else 0
                k += 1
                out[r][c] = b ^ (1 if _MASKS[mask](r, c) else 0)
        col -= 2
        up = not up
    fmt = _bch((0b00 << 3) | mask, 0x537, 10) ^ 0x5412          # level M = 00
    for i in range(15):
        b = (fmt >> i) & 1
        if i < 6:                                            # first copy around the top left finder
            out[i][8] = b
        elif i == 6:
            out[7][8] = b
        elif i == 7:
            out[8][8] = b
        elif i == 8:
            out[8][7] = b
        else:
            out[8][14 - i] = b
        if i < 8:                                            # second copy: bottom left and top right
            out[8][n - 1 - i] = b
        else:
            out[n - 15 + i][8] = b
    out[n - 8][8] = 1
    if ver >= 7:
        v = _bch(ver, 0x1F25, 12)
        for i in range(18):
            b = (v >> i) & 1
            out[i // 3][n - 11 + i % 3] = b
            out[n - 11 + i % 3][i // 3] = b
    return out


def _penalty(m) -> int:
    n = len(m)
    p = 0
    for grid in (m, [list(x) for x in zip(*m)]):
        for row in grid:
            run, last = 0, -1
            for v in row:
                if v == last:
                    run += 1
                else:
                    if run >= 5:
                        p += run - 2
                    run, last = 1, v
            if run >= 5:
                p += run - 2
            s = "".join(map(str, row))
            p += 40 * (s.count("10111010000") + s.count("00001011101"))
    for r in range(n - 1):
        for c in range(n - 1):
            if m[r][c] == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1]:
                p += 3
    dark = sum(map(sum, m))
    p += abs(dark * 20 // (n * n) - 10) * 10
    return p


def matrix(text: str) -> List[List[int]]:
    data = text.encode("utf-8")
    ver = next((v for v in range(1, 11) if len(data) + (2 if v < 10 else 3) <= _capacity(v)), None)
    if ver is None:
        raise ValueError("Text too long for the QR code")
    words = _codewords(data, ver)
    base = _base(ver)
    best = min((_place(base, words, mk, ver) for mk in range(8)), key=_penalty)
    return best


def svg(text: str, scale: int = 6, quiet: int = 4) -> str:
    m = matrix(text)
    n = len(m)
    size = (n + 2 * quiet) * scale
    path = "".join(f"M{(c + quiet) * scale},{(r + quiet) * scale}h{scale}v{scale}h-{scale}z"
                   for r in range(n) for c in range(n) if m[r][c])
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="{size}" height="{size}" '
            f'shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/><path d="{path}" fill="#000"/></svg>')
