# Security Policy

## Reporting a vulnerability

Please report security issues privately through
[GitHub Security Advisories](https://github.com/jiangmuran/veilmark/security/advisories/new)
rather than in a public issue.

Include what you found, how to reproduce it, and what you think the impact is.
You can expect an initial response within a week.

## What is in scope

- Recovering a watermark without the password
- Distinguishing "wrong password" from "altered payload" (the two must be
  indistinguishable)
- Forging a mark that authenticates under a password you don't know
- Forging a width-channel fingerprint that matches a payload it wasn't taken from
- Making `remove()` corrupt legitimate text, or `embed()` corrupt the host
- Crashes or unbounded resource use from untrusted input to `extract()` or
  `detect()`

## What is not in scope

These are documented limits, not vulnerabilities:

- **Anyone can strip the mark.** `remove()` is public API. veilmark protects
  against incidental damage, not a determined adversary. This is stated plainly in
  the README and is not a bug.
- **Unencrypted marks are readable.** With `password=''` the payload is obfuscated,
  not protected. That is the documented behaviour of that setting.
- **Channels that strip format characters destroy the carrier.** That is what the
  width channel and the `'scrubbed'` status exist to handle.
- **Traffic analysis of mark length.** The number of inserted characters reveals
  roughly how long the payload is. Compression and padding to shard boundaries
  blur this but do not hide it.

## Cryptographic design notes

For reviewers, the choices most likely to raise an eyebrow, and why they are what
they are:

**A fixed all-zero GCM nonce.** Safe here and only here: the key is derived from a
fresh random 8-byte salt for every single message, so no `(key, nonce)` pair is
ever reused. Skipping the nonce buys back 12 bytes of payload in a format where
capacity is genuinely tight. If key derivation ever becomes cacheable, the nonce
must become random in the same change.

**A 64-bit tag by default.** Also a capacity decision. 64 bits of authentication
is adequate for this threat model — an attacker gets one shot at a forgery per
document, not an online oracle. `tag_bits=128` is available and interoperable.

**The tag length is not in the header.** Key derivation is the expensive part
(200 000 PBKDF2 rounds), so veilmark derives once and tries both lengths, letting
GCM reject the wrong one. This preserves the "only the password is ever needed to
decode" property without spending a header bit.

**PBKDF2 rather than Argon2 or scrypt.** PBKDF2-SHA256 is in the Python standard
library and in every browser's WebCrypto, which is what lets the two
implementations interoperate with no shared dependency. 200 000 rounds is at the
upper end of common guidance for PBKDF2-SHA256. A memory-hard KDF would be
stronger against dedicated hardware; that trade was made knowingly in favour of a
format that works identically in both runtimes.

**CRC8 on the control frame is not a security control.** It catches transmission
damage so the decoder doesn't act on garbage parameters. Authenticity comes from
the AEAD tag alone.
