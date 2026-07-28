"""embed / extract / detect / remove, end to end."""

import re

import pytest

import veilmark
from veilmark.carrier import ALPHABET_NAMES, carrier_to_bytes, scan_carrier_runs

# Every code point any alphabet uses, as a character class for scrub tests.
CARRIER_RE = re.compile("[​‌‍⁠︀-️\U000e0100-\U000e01ef]")
INVISIBLE_RUN_RE = re.compile("[︀-️]+")


def test_round_trip_leaves_the_visible_text_untouched(prose):
    r = veilmark.embed(prose, "edition:first-printing", password="p@ssw0rd")
    assert r.text != prose
    assert veilmark.remove(r.text) == prose  # strips back to the exact original
    assert CARRIER_RE.sub("", r.text) == prose
    got = veilmark.extract(r.text, password="p@ssw0rd")
    assert got.status == "ok"
    assert got.watermark == "edition:first-printing"
    assert r.stats.added_points == len(r.text) - len(prose)


def test_works_without_a_password(prose):
    r = veilmark.embed(prose, "no-secret")
    got = veilmark.extract(r.text)
    assert got.watermark == "no-secret"
    assert got.encrypted is False


@pytest.mark.parametrize("alphabet", ALPHABET_NAMES)
def test_round_trips_under_each_alphabet_with_no_hint_to_the_decoder(cjk_prose, alphabet):
    r = veilmark.embed(cjk_prose, "字符集测试", alphabet=alphabet, password="k")
    got = veilmark.extract(r.text, password="k")
    assert got.status == "ok"
    assert got.watermark == "字符集测试"
    assert veilmark.detect(r.text).alphabet == alphabet


@pytest.mark.parametrize("ecc", ["L", "M", "Q", "H"])
def test_round_trips_at_each_ecc_level(prose, ecc):
    r = veilmark.embed(prose, "ecc-level-check", ecc=ecc, password="k")
    assert veilmark.extract(r.text, password="k").watermark == "ecc-level-check"
    assert veilmark.detect(r.text).status == "recoverable"


@pytest.mark.parametrize(
    "mark", ["中文水印测试", "\U0001f389\U0001f38a emoji ok", "x" * 400, "a", "tab\tand\nnewline"]
)
def test_round_trips_awkward_marks(prose, mark):
    r = veilmark.embed(prose, mark, password="pw")
    assert veilmark.extract(r.text, password="pw").watermark == mark


@pytest.mark.parametrize("tag_bits", [64, 128])
def test_round_trips_at_each_tag_length(prose, tag_bits):
    r = veilmark.embed(prose, "tag-length-check", password="k", tag_bits=tag_bits)
    assert veilmark.extract(r.text, password="k").watermark == "tag-length-check"


@pytest.mark.parametrize(
    ("where", "cut"),
    [
        ("head", lambda a, n: a[n:]),
        ("middle", lambda a, n: a[:n] + a[n * 2 :]),
        ("tail", lambda a, n: a[: n * 2]),
    ],
)
def test_survives_deleting_a_third_of_the_document(cjk_prose, where, cut):
    """Deleting the MIDDLE third is the easy case, and testing only that hid a real
    bug in the reference implementation: the control replicas were all being placed
    in the opening fraction of the document, so cutting the head took every copy
    and the decoder reported 'no watermark' with every shard still present."""
    r = veilmark.embed(cjk_prose, "survives-deletion", ecc="H", password="k")
    chars = list(r.text)
    kept = "".join(cut(chars, len(chars) // 3))
    got = veilmark.extract(kept, password="k")
    assert r.stats.loss_tolerance > 0.6
    assert got.status == "ok", where
    assert got.watermark == "survives-deletion"


def test_interleaves_the_control_replicas(cjk_prose):
    r = veilmark.embed(cjk_prose, "control-spread", ecc="Q", password="k")
    c = [ord(ch) for ch in r.text]
    runs = scan_carrier_runs(c)
    control_at = []
    for run in runs:
        b = carrier_to_bytes(run.points, "standard")
        if b and len(b) == 5 and b[0] == 0xFF:
            control_at.append(run.at / len(c))
    assert len(control_at) >= 2
    # Spread across the document, not bunched into its opening fraction.
    assert max(control_at) - min(control_at) > 0.4


def test_reports_damage_honestly_once_too_much_is_gone(cjk_prose):
    r = veilmark.embed(cjk_prose, "too-much-gone", ecc="L", password="k")
    chars = list(r.text)
    kept = "".join(chars[: int(len(chars) * 0.35)])
    assert veilmark.extract(kept, password="k").status in ("damaged", "none")


def test_distinguishes_absent_locked_and_correct(prose):
    """The thing a plain XOR scheme cannot do."""
    assert veilmark.extract(prose).status == "none"
    r = veilmark.embed(prose, "secret", password="right")
    assert veilmark.extract(r.text, password="wrong").status == "locked"
    no_pw = veilmark.extract(r.text)
    assert no_pw.status == "locked"
    assert no_pw.needs_password is True
    assert veilmark.extract(r.text, password="right").status == "ok"


def test_re_embedding_replaces_rather_than_stacks(prose):
    one = veilmark.embed(prose, "first", password="k").text
    two = veilmark.embed(one, "second", password="k").text
    assert veilmark.extract(two, password="k").watermark == "second"
    assert veilmark.remove(two) == prose


def test_a_fresh_salt_per_embed(prose):
    a = veilmark.embed(prose, "same", password="k")
    b = veilmark.embed(prose, "same", password="k")
    assert a.text != b.text


def test_detect_reports_the_shape_without_the_password(prose):
    r = veilmark.embed(prose, "inspect-me", password="k", ecc="Q")
    d = veilmark.detect(r.text)
    assert d.status == "recoverable"
    assert d.encrypted is True
    assert d.shards_found == d.k + d.m
    assert d.lost == 0
    assert veilmark.detect(prose).status == "none"


def test_markdown_structure_is_preserved_by_default():
    md = (
        "A [link](http://example.com/a?b=1) and `code $x$ span` and:\n\n"
        "```js\nlet v = 1\n```\n\nDone here."
    )
    r = veilmark.embed(md, "md-safe", password="k")
    assert "](http://example.com/a?b=1)" in r.text
    assert "`code $x$ span`" in r.text
    assert "let v = 1" in r.text
    assert veilmark.extract(r.text, password="k").watermark == "md-safe"


def test_block_markers_stay_intact_end_to_end():
    md = "\n".join(
        [
            "# Heading",
            "",
            "- item one, and then some",
            "- item two, and then some",
            "",
            "1. first, with words",
            "2. second, with words",
            "",
            "> quoted, at some length",
            "",
            "| a | b |",
            "| - | - |",
            "",
            "---",
            "",
            "End of the document here.",
        ]
    )
    r = veilmark.embed(md, "md-blocks", password="k")
    for frag in [
        "# Heading",
        "- item one",
        "- item two",
        "1. first",
        "2. second",
        "> quoted",
        "| a | b |",
        "| - | - |",
        "\n---\n",
    ]:
        assert frag in r.text, frag
    assert veilmark.extract(r.text, password="k").watermark == "md-blocks"


def test_rejects_an_empty_mark_and_an_over_long_one(prose):
    with pytest.raises(veilmark.EmptyWatermarkError):
        veilmark.embed(prose, "")
    with pytest.raises(veilmark.UnknownAlphabetError):
        veilmark.embed(prose, "x", alphabet="nope")

    # 5000 identical characters is NOT too long -- deflate takes it to a few dozen bytes, and
    # refusing it would be the compression layer failing to do its job.
    repetitive = "x" * 5000
    r = veilmark.embed(prose, repetitive)
    assert r.stats.compressed == "deflate"
    assert veilmark.extract(r.text).watermark == repetitive

    # Incompressible bytes of the same size genuinely don't fit.
    seed = 1
    chars = []
    for _ in range(5000):
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        chars.append(chr(33 + seed % 90))
    with pytest.raises(veilmark.WatermarkTooLongError):
        veilmark.embed(prose, "".join(chars))


class TestWidthChannel:
    def test_the_fingerprint_survives_stripping_every_invisible_character(self, punctuated):
        """Stripping every format character is the one move that destroys the
        primary carrier outright. The width channel can't rebuild the mark at that
        bandwidth, but it survives -- so the text is still provably a marked copy,
        and the fingerprint says which one."""
        a = veilmark.embed(punctuated, "copy-for-alice", width="punct", password="k")
        b = veilmark.embed(punctuated, "copy-for-bob", width="punct", password="k")
        assert a.stats.width_bytes > 0
        assert a.stats.width_switched > 0

        scrubbed = CARRIER_RE.sub("", a.text)
        assert not CARRIER_RE.search(scrubbed)

        d = veilmark.detect(scrubbed)
        assert d.status == "scrubbed"
        assert len(d.fingerprint) == a.stats.width_bytes * 2
        assert veilmark.extract(scrubbed, password="k").status == "scrubbed"
        # Different copies fingerprint differently -- that is what makes them distinguishable.
        assert veilmark.detect(CARRIER_RE.sub("", b.text)).fingerprint != d.fingerprint

    def test_cross_checks_the_two_channels_when_both_survive(self, punctuated):
        a = veilmark.embed(punctuated, "copy-a", width="punct", password="k")
        b = veilmark.embed(punctuated, "copy-b", width="punct", password="k")
        ok = veilmark.extract(a.text, password="k")
        assert ok.status == "ok"
        assert ok.fingerprint_matches is True

        # Splice copy A's invisible mark onto copy B's body (which keeps B's width switches). The
        # watermark still decodes -- but the two channels now describe different copies, and
        # saying so is the point: an unauthenticated scheme would report this as a clean read
        # of copy A.
        frankenstein = veilmark.remove(b.text) + "".join(INVISIBLE_RUN_RE.findall(a.text))
        mixed = veilmark.extract(frankenstein, password="k")
        assert mixed.status == "ok"
        assert mixed.watermark == "copy-a"
        assert b.stats.width_switched > 0
        assert mixed.fingerprint_matches is False

    def test_a_host_too_small_for_the_channel_simply_skips_it(self):
        r = veilmark.embed("short, text.", "tiny", width="punct")
        assert r.stats.width_capacity_bytes == 0
        assert r.stats.width_bytes == 0
        assert veilmark.extract(r.text).watermark == "tiny"
