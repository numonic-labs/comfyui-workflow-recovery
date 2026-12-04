"""Local, zero-dependency reader for ComfyUI metadata embedded in PNG files.

ComfyUI embeds two text chunks into saved PNGs by default:
  * ``workflow`` — the UI graph (JSON)
  * ``prompt``   — the resolved API-format execution graph (JSON)

They are stored in PNG ``tEXt`` (uncompressed), ``zTXt`` (zlib-compressed), or
``iTXt`` (international, optionally compressed) chunks. This module reads all
three using only the Python standard library, so the local-first recovery path
requires no third-party dependency and never leaves the user's machine.

Reference: PNG spec (W3C) chunk layout — length(4) type(4) data(len) crc(4).
"""

from __future__ import annotations

import struct
import zlib
from typing import Dict

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# The two keywords ComfyUI writes. We also keep any other text chunks so callers
# can inspect non-standard tools (e.g. A1111 "parameters"), but only these two
# feed the ComfyUI lineage normalizer.
COMFY_KEYS = ("workflow", "prompt")

# Upper bounds on decompressed text, per chunk and per file. Real workflow and
# prompt chunks are kilobytes to a few megabytes; these stop a small crafted
# file from expanding until the ComfyUI process runs out of memory.
_MAX_INFLATED_CHUNK = 32 * 1024 * 1024
_MAX_INFLATED_TOTAL = 64 * 1024 * 1024
_MAX_INFLATE_FAILURES = 8


class NotAPngError(ValueError):
    """Raised when the supplied bytes are not a PNG image."""


def _read_text_chunks(data: bytes) -> Dict[str, str]:
    """Return a mapping of keyword -> text for all text chunks in a PNG."""
    if not data.startswith(_PNG_SIGNATURE):
        raise NotAPngError("Not a PNG file (bad signature).")

    chunks: Dict[str, str] = {}
    pos = len(_PNG_SIGNATURE)
    n = len(data)
    remaining = [_MAX_INFLATED_TOTAL]
    failures = [0]

    def inflate(compressed: bytes) -> bytes:
        # Failed attempts still cost CPU, so they are counted too: otherwise a
        # file of thousands of oversized chunks would keep the process busy.
        if failures[0] >= _MAX_INFLATE_FAILURES:
            raise ValueError("too many unreadable compressed chunks")
        try:
            out = _inflate(compressed, min(_MAX_INFLATED_CHUNK, remaining[0]))
        except Exception:
            failures[0] += 1
            raise
        remaining[0] -= len(out)
        return out

    while pos + 8 <= n:
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        ctype = data[pos + 4 : pos + 8]
        body_start = pos + 8
        body_end = body_start + length
        if body_end + 4 > n:
            break  # truncated chunk; stop gracefully

        parser = _TEXT_PARSERS.get(ctype)
        if parser is not None:
            # Every text chunk starts ``keyword\0``. Read the keyword first so a
            # repeated keyword is skipped before any decompression happens.
            raw_keyword, _, rest = data[body_start:body_end].partition(b"\x00")
            keyword = raw_keyword.decode("latin-1", "replace")
            if keyword and keyword not in chunks:
                try:
                    chunks[keyword] = parser(rest, inflate)
                except Exception:
                    # A malformed or oversized chunk must not abort the read.
                    pass

        if ctype == b"IEND":
            break
        pos = body_end + 4  # skip CRC

    return chunks


def _inflate(compressed: bytes, limit: int) -> bytes:
    """zlib-decompress ``compressed``, refusing more than ``limit`` bytes.

    A few kilobytes of zlib data can expand to gigabytes, and these files come
    from anywhere, so never call ``zlib.decompress`` on them directly.
    """
    decompressor = zlib.decompressobj()
    out = decompressor.decompress(compressed, limit + 1)
    if len(out) > limit:
        raise ValueError("compressed text chunk is larger than the limit")
    if not decompressor.eof:
        raise ValueError("compressed text chunk is truncated")
    return out


def _parse_text(rest: bytes, _inflate_fn) -> str:
    return rest.decode("utf-8", "replace")


def _parse_ztext(rest: bytes, inflate) -> str:
    if not rest:
        return ""
    # rest[0] is the compression method (0 = zlib); remainder is compressed text.
    return inflate(rest[1:]).decode("utf-8", "replace")


def _parse_itext(rest: bytes, inflate) -> str:
    # After the keyword: compression_flag(1) compression_method(1)
    #                    language_tag\0 translated_keyword\0 text
    if len(rest) < 2:
        return ""
    compression_flag = rest[0]
    # skip language tag and translated keyword (two null-terminated fields)
    _lang, _, after_lang = rest[2:].partition(b"\x00")
    _translated, _, text_bytes = after_lang.partition(b"\x00")
    if compression_flag == 1:
        text_bytes = inflate(text_bytes)
    return text_bytes.decode("utf-8", "replace")


_TEXT_PARSERS = {b"tEXt": _parse_text, b"zTXt": _parse_ztext, b"iTXt": _parse_itext}


def extract_comfy_chunks(data: bytes) -> Dict[str, str]:
    """Return only the ComfyUI ``workflow``/``prompt`` chunks that are present.

    Raises ``NotAPngError`` for non-PNG input. Returns an empty dict for a valid
    PNG that carries no ComfyUI metadata (caller decides how to surface that).
    """
    all_chunks = _read_text_chunks(data)
    return {k: all_chunks[k] for k in COMFY_KEYS if k in all_chunks}


def all_text_chunks(data: bytes) -> Dict[str, str]:
    """Return every text chunk (for diagnostics / non-ComfyUI tools)."""
    return _read_text_chunks(data)
