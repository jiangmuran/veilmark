"""The full/half-width fingerprint channel."""

import pytest

from veilmark.width_channel import (
    fingerprint_capacity,
    read_fingerprint,
    width_slots,
    write_fingerprint,
)

HOST = 'a, b; c: d! e? (f) [g] {h} "i" <j> k/l m.n o-p q+r s=t u*v w&x y%z'
_FULL_OFFSET = 0xFF01 - 0x21


def cps(s):
    return [ord(c) for c in s]


def fp_for(c, scope):
    """Sized from the host, not hardcoded: write_fingerprint refuses to overrun the
    slots it has rather than silently truncating, so a fixed length here would
    only be testing the guard."""
    cap = fingerprint_capacity(len(width_slots(c, scope)))
    return bytes((0xA0 + i) & 0xFF for i in range(cap))


def test_round_trips_a_fingerprint_through_punctuation_slots():
    c = cps(HOST)
    cap = fingerprint_capacity(len(width_slots(c, "punct")))
    assert cap > 0
    fp = bytes((i * 37 + 5) & 0xFF for i in range(cap))
    out, used, _, _ = write_fingerprint(c, fp, "punct")
    assert used > 0
    assert read_fingerprint(out, "punct") == fp


def test_capacity_is_honest_about_how_little_this_channel_holds():
    """One bit per punctuation mark is a few dozen bits in a paragraph -- an order
    of magnitude short of a payload shard. The capacity function has to say so
    rather than let embed try and raise."""
    assert fingerprint_capacity(len(width_slots(cps("a, b."), "punct"))) == 0
    assert fingerprint_capacity(8 * 3) == 0  # exactly the frame overhead, nothing left over
    assert fingerprint_capacity(8 * 4) == 1
    assert fingerprint_capacity(8 * 100) == 8  # clamped: more slots don't buy a longer hash


def test_reads_nothing_when_the_scope_guess_is_wrong():
    c = cps(HOST)
    out, *_ = write_fingerprint(c, fp_for(c, "punct"), "punct")
    assert read_fingerprint(out, "all") is None


def test_reports_nothing_on_unmarked_text():
    assert read_fingerprint(cps(HOST), "punct") is None


def test_refuses_a_fingerprint_longer_than_the_slots_can_hold():
    with pytest.raises(ValueError, match="capacity"):
        write_fingerprint(cps(HOST), bytes(8), "punct")


def test_rejects_a_frame_whose_crc_does_not_check_out():
    c = cps(HOST)
    out, *_ = write_fingerprint(c, fp_for(c, "punct"), "punct")
    slots = width_slots(out, "punct")
    flipped = list(out)
    at = slots[20]  # a fingerprint bit, past the 16-bit header
    flipped[at] = flipped[at] - _FULL_OFFSET if flipped[at] > 0xFF00 else flipped[at] + _FULL_OFFSET
    assert read_fingerprint(flipped, "punct") is None


def test_the_all_scope_offers_more_slots_than_punct():
    c = cps(HOST)
    assert len(width_slots(c, "all")) > len(width_slots(c, "punct"))
