"""Optional second carrier: full-width / half-width character switching.

Every ASCII character U+0021..U+007E has a full-width twin at U+FF01..U+FF5E (and
space pairs with U+3000). Either form is a one-bit slot: half-width reads 0,
full-width reads 1. Nothing is inserted -- existing characters are swapped in
place.

WHAT THIS CHANNEL CAN AND CANNOT DO. Its bandwidth is one bit per punctuation
mark, so a normal paragraph offers a few dozen bits -- nowhere near the ~100 bits
a single payload shard needs. It therefore does NOT carry a recoverable copy of
the mark. What it does carry, in 3-11 bytes, is a fingerprint of the payload,
which is worth having precisely because its failure mode is orthogonal to the
primary carrier's: stripping every format character -- the one move that kills
the invisible channel outright -- leaves this one intact, so a scrubbed copy can
still be shown to have been marked, and matched against the copy it was issued
as. (The converse holds too: NFKC normalization folds full-width back to
half-width and wipes this channel while leaving the invisible one alone.)

Costs a caller must surface rather than hide: the text genuinely changes
appearance, and the author's own choice of full- or half-width punctuation is
overwritten.
"""

from __future__ import annotations

_FULL_OFFSET = 0xFF01 - 0x21

# The visually least disruptive slots: punctuation and space, where a width swap reads as a
# typing-habit difference. 'all' adds letters and digits for more capacity, at the cost of
# obvious full-width letter runs.
_PUNCT = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"


def _build_scope(scope: str) -> tuple[dict[int, int], dict[int, int]]:
    half = list(range(0x21, 0x7F)) if scope == "all" else [ord(ch) for ch in _PUNCT]
    pairs = {cp: cp + _FULL_OFFSET for cp in half}  # half -> full
    back = {cp + _FULL_OFFSET: cp for cp in half}  # full -> half
    pairs[0x20] = 0x3000
    back[0x3000] = 0x20
    return pairs, back


_SCOPES = {"punct": _build_scope("punct"), "all": _build_scope("all")}
WIDTH_SCOPES = list(_SCOPES.keys())

WIDTH_MAGIC = 0x57  # 'W'
_FRAME_OVERHEAD = 3  # magic + length + crc8
MAX_FINGERPRINT = 8
MIN_FINGERPRINT = 1


def width_slots(cps: list[int], scope: str = "punct") -> list[int]:
    """Code-point indices of every switchable character, in document order."""
    pairs, back = _SCOPES.get(scope, _SCOPES["punct"])
    return [i for i, cp in enumerate(cps) if cp in pairs or cp in back]


def fingerprint_capacity(slot_count: int) -> int:
    """Largest fingerprint this many slots can hold, or 0 when the channel is too
    small to use."""
    n = slot_count // 8 - _FRAME_OVERHEAD
    return min(n, MAX_FINGERPRINT) if n >= MIN_FINGERPRINT else 0


def _crc8(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def _bytes_to_bits(data: bytes) -> list[int]:
    return [(b >> i) & 1 for b in data for i in range(7, -1, -1)]


def _bits_to_bytes(bits: list[int]) -> bytes:
    n = len(bits) // 8
    out = bytearray(n)
    for i in range(n):
        b = 0
        for j in range(8):
            b = (b << 1) | bits[i * 8 + j]
        out[i] = b
    return bytes(out)


def write_fingerprint(
    cps: list[int], fp: bytes, scope: str = "punct"
) -> tuple[list[int], int, int, int]:
    """Write a fingerprint into the width channel.

    Returns ``(cps, used, slots, bytes)`` -- ``used`` is how many characters
    actually changed form, which is the number a UI should report as the visible
    cost.
    """
    pairs, back = _SCOPES.get(scope, _SCOPES["punct"])
    slots = width_slots(cps, scope)
    if not MIN_FINGERPRINT <= len(fp) <= MAX_FINGERPRINT:
        raise ValueError("width: bad fingerprint length")

    frame = bytearray(_FRAME_OVERHEAD + len(fp))
    frame[0] = WIDTH_MAGIC
    frame[1] = len(fp)
    frame[2 : 2 + len(fp)] = fp
    frame[-1] = _crc8(bytes(frame[:-1]))

    bits = _bytes_to_bits(bytes(frame))
    if len(bits) > len(slots):
        raise ValueError("width channel: fingerprint exceeds capacity")

    out = list(cps)
    used = 0
    for i, bit in enumerate(bits):
        at = slots[i]
        cp = out[at]
        half = back.get(cp, cp)
        want = pairs.get(half) if bit else half
        if want is not None and want != cp:
            out[at] = want
            used += 1
    return out, used, len(slots), len(fp)


def read_fingerprint(cps: list[int], scope: str = "punct") -> bytes | None:
    """Read the fingerprint back.

    Returns None when absent or damaged -- the magic byte plus the CRC put the
    odds of unmarked punctuation being mistaken for a frame at roughly 1 in
    65 000, and the primary carrier is expected to cover the case either way, so
    this never raises.
    """
    _, back = _SCOPES.get(scope, _SCOPES["punct"])
    slots = width_slots(cps, scope)
    if len(slots) < (_FRAME_OVERHEAD + MIN_FINGERPRINT) * 8:
        return None
    data = _bits_to_bytes([1 if cps[i] in back else 0 for i in slots])
    if data[0] != WIDTH_MAGIC:
        return None
    length = data[1]
    if not MIN_FINGERPRINT <= length <= MAX_FINGERPRINT:
        return None
    if _FRAME_OVERHEAD + length > len(data):
        return None
    frame = data[: _FRAME_OVERHEAD + length]
    if _crc8(frame[:-1]) != frame[-1]:
        return None
    return frame[2 : 2 + length]
