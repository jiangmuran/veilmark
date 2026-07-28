"""veilmark -- invisible, error-corrected, authenticated text watermarking.

Embed a recoverable mark into prose without changing how it reads::

    import veilmark

    marked = veilmark.embed(document, "issued-to:alice", password="hunter2").text
    print(veilmark.extract(marked, password="hunter2").watermark)  # issued-to:alice

See :func:`veilmark.embed`, :func:`veilmark.extract`, :func:`veilmark.detect` and
:func:`veilmark.remove`.
"""

from __future__ import annotations

from .carrier import (
    ALPHABET_NAMES,
    ALPHABETS,
    strip_carrier,
)
from .core import (
    CONTROL_BYTES,
    ECC_LEVELS,
    ECC_TOLERANCE,
    MAX_PAYLOAD_BYTES,
    SHARD_DATA_BYTES,
    SHARD_WIRE_BYTES,
    VERSION,
    DetectResult,
    EmbedResult,
    EmbedStats,
    EmptyWatermarkError,
    ExtractResult,
    UnknownAlphabetError,
    VeilmarkError,
    WatermarkTooLongError,
    auto_ecc,
    crc8,
    detect,
    embed,
    extract,
    parity_for,
    remove,
)
from .width_channel import WIDTH_SCOPES

__version__ = "1.0.0"

__all__ = [
    "ALPHABETS",
    "ALPHABET_NAMES",
    "CONTROL_BYTES",
    "ECC_LEVELS",
    "ECC_TOLERANCE",
    "MAX_PAYLOAD_BYTES",
    "SHARD_DATA_BYTES",
    "SHARD_WIRE_BYTES",
    "VERSION",
    "WIDTH_SCOPES",
    "DetectResult",
    "EmbedResult",
    "EmbedStats",
    "EmptyWatermarkError",
    "ExtractResult",
    "UnknownAlphabetError",
    "VeilmarkError",
    "WatermarkTooLongError",
    "__version__",
    "auto_ecc",
    "crc8",
    "detect",
    "embed",
    "extract",
    "parity_for",
    "remove",
    "strip_carrier",
]
