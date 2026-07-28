# Contributing

Thanks for taking an interest. This document covers the things that are specific
to veilmark; everything else is ordinary GitHub practice.

## Setup

```bash
git clone https://github.com/jiangmuran/veilmark
cd veilmark
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

## The wire format is a contract

veilmark shares its format with the JavaScript reference implementation in
[jmr-typebox](https://github.com/jiangmuran/jmr-typebox). A mark written by either
one must be readable by the other.

That means **any change to the bytes on the wire is a breaking change** and needs
the same change on both sides. In practice this covers:

- the carrier alphabets and their code points
- the frame layout (`[idx][12 bytes]`, `[0xFF][flags][k][m][crc8]`)
- the flag bits, the shard size, the control tag
- the KDF, its iteration count, the cipher, the salt length, the nonce
- the width-channel frame and its magic byte

If you have a reason to change one of these, open an issue first. Bumping
`VERSION` is not enough on its own — the control frame carries a version nibble,
but old readers reject unknown versions rather than adapting to them.

Run the cross-implementation tests before and after any change near the format:

```bash
VEILMARK_JS_SRC=../jmr-typebox/src/features/text pytest tests/test_interop.py
```

## Testing

The suite is organised by layer:

| File | Covers |
| --- | --- |
| `test_rs.py` | GF(256) arithmetic and the erasure code |
| `test_carrier.py` | Alphabets, run scanning, insertion-point selection |
| `test_width_channel.py` | The full/half-width fingerprint channel |
| `test_transforms.py` | Compression, CRC, ECC sizing |
| `test_end_to_end.py` | `embed` / `extract` / `detect` / `remove` |
| `test_cli.py` | The command line |
| `test_interop.py` | Cross-checks against the JS reference |

New behaviour needs a test that would fail without it. For the damage-tolerance
paths specifically, test **all three** regions — deleting the head, the middle and
the tail are genuinely different cases, and testing only the middle once hid a
real bug where every control replica landed in the opening fraction of the
document.

## Style

- `ruff check .` and `ruff format .` must pass.
- Comments explain *why*, not *what*. The code says what it does; a comment earns
  its place by recording a constraint, a hazard, or the reason an obvious
  alternative was rejected.
- No emoji in code, comments, output or documentation.

## Security

Please do not open a public issue for a vulnerability. See [SECURITY.md](SECURITY.md).

Two properties are load-bearing and any change touching them deserves extra
scrutiny in review:

- **The fixed nonce is only safe because the salt is fresh per message.** If you
  ever make key derivation cacheable or reuse a salt, the nonce must become random
  in the same change.
- **`'locked'` must not distinguish a wrong password from an altered payload.**
  Anything that leaks which one it was leaks information about the key.
