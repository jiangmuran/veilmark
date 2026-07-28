"""GF(256) arithmetic and the Reed-Solomon erasure code."""

from itertools import combinations

import pytest

from veilmark.core import SHARD_DATA_BYTES
from veilmark.rs import gf_div, gf_inv, gf_mul, invert_matrix, rs_decode, rs_encode

DATA = [bytes([fill]) * SHARD_DATA_BYTES for fill in (0x11, 0x22, 0x33, 0x44)]


class TestGF:
    def test_multiplication_is_commutative_with_one_as_identity(self):
        for a, b in [(3, 7), (200, 13), (255, 255), (0, 99)]:
            assert gf_mul(a, b) == gf_mul(b, a)
        for a in range(256):
            assert gf_mul(a, 1) == a

    def test_division_inverts_multiplication(self):
        for a in range(1, 256):
            assert gf_div(gf_mul(a, 37), 37) == a
            assert gf_mul(a, gf_inv(a)) == 1

    def test_rejects_division_by_zero(self):
        with pytest.raises(ZeroDivisionError):
            gf_div(5, 0)

    def test_inverts_a_matrix_and_reports_singular_ones_as_none(self):
        assert invert_matrix([[1, 0], [1, 0]]) is None
        assert invert_matrix([[2, 3], [5, 7]]) is not None


class TestReedSolomon:
    def test_reconstructs_from_data_shards_alone(self):
        parity = rs_encode(DATA, 3)
        assert len(parity) == 3
        got = rs_decode(list(enumerate(DATA)), 4, 3)
        assert got == DATA

    def test_reconstructs_from_every_k_subset(self):
        """The MDS property is the whole promise: ANY k of the n shards, not
        merely 'the parity ones'."""
        k, m = 4, 3
        allshards = list(enumerate(DATA + rs_encode(DATA, m)))
        subsets = 0
        for chosen in combinations(allshards, k):
            subsets += 1
            got = rs_decode(list(chosen), k, m)
            assert got == DATA, f"subset {[c[0] for c in chosen]}"
        assert subsets == 35  # C(7,4)

    def test_fails_cleanly_when_too_few_shards_survive(self):
        allshards = list(enumerate(DATA + rs_encode(DATA, 2)))
        assert rs_decode(allshards[:3], 4, 2) is None

    def test_ignores_out_of_range_and_duplicate_indices(self):
        allshards = list(enumerate(DATA + rs_encode(DATA, 2)))
        noisy = [*allshards, (99, bytes(SHARD_DATA_BYTES)), allshards[0]]
        assert rs_decode(noisy, 4, 2) == DATA

    def test_rejects_impossible_shard_counts(self):
        with pytest.raises(ValueError):
            rs_encode([], 2)
        with pytest.raises(ValueError):
            rs_encode(DATA, 300)
