"""Embed a recoverable, authenticated mark into prose without changing how it reads.

Pipeline (embed; extract runs it backwards)::

    watermark bytes
      -> compress    ASCII-7 packing or raw-deflate, whichever is smaller (recorded in flags)
      -> encrypt     PBKDF2-SHA256(200k) -> AES-256-GCM, fresh salt per message
      -> shard       length-prefixed payload cut into 12-byte pieces
      -> RS encode   k data shards -> k+m shards; ANY k of them rebuild the payload
      -> frame       shard = [idx][12 bytes]; control = [0xFF][flags][k][m][crc8], replicated
      -> carry       spread across the document as invisible characters, optionally mirrored
                     into the full-/half-width channel

Three properties the naive zero-width schemes lack:

* **Damage tolerance.** Shards are spread, not contiguous, and RS repairs whatever
  is missing -- delete a paragraph and the mark still comes out.
* **Real cryptography.** A per-message salt means the key is never reused, so the
  fixed GCM nonce is safe and costs nothing; the AEAD tag makes "no watermark",
  "wrong password" and "tampered" three distinguishable answers instead of one
  pile of garbage bytes.
* **Self-description.** Only the password is ever needed to decode. The alphabet
  is identified from the characters present, the frame layout is fixed, and every
  other parameter rides in a CRC-protected control frame that is replicated
  across the document.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import os
import zlib
from dataclasses import asdict, dataclass
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .carrier import (
    ALPHABET_NAMES,
    ALPHABETS,
    bytes_to_carrier,
    carrier_to_bytes,
    insert_at,
    pick_insert_positions,
    scan_carrier_runs,
    strip_carrier,
    symbols_per_byte,
)
from .rs import MAX_SHARDS, rs_decode, rs_encode
from .width_channel import (
    WIDTH_SCOPES,
    fingerprint_capacity,
    read_fingerprint,
    width_slots,
    write_fingerprint,
)

VERSION = 1
SHARD_DATA_BYTES = 12
SHARD_WIRE_BYTES = SHARD_DATA_BYTES + 1
CONTROL_BYTES = 5
CONTROL_TAG = 0xFF
MAX_PAYLOAD_BYTES = 254 * SHARD_DATA_BYTES - 2

ECC_LEVELS = ("L", "M", "Q", "H")
# Fraction of the shards that may be lost and still decode. m = ceil(k * t / (1 - t)).
ECC_TOLERANCE = {"L": 0.2, "M": 0.33, "Q": 0.5, "H": 0.66}

FLAG_ENCRYPTED = 1
FLAG_DEFLATE = 2
FLAG_ASCII7 = 4
FLAG_WIDTH = 8

SALT_BYTES = 8
PBKDF2_ITERATIONS = 200_000
# A fixed nonce is safe here and only here: the key is derived from a fresh random salt for every
# single message, so no (key, nonce) pair is ever reused. It buys back 12 bytes of payload.
FIXED_NONCE = b"\x00" * 12

# The tag length is NOT recorded in the header: deriving the key is the expensive part (200k
# PBKDF2 rounds), so we derive once and let GCM itself reject the wrong lengths. That keeps the
# "only the password is ever needed" guarantee without spending a header bit.
TAG_BITS_TRIED = (64, 128)


class VeilmarkError(Exception):
    """Base class for every error this library raises on purpose."""


class WatermarkTooLongError(VeilmarkError):
    """The mark does not fit, even after compression had its go."""


class EmptyWatermarkError(VeilmarkError):
    """An empty watermark carries no information and is refused."""


class UnknownAlphabetError(VeilmarkError):
    """The requested carrier alphabet does not exist."""


def crc8(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def to_hex(data: bytes | None) -> str:
    return data.hex() if data else ""


def _compression_name(flags: int) -> str:
    if flags & FLAG_DEFLATE:
        return "deflate"
    if flags & FLAG_ASCII7:
        return "ascii7"
    return "none"


# ---- compression -------------------------------------------------------------------------------
# Both transforms are optional and only applied when they actually shrink the payload; the flag
# bits tell the decoder which (if either) ran.


def ascii7_pack(data: bytes) -> bytes | None:
    """Pack 7-bit-clean bytes 8-into-7. Returns None when the input has a high bit set."""
    if not data or any(b > 0x7F for b in data):
        return None
    out = bytearray(math.ceil(len(data) * 7 / 8))
    acc = nbits = o = 0
    for b in data:
        acc = (acc << 7) | b
        nbits += 7
        while nbits >= 8:
            out[o] = (acc >> (nbits - 8)) & 0xFF
            o += 1
            nbits -= 8
    if nbits > 0:
        out[o] = (acc << (8 - nbits)) & 0xFF
        o += 1
    return bytes(out[:o])


def ascii7_unpack(data: bytes) -> bytes:
    """Reverse :func:`ascii7_pack`.

    The packed length is one byte ambiguous for some inputs (14 packed bytes could
    hold 15 or 16 source bytes), so unpack the optimistic count and drop the zero
    bytes the padding produced -- ASCII text never legitimately ends in NUL, which
    is what makes that safe.
    """
    count = len(data) * 8 // 7
    out = bytearray(count)
    acc = nbits = o = 0
    for b in data:
        acc = (acc << 8) | b
        nbits += 8
        while nbits >= 7 and o < count:
            out[o] = (acc >> (nbits - 7)) & 0x7F
            o += 1
            nbits -= 7
    end = o
    while end > 0 and out[end - 1] == 0:
        end -= 1
    return bytes(out[:end])


def _deflate(data: bytes) -> bytes:
    c = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    return c.compress(data) + c.flush()


def _inflate(data: bytes) -> bytes | None:
    try:
        return zlib.decompress(data, -zlib.MAX_WBITS)
    except zlib.error:
        return None


def _compress_best(raw: bytes) -> tuple[bytes, int]:
    """Return ``(bytes, flags)`` for the smallest representation of ``raw``."""
    best, flags = raw, 0
    packed = ascii7_pack(raw)
    if packed is not None and len(packed) < len(best):
        best, flags = packed, FLAG_ASCII7
    z = _deflate(raw)
    if len(z) < len(best):
        best, flags = z, FLAG_DEFLATE
    return best, flags


# ---- crypto ------------------------------------------------------------------------------------


def _derive_key(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS, dklen=32
    )


def _encrypt_payload(data: bytes, password: str, tag_bits: int) -> bytes:
    salt = os.urandom(SALT_BYTES)
    key = _derive_key(password, salt)
    full = AESGCM(key).encrypt(FIXED_NONCE, data, None)  # 128-bit tag
    # AES-GCM truncated-tag variants keep the same ciphertext and simply carry fewer tag bytes;
    # truncating here is exactly what a shorter tagLength produces.
    ct = full if tag_bits == 128 else full[: len(full) - 16 + tag_bits // 8]
    return salt + ct


def _decrypt_payload(data: bytes, password: str) -> bytes | None:
    if len(data) <= SALT_BYTES:
        return None
    salt, ct = data[:SALT_BYTES], data[SALT_BYTES:]
    key = _derive_key(password, salt)
    aead = AESGCM(key)
    for tag_bits in TAG_BITS_TRIED:
        tag_len = tag_bits // 8
        if len(ct) < tag_len:
            continue
        body, tag = ct[: len(ct) - tag_len], ct[len(ct) - tag_len :]
        try:
            # Re-derive the full 128-bit tag by asking GCM to seal the same plaintext, then
            # compare only the prefix the sender kept. Decrypting with the full tag first is not
            # possible when the tag was truncated, so verify-then-return.
            plain = _gcm_open_truncated(aead, key, body, tag)
        except InvalidTag:
            continue
        if plain is not None:
            return plain
    return None


def _gcm_open_truncated(aead: AESGCM, key: bytes, body: bytes, tag: bytes) -> bytes | None:
    """Open a GCM ciphertext whose tag was truncated to ``len(tag)`` bytes.

    ``cryptography`` only accepts 16-byte tags, so recover the plaintext with a
    tag we compute ourselves, then check the sender's prefix against it in
    constant time. A mismatch raises :class:`InvalidTag`, keeping the caller's
    contract identical to a normal AEAD open.
    """
    if len(tag) == 16:
        return aead.decrypt(FIXED_NONCE, body + tag, None)
    # Decrypt with the authentic tag we would have produced, which also tells us the plaintext.
    # CTR-mode decryption never fails, so authenticity rests entirely on the comparison below.
    dec = Cipher(algorithms.AES(key), modes.CTR(FIXED_NONCE + b"\x00\x00\x00\x02")).decryptor()
    plain = dec.update(body) + dec.finalize()
    expected = aead.encrypt(FIXED_NONCE, plain, None)[len(body) :]
    if not hmac.compare_digest(expected[: len(tag)], tag):
        raise InvalidTag
    return plain


def _fingerprint_of(payload: bytes, length: int) -> bytes:
    """Fingerprint carried by the width channel.

    Taken over the finished payload, so it commits to the random salt too: two
    copies of the same watermark under the same password still fingerprint
    differently, which is what makes it usable for telling issued copies apart.
    """
    return hashlib.sha256(payload).digest()[:length]


# ---- framing -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Control:
    version: int
    flags: int
    k: int
    m: int


def _build_control(flags: int, k: int, m: int) -> bytes:
    body = bytes([(VERSION << 4) | (flags & 0x0F), k, m])
    return bytes([CONTROL_TAG]) + body + bytes([crc8(body)])


def _parse_control(data: bytes) -> _Control | None:
    if len(data) < CONTROL_BYTES or data[0] != CONTROL_TAG:
        return None
    body = data[1:4]
    if crc8(body) != data[4]:
        return None
    version = body[0] >> 4
    if version != VERSION:
        return None
    k, m = body[1], body[2]
    if k < 1 or k + m > MAX_SHARDS:
        return None
    return _Control(version=version, flags=body[0] & 0x0F, k=k, m=m)


def _parse_frames(data: bytes) -> tuple[list[_Control], list[tuple[int, bytes]]]:
    """Split a byte run into frames.

    A run may hold several frames back to back (two insertion points can land
    adjacent), so keep consuming until the bytes are exhausted; a trailing partial
    frame is dropped, which the erasure code simply sees as one more missing shard.
    """
    control: list[_Control] = []
    shards: list[tuple[int, bytes]] = []
    i = 0
    while i < len(data):
        if data[i] == CONTROL_TAG:
            if i + CONTROL_BYTES > len(data):
                break
            c = _parse_control(data[i : i + CONTROL_BYTES])
            if c:
                control.append(c)
            i += CONTROL_BYTES
        else:
            if i + SHARD_WIRE_BYTES > len(data):
                break
            shards.append((data[i], data[i + 1 : i + SHARD_WIRE_BYTES]))
            i += SHARD_WIRE_BYTES
    return control, shards


def parity_for(k: int, ecc: str) -> int:
    """Parity shard count buying the loss tolerance promised by ``ecc``."""
    t = ECC_TOLERANCE.get(ecc, ECC_TOLERANCE["M"])
    m = math.ceil(k * t / (1 - t))
    return max(1, min(m, MAX_SHARDS - k))


def auto_ecc(payload_bytes: int, text_points: int, alphabet: str = "standard") -> str:
    """Pick an ECC level from how much of the document the mark would occupy.

    A long host document can absorb generous redundancy unnoticed; a short one
    can't, and forcing it there would make the watermark bulkier than the text it
    protects.
    """
    k = max(1, math.ceil((payload_bytes + 2) / SHARD_DATA_BYTES))
    carrier_points = k * SHARD_WIRE_BYTES * symbols_per_byte(alphabet)
    occupancy = carrier_points / text_points if text_points > 0 else 1
    if occupancy < 0.05:
        return "H"
    if occupancy < 0.15:
        return "Q"
    if occupancy < 0.35:
        return "M"
    return "L"


# ---- public API --------------------------------------------------------------------------------


@dataclass
class EmbedStats:
    """Everything a caller needs to explain what the embed actually cost."""

    alphabet: str
    ecc: str
    k: int
    m: int
    shards: int
    control_replicas: int
    encrypted: bool
    compressed: str  # 'deflate' | 'ascii7' | 'none'
    payload_bytes: int
    original_points: int
    final_points: int
    added_points: int
    added_utf8_bytes: int
    width_slots: int
    width_capacity_bytes: int
    width_bytes: int
    width_switched: int
    loss_tolerance: float
    occupancy: float

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EmbedResult:
    text: str
    stats: EmbedStats


def embed(
    text: str,
    watermark: str,
    *,
    password: str = "",
    ecc: str = "auto",
    alphabet: str = "standard",
    tag_bits: int = 64,
    width: str | bool = False,
    protect_markdown: bool = True,
) -> EmbedResult:
    """Embed ``watermark`` into ``text``.

    Every option is optional, and every combination decodes with nothing but the
    password.

    :param password: ``''`` means not encrypted (obfuscated only -- label it as
        such wherever you surface it).
    :param ecc: ``'L' | 'M' | 'Q' | 'H' | 'auto'`` (default ``'auto'``, see
        :func:`auto_ecc`).
    :param alphabet: ``'compat' | 'standard' | 'dense'``.
    :param tag_bits: GCM tag length, 64 (default) or 128.
    :param width: ``False | 'punct' | 'all'`` -- mirror a payload fingerprint into
        the full/half-width channel.
    :param protect_markdown: keep the mark out of code spans, fences and link
        targets.
    """
    if alphabet not in ALPHABETS:
        raise UnknownAlphabetError(f"unknown alphabet: {alphabet}")
    if not watermark:
        raise EmptyWatermarkError("watermark is empty")

    host = strip_carrier(text)  # replacing an existing mark, not stacking onto it
    body, flags = _compress_best(watermark.encode("utf-8"))
    if password:
        body = _encrypt_payload(body, password, tag_bits)
        flags |= FLAG_ENCRYPTED
    if len(body) + 2 > MAX_PAYLOAD_BYTES:
        raise WatermarkTooLongError("watermark is too long")

    # Length prefix so the 12-byte shard padding can be trimmed exactly on the way out.
    payload = bytes([(len(body) >> 8) & 0xFF, len(body) & 0xFF]) + body

    k = math.ceil(len(payload) / SHARD_DATA_BYTES)
    host_points = len(host)
    level = auto_ecc(len(body), host_points, alphabet) if ecc == "auto" else ecc
    m = parity_for(k, level)

    data_shards = [
        payload[i * SHARD_DATA_BYTES : (i + 1) * SHARD_DATA_BYTES].ljust(SHARD_DATA_BYTES, b"\x00")
        for i in range(k)
    ]
    all_shards = data_shards + rs_encode(data_shards, m)
    wire = [bytes([i]) + s for i, s in enumerate(all_shards)]

    cps = [ord(c) for c in host]

    # Width channel first: it rewrites existing characters, so doing it before insertion keeps
    # slot positions independent of the invisible frames (which are never slots themselves).
    width_used = width_bytes = 0
    width_slot_count = len(width_slots(cps, width if isinstance(width, str) else "punct"))
    width_fits = fingerprint_capacity(width_slot_count)
    if width and width_fits > 0:
        fp = _fingerprint_of(payload, width_fits)
        cps, width_used, _, width_bytes = write_fingerprint(cps, fp, str(width))
        flags |= FLAG_WIDTH

    # The control frame is replicated so that losing the region it sits in doesn't cost us the
    # parameters needed to decode everything else that survived -- and the replicas are
    # INTERLEAVED across the document rather than appended in a block. pick_insert_positions
    # returns ascending positions and frames[i] lands at positions[i], so listing the replicas
    # first would park every copy in the opening fraction of the text. Losing that one region
    # then costs the control frame outright, and without it the decoder can't read k/m and
    # reports "no watermark" even though every shard survived.
    replicas = 2 if level == "L" else 3
    control_frame = bytes_to_carrier(_build_control(flags, k, m), alphabet)
    shard_frames = [bytes_to_carrier(f, alphabet) for f in wire]
    total = replicas + len(shard_frames)
    # Slots are distinct because consecutive values differ by total/replicas >= 1 (total is
    # always replicas + at least one shard).
    control_slots = {int(total * (j + 0.5) / replicas) for j in range(replicas)}
    frames: list[str] = []
    next_shard = 0
    for i in range(total):
        if i in control_slots:
            frames.append(control_frame)
        else:
            frames.append(shard_frames[next_shard])
            next_shard += 1

    positions = pick_insert_positions(
        cps, total, protect_markdown=protect_markdown, alphabet=alphabet
    )
    marked = insert_at(cps, positions, frames)

    final_points = len(marked)
    stats = EmbedStats(
        alphabet=alphabet,
        ecc=level,
        k=k,
        m=m,
        shards=len(wire),
        control_replicas=replicas,
        encrypted=bool(password),
        compressed=_compression_name(flags),
        payload_bytes=len(payload),
        original_points=host_points,
        final_points=final_points,
        added_points=final_points - host_points,
        added_utf8_bytes=len(marked.encode("utf-8")) - len(host.encode("utf-8")),
        width_slots=width_slot_count,
        width_capacity_bytes=width_fits,
        width_bytes=width_bytes,
        width_switched=width_used,
        loss_tolerance=m / (k + m),
        occupancy=(final_points - host_points) / host_points if host_points > 0 else 1,
    )
    return EmbedResult(text=marked, stats=stats)


@dataclass
class _Harvest:
    cps: list[int]
    alphabet: str | None
    control: list[_Control]
    shards: list[tuple[int, bytes]]
    width_fp: bytes | None
    width_scope: str | None
    carrier_runs: int


def _harvest(text: str) -> _Harvest:
    """Gather every frame we can find, from every channel and every alphabet."""
    cps = [ord(c) for c in text]
    runs = scan_carrier_runs(cps)
    found = []
    for name in ALPHABET_NAMES:
        control: list[_Control] = []
        shards: list[tuple[int, bytes]] = []
        for run in runs:
            data = carrier_to_bytes(run.points, name)
            if data is None:
                continue
            c, s = _parse_frames(data)
            control.extend(c)
            shards.extend(s)
        if control:
            found.append((name, control, shards))
    # Prefer the alphabet that yielded the most valid control frames -- a payload can decode as
    # more than one alphabet by coincidence, but not with a passing CRC in both.
    found.sort(key=lambda f: len(f[1]), reverse=True)

    # The scope isn't recorded anywhere -- reading with the wrong one yields different bits, which
    # the magic byte and CRC then reject. Trying both is cheaper than spending a header bit.
    width_fp = width_scope = None
    for scope in WIDTH_SCOPES:
        fp = read_fingerprint(cps, scope)
        if fp:
            width_fp, width_scope = fp, scope
            break

    best = found[0] if found else (None, [], [])
    return _Harvest(
        cps=cps,
        alphabet=best[0],
        control=best[1],
        shards=best[2],
        width_fp=width_fp,
        width_scope=width_scope,
        carrier_runs=len(runs),
    )


@dataclass
class DetectResult:
    """What can be learned about a mark without the password."""

    status: str  # 'none' | 'scrubbed' | 'damaged' | 'recoverable'
    carrier_runs: int = 0
    width_scope: str | None = None
    fingerprint: str = ""
    alphabet: str | None = None
    encrypted: bool = False
    compressed: str = "none"
    width_channel: bool = False
    k: int = 0
    m: int = 0
    shards_found: int = 0
    shards_needed: int = 0
    loss_tolerance: float = 0.0
    lost: int = 0
    control_replicas: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def detect(text: str) -> DetectResult:
    """Inspect ``text`` without needing the password.

    Answers the four questions the old zero-width schemes collapse into one: is
    there a mark, what shape is it, how much of it survived, and is it locked.
    """
    h = _harvest(text)
    if h.alphabet is None:
        # No invisible frames but a valid width fingerprint means the primary carrier was
        # scrubbed -- the mark is gone, yet the text is still demonstrably a marked copy, and the
        # fingerprint says WHICH one. That is the whole reason the second channel exists.
        return DetectResult(
            status="scrubbed" if h.width_fp else "none",
            carrier_runs=h.carrier_runs,
            width_scope=h.width_scope,
            fingerprint=to_hex(h.width_fp),
        )
    c = h.control[0]
    ids = {idx for idx, _ in h.shards if idx < c.k + c.m}
    return DetectResult(
        status="recoverable" if len(ids) >= c.k else "damaged",
        alphabet=h.alphabet,
        encrypted=bool(c.flags & FLAG_ENCRYPTED),
        compressed=_compression_name(c.flags),
        width_channel=bool(c.flags & FLAG_WIDTH),
        width_scope=h.width_scope,
        fingerprint=to_hex(h.width_fp),
        k=c.k,
        m=c.m,
        shards_found=len(ids),
        shards_needed=c.k,
        loss_tolerance=c.m / (c.k + c.m),
        lost=max(0, c.k + c.m - len(ids)),
        control_replicas=len(h.control),
        carrier_runs=h.carrier_runs,
    )


@dataclass
class ExtractResult:
    """The outcome of an extraction attempt.

    ``status`` is one of:

    ``'ok'``
        decoded and authenticated
    ``'none'``
        no watermark here
    ``'scrubbed'``
        the invisible carrier is gone, but a width fingerprint survived
    ``'damaged'``
        found one, but too many shards are gone to rebuild it
    ``'locked'``
        rebuilt, but the AEAD rejected it -- wrong password, or the payload was
        altered
    ``'corrupt'``
        rebuilt and unsealed, but the bytes don't form a valid watermark
    """

    status: str
    watermark: str | None = None
    k: int = 0
    m: int = 0
    shards_found: int = 0
    encrypted: bool = False
    needs_password: bool | None = None
    fingerprint: str = ""
    fingerprint_matches: bool | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def __bool__(self) -> bool:
        return self.status == "ok"


def extract(text: str, *, password: str = "") -> ExtractResult:
    """Extract the watermark from ``text``. See :class:`ExtractResult` for the statuses."""
    h = _harvest(text)
    if h.alphabet is None:
        return ExtractResult(
            status="scrubbed" if h.width_fp else "none", fingerprint=to_hex(h.width_fp)
        )

    c = h.control[0]
    merged: dict[int, bytes] = {}
    for idx, data in h.shards:
        if idx < c.k + c.m and idx not in merged:
            merged[idx] = data
    base = {
        "k": c.k,
        "m": c.m,
        "shards_found": len(merged),
        "encrypted": bool(c.flags & FLAG_ENCRYPTED),
    }
    if len(merged) < c.k:
        return ExtractResult(status="damaged", **base)

    rebuilt = rs_decode(sorted(merged.items()), c.k, c.m)
    if rebuilt is None:
        return ExtractResult(status="damaged", **base)

    joined = b"".join(rebuilt)
    body_len = (joined[0] << 8) | joined[1]
    if body_len < 1 or body_len + 2 > len(joined):
        return ExtractResult(status="corrupt", **base)

    # The width fingerprint commits to this exact payload, so when both channels survived we can
    # report that they agree -- and, more usefully, that they DON'T if someone spliced one copy's
    # invisible mark into another copy's text.
    payload = joined[: 2 + body_len]
    fp_ok = (
        hmac.compare_digest(h.width_fp, _fingerprint_of(payload, len(h.width_fp)))
        if h.width_fp
        else None
    )
    fp = {"fingerprint": to_hex(h.width_fp), "fingerprint_matches": fp_ok}

    body = joined[2 : 2 + body_len]
    if c.flags & FLAG_ENCRYPTED:
        if not password:
            return ExtractResult(status="locked", needs_password=True, **base, **fp)
        plain = _decrypt_payload(body, password)
        if plain is None:
            return ExtractResult(status="locked", needs_password=False, **base, **fp)
        body = plain

    if c.flags & FLAG_DEFLATE:
        raw = _inflate(body)
        if raw is None:
            return ExtractResult(status="corrupt", **base, **fp)
        body = raw
    elif c.flags & FLAG_ASCII7:
        body = ascii7_unpack(body)

    try:
        wm = body.decode("utf-8")
    except UnicodeDecodeError:
        return ExtractResult(status="corrupt", **base, **fp)
    if not wm:
        return ExtractResult(status="corrupt", **base, **fp)
    return ExtractResult(status="ok", watermark=wm, **base, **fp)


def remove(text: str) -> str:
    """Strip any watermark of ours, restoring the host text.

    Width switches are NOT reversible: the channel overwrites the author's own
    choice of full- or half-width forms, and nothing records what they were.
    """
    return strip_carrier(text)
