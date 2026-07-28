"""The invisible-character carrier.

Which code points hold the payload, how bytes map onto them, and where in a
document it is safe to insert a run.

Everything here works on LISTS OF CODE POINTS (``[ord(c) for c in text]``).
Python strings are already code-point sequences, but keeping the integer-list
convention makes the port byte-for-byte comparable with the reference JS
implementation and keeps insertion arithmetic explicit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .uniprops import is_ideograph, is_pictographic

# ---- Alphabets --------------------------------------------------------------------------------
# All three have a power-of-two size that divides 8 bits, so bytes map onto symbols with no
# padding and no bit-level leftovers. They are disjoint code-point sets, which is what lets the
# decoder identify the alphabet from the text alone instead of from a header it can't read yet.
#
# The default is the variation selectors: they are the most semantically INERT invisibles
# available. Unlike WORD JOINER they don't inhibit line breaking, unlike ZWJ/ZWNJ they don't
# affect Arabic/Indic shaping or glue emoji into sequences, and unlike U+FEFF they can't be
# mistaken for a byte-order mark.

_VS = [0xFE00 + i for i in range(16)]  # U+FE00..U+FE0F
_VS_SUP = [0xE0100 + i for i in range(240)]  # U+E0100..U+E01EF

ALPHABETS: dict[str, dict] = {
    # Widest platform survival: the four classic zero-width characters. 2 bits/symbol.
    "compat": {"bits": 2, "points": [0x200B, 0x200C, 0x200D, 0x2060]},
    # Default. 4 bits/symbol, one basic-plane code point each.
    "standard": {"bits": 4, "points": _VS},
    # Fewest code points (1 per byte), at the cost of plane-14 symbols that are more likely to
    # be stripped in transit.
    "dense": {"bits": 8, "points": _VS + _VS_SUP},
}

ALPHABET_NAMES = list(ALPHABETS.keys())

_SYMBOL_OF = {name: {cp: i for i, cp in enumerate(a["points"])} for name, a in ALPHABETS.items()}

# Any code point used by any alphabet. Membership alone doesn't make a character ours -- see
# _legitimate_prefix below.
_ALL_CARRIER = {cp for a in ALPHABETS.values() for cp in a["points"]}


def is_carrier_point(cp: int) -> bool:
    return cp in _ALL_CARRIER


def symbols_per_byte(alphabet: str) -> int:
    """Symbols needed per byte in the given alphabet."""
    return 8 // ALPHABETS[alphabet]["bits"]


def bytes_to_carrier(data: bytes, alphabet: str = "standard") -> str:
    """Encode bytes as a string of invisible symbols in the given alphabet."""
    a = ALPHABETS[alphabet]
    bits, points = a["bits"], a["points"]
    mask = (1 << bits) - 1
    per = 8 // bits
    out = []
    for byte in data:
        # Most-significant group first, so a truncated run still yields the leading bits in order.
        for g in range(per - 1, -1, -1):
            out.append(chr(points[(byte >> (g * bits)) & mask]))
    return "".join(out)


def carrier_to_bytes(points: list[int], alphabet: str = "standard") -> bytes | None:
    """Decode a run of symbols back to bytes.

    Returns None when the run is not a whole number of bytes or contains a symbol
    outside the alphabet -- both mean "not a frame of ours", and the caller drops
    it (the loss becomes an erasure the RS layer can repair).
    """
    bits = ALPHABETS[alphabet]["bits"]
    per = 8 // bits
    if not points or len(points) % per != 0:
        return None
    table = _SYMBOL_OF[alphabet]
    out = bytearray(len(points) // per)
    for i in range(len(out)):
        byte = 0
        for g in range(per):
            v = table.get(points[i * per + g])
            if v is None:
                return None
            byte = (byte << bits) | v
        out[i] = byte
    return bytes(out)


# ---- Telling our symbols apart from legitimate ones -------------------------------------------
# A variation selector after an emoji (U+1F600 U+FE0F) or after a Han ideograph (IVS, e.g.
# U+845B U+E0100) is REAL content: stripping or reading it would corrupt the user's text. Both
# live at the very start of a run, right after the base character, so the rule is local and
# cheap -- and because we refuse to insert at those positions in the first place, it can never
# eat our own data.


def _legitimate_prefix(base_char: str, run_points: list[int]) -> int:
    # How many leading symbols of a run belong to the base character rather than to us.
    if not run_points or not base_char:
        return 0
    cp = run_points[0]
    if is_pictographic(base_char) and 0xFE00 <= cp <= 0xFE0F:
        return 1
    if is_ideograph(base_char) and 0xE0100 <= cp <= 0xE01EF:
        return 1
    return 0


@dataclass
class CarrierRun:
    at: int  # code-point index the run starts at
    points: list[int]  # the carrier code points


def scan_carrier_runs(cps: list[int]) -> list[CarrierRun]:
    """Find every maximal run of carrier characters that is ours."""
    runs = []
    i = 0
    n = len(cps)
    while i < n:
        if not is_carrier_point(cps[i]):
            i += 1
            continue
        j = i
        while j < n and is_carrier_point(cps[j]):
            j += 1
        base = chr(cps[i - 1]) if i > 0 else ""
        skip = _legitimate_prefix(base, cps[i:j])
        if j - i - skip > 0:
            runs.append(CarrierRun(at=i + skip, points=cps[i + skip : j]))
        i = j
    return runs


def strip_carrier(text: str) -> str:
    """Remove every carrier character that is ours, leaving legitimate variation
    sequences intact."""
    cps = [ord(c) for c in text]
    drop: set[int] = set()
    for run in scan_carrier_runs(cps):
        drop.update(range(run.at, run.at + len(run.points)))
    if not drop:
        return text
    return "".join(chr(cp) for i, cp in enumerate(cps) if i not in drop)


# ---- Insertion points -------------------------------------------------------------------------
# A position is an index into the code-point list meaning "insert before cps[i]".

_RE_BOUNDARY = re.compile(
    "[\\s.,;:!?\u3001\u3002\uff0c\uff1b\uff1a\uff01\uff1f\u2026\uff09)\\]"
    "\u3011\u300b\u300d\u300f\u201c\u201d\u2018\u2019\"'\\-\u2014\u00b7]"
)


def markdown_protected_mask(cps: list[int]) -> bytearray:
    """Ranges the watermark must not land inside, or it changes what the Markdown
    renders as: fenced code blocks, inline code spans, and link/image targets. A
    stray invisible inside ``](url)`` breaks the link; inside a code span it
    survives verbatim into ``<code>``."""
    n = len(cps)
    mask = bytearray(n)
    i = 0
    at_line_start = True
    fence = ""  # the fence run that opened the current block, '' when outside
    while i < n:
        ch = chr(cps[i])
        if at_line_start and ch in ("`", "~"):
            j = i
            while j < n and cps[j] == cps[i]:
                j += 1
            if j - i >= 3:
                run = ch * (j - i)
                # Closing fence must be at least as long as the opener and made of the same
                # character.
                if not fence:
                    fence = run
                elif ch == fence[0] and j - i >= len(fence):
                    fence = ""
                while i < n and cps[i] != 0x0A:
                    mask[i] = 1
                    i += 1
                at_line_start = True
                continue
        if fence:
            mask[i] = 1
            at_line_start = cps[i] == 0x0A
            i += 1
            continue
        if ch == "`":
            # Inline code span: copy through to the matching backtick run on the same line.
            j = i
            while j < n and cps[j] == 0x60:
                j += 1
            open_len = j - i
            k = j
            closed = -1
            while k < n and cps[k] != 0x0A:
                if cps[k] == 0x60:
                    e = k
                    while e < n and cps[e] == 0x60:
                        e += 1
                    if e - k == open_len:
                        closed = e
                        break
                    k = e
                    continue
                k += 1
            if closed > 0:
                for p in range(i, closed):
                    mask[p] = 1
                i = closed
                at_line_start = False
                continue
        if ch == "]" and i + 1 < n and cps[i + 1] == 0x28:
            # ](target) -- protect through the closing paren.
            k = i + 1
            depth = 0
            while k < n and cps[k] != 0x0A:
                mask[k] = 1
                if cps[k] == 0x28:
                    depth += 1
                elif cps[k] == 0x29:
                    depth -= 1
                    if depth == 0:
                        k += 1
                        break
                k += 1
            i = k
            at_line_start = False
            continue
        at_line_start = cps[i] == 0x0A
        i += 1
    _mark_block_markers(cps, mask)
    return mask


_SP = {0x20, 0x09}
_THEMATIC = (0x2D, 0x2A, 0x5F, 0x3D, 0x20, 0x09)


def _mark_span(mask: bytearray, start: int, stop: int) -> None:
    for p in range(start, stop):
        mask[p] = 1


def _mark_through_space(cps: list[int], mask: bytearray, start: int, frm: int, end: int) -> None:
    """Protect from the start of the line through the whitespace following a marker."""
    p = frm
    while p < end and cps[p] in _SP:
        p += 1
    _mark_span(mask, start, p)


def _mark_block_markers(cps: list[int], mask: bytearray) -> None:
    # Block markers are position-sensitive in a way inline syntax isn't: `- item` stops being a
    # list item the moment anything sits between the `-` and the space, because the marker must
    # be followed directly by whitespace. Protecting only the line-start POSITION isn't enough --
    # the marker itself and the whitespace after it have to be off limits too, otherwise "after
    # the dash" is not just legal but a preferred boundary position.
    n = len(cps)
    start = 0
    while start <= n:
        end = start
        while end < n and cps[end] != 0x0A:
            end += 1
        if start < n and not mask[start]:  # skip lines already protected as fenced code
            j = start
            while j < end and cps[j] in _SP:
                j += 1
            first = cps[j] if j < end else -1

            # Thematic break / setext underline: the whole line is the construct.
            line_only = j < end and end - j >= 3 and all(cps[p] in _THEMATIC for p in range(j, end))
            if line_only or first == 0x7C:  # thematic break, or | table row |
                _mark_span(mask, start, end)
            elif first == 0x3E:  # > quote
                _mark_through_space(cps, mask, start, j + 1, end)
            elif first == 0x23:  # # heading
                p = j
                while p < end and cps[p] == 0x23:
                    p += 1
                if p - j <= 6 and p < end and cps[p] in _SP:
                    _mark_through_space(cps, mask, start, p, end)
            elif first in (0x2D, 0x2A, 0x2B):  # - * + bullet
                if j + 1 < end and cps[j + 1] in _SP:
                    _mark_through_space(cps, mask, start, j + 1, end)
            elif 0x30 <= first <= 0x39:  # 1. ordered
                p = j
                while p < end and 0x30 <= cps[p] <= 0x39 and p - j < 9:
                    p += 1
                if p < end and cps[p] in (0x2E, 0x29) and p + 1 < end and cps[p + 1] in _SP:
                    _mark_through_space(cps, mask, start, p + 1, end)
        start = end + 1


def pick_insert_positions(
    cps: list[int],
    count: int,
    *,
    protect_markdown: bool = True,
    alphabet: str = "standard",
) -> list[int]:
    """Pick ``count`` insertion positions spread across the document.

    Spreading is the whole point: a contiguous run is both trivially spotted and
    destroyed wholesale by deleting one paragraph, whereas spread shards let the
    erasure code repair whatever survives.

    ``alphabet`` matters because the "could this be absorbed into a real variation
    sequence" hazard is alphabet-specific -- see the per-rule notes below.
    """
    if count <= 0:
        return []
    n = len(cps)
    mask = markdown_protected_mask(cps) if protect_markdown else bytearray(n)
    # Only the plane-14 supplement can form an ideographic variation sequence with a Han
    # character. FE00-FE0F after a Han character is ours (and decoded as ours), so the other two
    # alphabets are free to use those positions -- which in Chinese prose is most of them.
    ideograph_hazard = alphabet == "dense"

    preferred = []
    fallback = []
    for i in range(1, n + 1):
        # Never position 0. A leading invisible character sits in front of whatever the first
        # line opens with, and Markdown block markers are position-sensitive: `# h1`, `- item`,
        # `> quote` and `| table |` all stop being that construct if anything precedes them.
        if i < n and mask[i]:
            continue
        if mask[i - 1]:
            continue
        prev = chr(cps[i - 1])
        # Same reason as position 0, for every other line: the start of a line is where block
        # markers live. Only under protect_markdown -- turning that off is an explicit "this is
        # plain text".
        if protect_markdown and prev == "\n":
            continue
        # Emoji absorb a variation selector as a presentation switch, and ZWJ splices them into
        # a single glyph, so no alphabet is safe directly after one.
        if is_pictographic(prev):
            continue
        if ideograph_hazard and is_ideograph(prev):
            continue
        if is_carrier_point(cps[i - 1]) or (i < n and is_carrier_point(cps[i])):
            continue
        if _RE_BOUNDARY.match(prev):
            preferred.append(i)
        else:
            fallback.append(i)

    pool = preferred if len(preferred) >= count else sorted(preferred + fallback)
    # Nowhere safe at all (e.g. a host that is a single emoji). Append at the very end, which is
    # the one place that cannot precede a block marker.
    if not pool:
        return [n] * count
    if len(pool) <= count:
        # Not enough distinct spots -- reuse them round-robin rather than giving up on spreading.
        return sorted(pool[i % len(pool)] for i in range(count))
    # Even spacing across the pool.
    step = len(pool) / count
    return [pool[int(i * step + step / 2)] for i in range(count)]


def insert_at(cps: list[int], positions: list[int], frames: list[str]) -> str:
    """Insert ``frames[i]`` at code-point position ``positions[i]``, right-to-left."""
    order = sorted(range(len(positions)), key=lambda i: positions[i], reverse=True)
    out = list(cps)
    for i in order:
        out[positions[i] : positions[i]] = [ord(c) for c in frames[i]]
    return "".join(chr(cp) for cp in out)
