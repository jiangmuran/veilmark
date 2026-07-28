"""Command line interface: ``veilmark embed | extract | detect | strip``.

Text arrives on stdin or from ``--in``; the result goes to stdout or ``--out``.
Passwords come from ``--password``, ``--password-file`` or the ``VEILMARK_PASSWORD``
environment variable -- never from a positional argument, which would put the
secret in the process list.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__
from .carrier import ALPHABET_NAMES
from .core import ECC_LEVELS, VeilmarkError, detect, embed, extract, remove
from .width_channel import WIDTH_SCOPES

# Exit codes are part of the contract so shell scripts can branch on them.
EXIT_OK = 0
EXIT_ERROR = 1  # bad usage, unreadable input, mark does not fit
EXIT_NOT_FOUND = 2  # no watermark present
EXIT_DAMAGED = 3  # a mark is there but could not be rebuilt
EXIT_LOCKED = 4  # rebuilt, but the password was wrong or absent

_STATUS_EXIT = {
    "ok": EXIT_OK,
    "none": EXIT_NOT_FOUND,
    "scrubbed": EXIT_NOT_FOUND,
    "damaged": EXIT_DAMAGED,
    "corrupt": EXIT_DAMAGED,
    "locked": EXIT_LOCKED,
    "recoverable": EXIT_OK,
}


def _read_text(path: str | None) -> str:
    if path in (None, "-"):
        return sys.stdin.read()
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _write_text(path: str | None, text: str) -> None:
    if path in (None, "-"):
        sys.stdout.write(text)
        return
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _password(args: argparse.Namespace) -> str:
    if getattr(args, "password_file", None):
        with open(args.password_file, encoding="utf-8") as fh:
            return fh.read().strip("\n")
    if getattr(args, "password", None):
        return args.password
    return os.environ.get("VEILMARK_PASSWORD", "")


def _emit_json(obj: dict, stream=None) -> None:
    json.dump(obj, stream or sys.stdout, ensure_ascii=False, indent=2)
    (stream or sys.stdout).write("\n")


def _cmd_embed(args: argparse.Namespace) -> int:
    text = _read_text(args.input)
    result = embed(
        text,
        args.watermark,
        password=_password(args),
        ecc=args.ecc,
        alphabet=args.alphabet,
        tag_bits=args.tag_bits,
        width=args.width or False,
        protect_markdown=not args.no_markdown_protection,
    )
    _write_text(args.output, result.text)
    if args.stats:
        _emit_json(result.stats.as_dict(), sys.stderr)
    return EXIT_OK


def _cmd_extract(args: argparse.Namespace) -> int:
    result = extract(_read_text(args.input), password=_password(args))
    if args.json:
        _emit_json(result.as_dict())
    elif result.watermark is not None:
        print(result.watermark)
    else:
        print(f"veilmark: {result.status}", file=sys.stderr)
    return _STATUS_EXIT.get(result.status, EXIT_ERROR)


def _cmd_detect(args: argparse.Namespace) -> int:
    result = detect(_read_text(args.input))
    if args.json:
        _emit_json(result.as_dict())
    else:
        d = result.as_dict()
        width = max(len(k) for k in d)
        for key, value in d.items():
            if value not in (None, "", 0, False):
                print(f"{key.ljust(width)}  {value}")
    return _STATUS_EXIT.get(result.status, EXIT_ERROR)


def _cmd_strip(args: argparse.Namespace) -> int:
    _write_text(args.output, remove(_read_text(args.input)))
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="veilmark",
        description="Invisible, error-corrected, authenticated text watermarking.",
    )
    parser.add_argument("--version", action="version", version=f"veilmark {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_io(p, with_output=True):
        p.add_argument(
            "-i", "--in", dest="input", metavar="PATH", help="input file (default: stdin)"
        )
        if with_output:
            p.add_argument(
                "-o", "--out", dest="output", metavar="PATH", help="output file (default: stdout)"
            )

    def add_password(p):
        g = p.add_mutually_exclusive_group()
        g.add_argument("-p", "--password", help="passphrase (or set VEILMARK_PASSWORD)")
        g.add_argument("--password-file", metavar="PATH", help="read the passphrase from a file")

    p_embed = sub.add_parser("embed", help="embed a watermark into text")
    p_embed.add_argument("watermark", help="the mark to embed")
    add_io(p_embed)
    add_password(p_embed)
    p_embed.add_argument(
        "--ecc", choices=[*ECC_LEVELS, "auto"], default="auto", help="error-correction level"
    )
    p_embed.add_argument(
        "--alphabet", choices=ALPHABET_NAMES, default="standard", help="carrier alphabet"
    )
    p_embed.add_argument(
        "--tag-bits", type=int, choices=(64, 128), default=64, help="AES-GCM tag length"
    )
    p_embed.add_argument(
        "--width",
        choices=WIDTH_SCOPES,
        help="also mirror a payload fingerprint into the full/half-width channel "
        "(this visibly changes punctuation)",
    )
    p_embed.add_argument(
        "--no-markdown-protection",
        action="store_true",
        help="allow insertion inside code spans, fences and link targets",
    )
    p_embed.add_argument("--stats", action="store_true", help="print embed statistics to stderr")
    p_embed.set_defaults(func=_cmd_embed)

    p_extract = sub.add_parser("extract", help="recover the watermark from text")
    add_io(p_extract, with_output=False)
    add_password(p_extract)
    p_extract.add_argument("--json", action="store_true", help="print the full result as JSON")
    p_extract.set_defaults(func=_cmd_extract)

    p_detect = sub.add_parser("detect", help="inspect a mark without the password")
    add_io(p_detect, with_output=False)
    p_detect.add_argument("--json", action="store_true", help="print the full result as JSON")
    p_detect.set_defaults(func=_cmd_detect)

    p_strip = sub.add_parser("strip", help="remove our watermark, restoring the host text")
    add_io(p_strip)
    p_strip.set_defaults(func=_cmd_strip)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except VeilmarkError as exc:
        print(f"veilmark: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except BrokenPipeError:  # `veilmark extract | head` is not an error
        return EXIT_OK
    except OSError as exc:
        print(f"veilmark: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
