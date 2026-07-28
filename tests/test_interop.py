"""Cross-implementation tests against the JavaScript reference implementation.

The wire format is the contract: a mark written by one implementation must be
readable by the other, byte for byte, with nothing shared but the password. These
tests shell out to Node and skip when it (or the reference source) is absent, so
the suite stays green for anyone who only has Python.

Point ``VEILMARK_JS_SRC`` at the directory holding ``textWatermark.js``,
``carrier.js``, ``rs.js`` and ``widthChannel.js``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import veilmark

JS_SRC = os.environ.get("VEILMARK_JS_SRC")
REQUIRED = ("textWatermark.js", "carrier.js", "rs.js", "widthChannel.js")

pytestmark = pytest.mark.interop


def _js_available() -> bool:
    if not JS_SRC or shutil.which("node") is None:
        return False
    d = Path(JS_SRC)
    return all((d / name).is_file() for name in REQUIRED)


needs_js = pytest.mark.skipif(
    not _js_available(),
    reason="set VEILMARK_JS_SRC to the reference JS directory and install node",
)

# The request arrives on stdin rather than in argv: `node -e` leaves no script path in
# process.argv, so the indices shift, and a marked document can outgrow the command-line
# length limit anyway.
_DRIVER = """
import { embed, extract } from '__SRC__/textWatermark.js'
const chunks = []
for await (const c of process.stdin) chunks.push(c)
const req = JSON.parse(Buffer.concat(chunks).toString('utf8'))
const out = req.op === 'embed'
  ? await embed(req.text, req.watermark, req.opts ?? {})
  : await extract(req.text, req.opts ?? {})
process.stdout.write(JSON.stringify(out))
"""


def _run_js(request: dict) -> dict:
    driver = _DRIVER.replace("__SRC__", Path(JS_SRC).resolve().as_uri())
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", driver],
        input=json.dumps(request),
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError(f"node failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


HOST = (
    "Chapter one opens on a quiet harbour, where the tide keeps its own schedule."
    " The second paragraph wanders inland, past orchards and a shuttered mill."
    " A third turns back toward the water, and the light on it has changed again."
)


@needs_js
@pytest.mark.parametrize("alphabet", ["compat", "standard", "dense"])
@pytest.mark.parametrize("password", ["", "correct horse"])
def test_python_embeds_javascript_extracts(alphabet, password):
    marked = veilmark.embed(
        HOST, "cross-impl-py-to-js", alphabet=alphabet, password=password, ecc="Q"
    ).text
    got = _run_js({"op": "extract", "text": marked, "opts": {"password": password}})
    assert got["status"] == "ok"
    assert got["watermark"] == "cross-impl-py-to-js"


@needs_js
@pytest.mark.parametrize("alphabet", ["compat", "standard", "dense"])
@pytest.mark.parametrize("password", ["", "correct horse"])
def test_javascript_embeds_python_extracts(alphabet, password):
    made = _run_js(
        {
            "op": "embed",
            "text": HOST,
            "watermark": "cross-impl-js-to-py",
            "opts": {"alphabet": alphabet, "password": password, "ecc": "Q"},
        }
    )
    got = veilmark.extract(made["text"], password=password)
    assert got.status == "ok"
    assert got.watermark == "cross-impl-js-to-py"


@needs_js
def test_the_128_bit_tag_interoperates():
    marked = veilmark.embed(HOST, "wide-tag", password="k", tag_bits=128).text
    got = _run_js({"op": "extract", "text": marked, "opts": {"password": "k"}})
    assert got["watermark"] == "wide-tag"


@needs_js
def test_deflate_payloads_interoperate():
    """zlib raw-deflate and CompressionStream('deflate-raw') must produce streams
    the other side can inflate -- the flag bit says only that deflate ran, not
    which encoder produced it."""
    mark = "repeat " * 200
    marked = veilmark.embed(HOST, mark, password="k").text
    got = _run_js({"op": "extract", "text": marked, "opts": {"password": "k"}})
    assert got["watermark"] == mark

    made = _run_js({"op": "embed", "text": HOST, "watermark": mark, "opts": {"password": "k"}})
    assert veilmark.extract(made["text"], password="k").watermark == mark


@needs_js
def test_the_width_fingerprint_agrees_across_implementations():
    host = (
        "Q1 notes, for the record: revenue up 23%; margin at 41%. Read on."
        " Channel mix changed; online > offline now. Next: cut delivery cost, lift repeat rate."
        " Appendix (A) lists per-region detail, so read it before the meeting, please, thanks!"
    )
    marked = veilmark.embed(host, "fp-check", width="punct", password="k").text
    got = _run_js({"op": "extract", "text": marked, "opts": {"password": "k"}})
    assert got["watermark"] == "fp-check"
    assert got["fingerprintMatches"] is True
