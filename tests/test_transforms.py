"""Payload compression, CRC, and ECC sizing."""

import pytest

from veilmark.core import (
    ECC_TOLERANCE,
    ascii7_pack,
    ascii7_unpack,
    auto_ecc,
    crc8,
    parity_for,
)


def test_ascii7_round_trips_every_length_and_refuses_non_ascii():
    for n in range(1, 41):
        raw = ("A" * (n - 1) + "z").encode()
        packed = ascii7_pack(raw)
        assert len(packed) <= len(raw)
        assert ascii7_unpack(packed) == raw
    assert ascii7_pack("中".encode()) is None
    assert ascii7_pack(b"") is None


def test_crc8_detects_single_bit_flips():
    b = bytes([0x12, 0x34, 0x56])
    for i in range(3):
        for bit in range(8):
            c = bytearray(b)
            c[i] ^= 1 << bit
            assert crc8(bytes(c)) != crc8(b)


@pytest.mark.parametrize("ecc", ["L", "M", "Q", "H"])
@pytest.mark.parametrize("k", [1, 3, 10, 50])
def test_parity_always_buys_the_promised_loss_tolerance(ecc, k):
    m = parity_for(k, ecc)
    assert m / (k + m) >= ECC_TOLERANCE[ecc] - 1e-9


def test_auto_level_rises_as_the_mark_gets_smaller_relative_to_the_host():
    assert auto_ecc(20, 20) == "L"
    assert auto_ecc(20, 300) == "M"
    assert auto_ecc(20, 900) == "Q"
    assert auto_ecc(20, 5000) == "H"


def test_auto_level_bottoms_out_for_an_empty_host():
    assert auto_ecc(20, 0) == "L"
