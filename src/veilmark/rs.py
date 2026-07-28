"""Reed-Solomon erasure coding over GF(2^8).

The "any k of n shards reconstruct the original" primitive behind the watermark's
damage tolerance.

Why erasure and not error correction: shards carry their own index, so a deleted
chunk of text takes whole shards with it and we know exactly WHICH ones are gone.
Erasure decoding fixes m known-position losses with m parity shards; the
error-correcting form (which QR must use, because it can't tell which modules are
dirty) only fixes m/2. Same overhead, twice the reach.

Construction: systematic Cauchy RS -- the k x k identity stacked on an m x k
Cauchy matrix. Every square submatrix of a Cauchy matrix is nonsingular, and a
mixed selection of identity + Cauchy rows reduces to a Cauchy minor, so ANY k of
the n rows are independent. That is exactly the MDS property we need: survive
any m losses, no matter which.
"""

from __future__ import annotations

_POLY = 0x11D  # the AES/QR primitive polynomial x^8 + x^4 + x^3 + x^2 + 1

_EXP = [0] * 512
_LOG = [0] * 256


def _build_tables() -> None:
    x = 1
    for i in range(255):
        _EXP[i] = x
        _LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= _POLY
    # Doubled so gf_mul can add logs without a modulo.
    for i in range(255, 512):
        _EXP[i] = _EXP[i - 255]


_build_tables()

MAX_SHARDS = 255  # shard index is one byte, and 0xFF is reserved for control frames


def gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def gf_div(a: int, b: int) -> int:
    if b == 0:
        raise ZeroDivisionError("gf: divide by zero")
    if a == 0:
        return 0
    return _EXP[_LOG[a] + 255 - _LOG[b]]


def gf_inv(a: int) -> int:
    return gf_div(1, a)


def _cauchy_row(i: int, k: int) -> list[int]:
    # Row i (0-based) of the Cauchy parity block: C[i][j] = 1 / ((k + i) ^ j).
    # k + i is always >= k > j, so the XOR is never 0 and every entry is well defined.
    return [gf_inv((k + i) ^ j) for j in range(k)]


def _encoding_row(idx: int, k: int) -> list[int]:
    # Row `idx` of the full n x k encoding matrix: a unit vector for a data shard,
    # a Cauchy row for a parity shard.
    if idx < k:
        row = [0] * k
        row[idx] = 1
        return row
    return _cauchy_row(idx - k, k)


def rs_encode(data_shards: list[bytes], m: int) -> list[bytes]:
    """Encode k equal-length data shards into m parity shards.

    Returns the parity shards; the data shards are unchanged (systematic code).
    """
    k = len(data_shards)
    if k == 0 or m < 0:
        raise ValueError("rs: bad shard counts")
    if k + m > MAX_SHARDS:
        raise ValueError("rs: too many shards")
    size = len(data_shards[0])
    parity = []
    for i in range(m):
        row = _cauchy_row(i, k)
        out = bytearray(size)
        for j in range(k):
            coeff = row[j]
            if coeff == 0:
                continue
            src = data_shards[j]
            for b in range(size):
                out[b] ^= gf_mul(coeff, src[b])
        parity.append(bytes(out))
    return parity


def invert_matrix(m: list[list[int]]) -> list[list[int]] | None:
    """Gauss-Jordan inversion over GF(256).

    Returns the inverse, or None when the matrix is singular (which the MDS
    property makes impossible for valid inputs -- a None here means the caller
    handed us duplicate or out-of-range shard indices).
    """
    k = len(m)
    a = [list(r) for r in m]
    inv = [[1 if c == i else 0 for c in range(k)] for i in range(k)]
    for col in range(k):
        pivot = -1
        for r in range(col, k):
            if a[r][col] != 0:
                pivot = r
                break
        if pivot < 0:
            return None
        if pivot != col:
            a[col], a[pivot] = a[pivot], a[col]
            inv[col], inv[pivot] = inv[pivot], inv[col]
        p = a[col][col]
        if p != 1:
            ip = gf_inv(p)
            for c in range(k):
                a[col][c] = gf_mul(a[col][c], ip)
                inv[col][c] = gf_mul(inv[col][c], ip)
        for r in range(k):
            if r == col:
                continue
            f = a[r][col]
            if f == 0:
                continue
            for c in range(k):
                a[r][c] ^= gf_mul(f, a[col][c])
                inv[r][c] ^= gf_mul(f, inv[col][c])
    return inv


def rs_decode(received: list[tuple[int, bytes]], k: int, m: int) -> list[bytes] | None:
    """Reconstruct the k data shards from any k (or more) surviving shards.

    ``received`` is a list of ``(idx, bytes)`` with 0 <= idx < k + m. Returns the
    k data shards, or None when fewer than k distinct shards survived.
    """
    by_idx: dict[int, bytes] = {}
    for idx, data in received:
        if idx < 0 or idx >= k + m:  # out of range: not ours, or a corrupted index
            continue
        if idx not in by_idx:
            by_idx[idx] = data
    if len(by_idx) < k:
        return None

    # Fast path: every data shard survived, so there is nothing to solve.
    if all(i in by_idx for i in range(k)):
        return [by_idx[i] for i in range(k)]

    # Prefer surviving data shards -- their rows are unit vectors, which keeps the
    # matrix sparse and the inversion exact-by-construction.
    picked = []
    for i in range(k + m):
        if i in by_idx:
            picked.append(i)
            if len(picked) == k:
                break

    matrix = [_encoding_row(idx, k) for idx in picked]
    inv = invert_matrix(matrix)
    if inv is None:
        return None

    size = len(by_idx[picked[0]])
    out = []
    for i in range(k):
        row = inv[i]
        shard = bytearray(size)
        for j in range(k):
            coeff = row[j]
            if coeff == 0:
                continue
            src = by_idx[picked[j]]
            for b in range(size):
                shard[b] ^= gf_mul(coeff, src[b])
        out.append(bytes(shard))
    return out
