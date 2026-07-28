"""Carrier alphabets, run scanning, and insertion-point selection."""

import pytest

from veilmark.carrier import (
    ALPHABET_NAMES,
    ALPHABETS,
    bytes_to_carrier,
    carrier_to_bytes,
    markdown_protected_mask,
    pick_insert_positions,
    scan_carrier_runs,
    strip_carrier,
)
from veilmark.uniprops import is_ideograph, is_pictographic


def cps(s):
    return [ord(c) for c in s]


class TestAlphabets:
    @pytest.mark.parametrize("name", ALPHABET_NAMES)
    def test_round_trips_arbitrary_bytes(self, name):
        data = bytes((i * 37 + 11) & 0xFF for i in range(40))
        s = bytes_to_carrier(data, name)
        points = cps(s)
        assert carrier_to_bytes(points, name) == data
        assert len(points) == len(data) * (8 // ALPHABETS[name]["bits"])

    def test_alphabets_are_disjoint_enough_to_self_identify(self):
        compat = set(ALPHABETS["compat"]["points"])
        standard = set(ALPHABETS["standard"]["points"])
        dense = set(ALPHABETS["dense"]["points"])
        # dense is deliberately a superset of standard; compat must share nothing with either.
        assert standard <= dense
        assert not (compat & dense)
        assert not (compat & standard)

    def test_rejects_a_run_that_is_not_a_whole_number_of_bytes(self):
        assert carrier_to_bytes([0xFE00], "standard") is None  # 1 symbol = half a byte
        assert carrier_to_bytes([0x0041, 0x0042], "standard") is None  # not alphabet members
        assert carrier_to_bytes([], "standard") is None


class TestLegitimateVariationSequences:
    """Emoji presentation selectors and Han IVS sequences are real content. Eating
    them would corrupt the user's text, and mistaking them for payload would
    corrupt ours."""

    def test_leaves_an_emoji_variation_selector_alone(self):
        text = "⚠️ warning"
        assert strip_carrier(text) == text
        assert scan_carrier_runs(cps(text)) == []

    def test_leaves_a_han_ideographic_variation_sequence_alone(self):
        text = "葛\U000e0100城"
        assert strip_carrier(text) == text
        assert scan_carrier_runs(cps(text)) == []

    def test_still_reads_our_run_that_follows_an_emoji_variation_selector(self):
        text = "⚠️" + bytes_to_carrier(bytes([0xAB, 0xCD]), "standard") + "x"
        runs = scan_carrier_runs(cps(text))
        assert len(runs) == 1
        assert carrier_to_bytes(runs[0].points, "standard") == bytes([0xAB, 0xCD])

    def test_unicode_property_tables_agree_with_the_cases_they_guard(self):
        assert is_pictographic("\U0001f389") and is_pictographic("⚠")
        assert not is_pictographic("a") and not is_pictographic("中")
        assert is_ideograph("中") and is_ideograph("葛")
        assert not is_ideograph("a") and not is_ideograph("\U0001f389")


class TestInsertionPoints:
    def test_never_lands_inside_code_or_a_link_target(self):
        md = "see `a $b$ c` and [x](http://e.com/p) then\n```js\nconst v = 1\n```\nend of it."
        c = cps(md)
        mask = markdown_protected_mask(c)
        for p in pick_insert_positions(c, 12, protect_markdown=True):
            assert not (mask[p] if p < len(mask) else 0), (
                f"pos {p} in {md[max(0, p - 6) : p + 6]!r}"
            )
            if p > 0:
                assert not mask[p - 1]

    @pytest.mark.parametrize("alphabet", ALPHABET_NAMES)
    def test_never_sits_directly_after_an_emoji(self, alphabet):
        """Emoji are a hazard for every alphabet (presentation selectors, ZWJ
        sequences)."""
        c = cps("你好\U0001f389世界 ok, done.")
        for p in pick_insert_positions(c, 6, alphabet=alphabet):
            prev = chr(c[p - 1])
            assert not is_pictographic(prev), f"{alphabet} after {prev!r}"

    def test_never_sits_after_a_han_character_in_the_dense_alphabet(self):
        c = cps("你好世界 ok, done here.")
        for p in pick_insert_positions(c, 4, alphabet="dense"):
            assert not is_ideograph(chr(c[p - 1]))

    def test_allows_positions_after_han_except_in_the_dense_alphabet(self):
        """FE00-FE0F after a Han character is ours, not an IVS, so only the
        plane-14 alphabet has to avoid those positions. Rejecting them for every
        alphabet left CJK prose with almost nowhere to go."""
        c = cps("中文中文中文")
        std = pick_insert_positions(c, 3, alphabet="standard")
        assert all(p > 0 for p in std)
        assert len(set(std)) == 3
        assert pick_insert_positions(c, 3, alphabet="dense") == [6, 6, 6]  # end-append only

    def test_spreads_positions_instead_of_clustering(self, cjk_prose):
        c = cps(cjk_prose)
        pos = pick_insert_positions(c, 8)
        assert len(set(pos)) == 8
        assert max(pos) - min(pos) > len(c) / 2

    def test_never_uses_position_zero_or_a_line_start(self):
        md = (
            "# Heading\n\n- item one, and more\n- item two, also more\n\n"
            "> quoted, at length\n\nEnd of it."
        )
        c = cps(md)
        for p in pick_insert_positions(c, 10):
            assert p > 0
            assert chr(c[p - 1]) != "\n"

    def test_degrades_to_appending_when_there_is_nowhere_safe(self):
        assert pick_insert_positions([], 3) == [0, 0, 0]  # empty host: end == 0
        assert pick_insert_positions(cps("\U0001f389\U0001f389"), 2) == [2, 2]

    def test_returns_nothing_for_a_zero_count(self):
        assert pick_insert_positions(cps("hello there"), 0) == []
