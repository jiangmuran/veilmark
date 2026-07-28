# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Because the wire format is shared with the JavaScript reference implementation,
any change to the bytes on the wire is a major version bump here and a coordinated
change there. See [CONTRIBUTING.md](CONTRIBUTING.md).

## [1.0.0] - 2026-07-28

First release. A standalone Python port of the text watermark module in
[jmr-typebox](https://github.com/jiangmuran/jmr-typebox), wire-compatible with the
JavaScript original.

### Added

- `embed()`, `extract()`, `detect()` and `remove()`
- Reed-Solomon erasure coding over GF(2^8) (systematic Cauchy construction), with
  four error-correction levels and an `auto` setting driven by document occupancy
- Three carrier alphabets — `compat`, `standard` and `dense` — identified by the
  decoder from the text alone
- PBKDF2-SHA256 (200 000 rounds) into AES-256-GCM with a per-message salt, and
  64- or 128-bit authentication tags
- Optional full/half-width fingerprint channel, surviving format-character
  stripping that destroys the primary carrier
- Markdown structure protection: code spans, fenced blocks, link targets and block
  markers are never written into
- `veilmark` command line with status-bearing exit codes
- Cross-implementation test suite against the JavaScript reference

[1.0.0]: https://github.com/jiangmuran/veilmark/releases/tag/v1.0.0
