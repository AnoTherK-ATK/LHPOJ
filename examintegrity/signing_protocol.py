"""Bounded binary framing for archive signature requests and responses."""

import json
import struct

MAX_META_BYTES = 131072
MAX_PDF_BYTES = 5242880
_HEADER = struct.Struct('!II')


def _read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        part = stream.read(size - len(data))
        if not part:
            raise ValueError('Incomplete signing frame')
        data.extend(part)
    return bytes(data)


def _unique_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('Duplicate signing metadata key')
    return data


def _reject_constant(value):
    raise ValueError('Non-finite signing metadata')


def read_frame(stream):
    """Return a JSON object and PDF bytes from a binary signing stream."""
    meta_size, pdf_size = _HEADER.unpack(_read_exact(stream, _HEADER.size))
    if not 0 < meta_size <= MAX_META_BYTES or pdf_size > MAX_PDF_BYTES:
        raise ValueError('Signing frame exceeds its size limit')
    try:
        metadata = json.loads(_read_exact(stream, meta_size).decode('utf-8'), object_pairs_hook=_unique_keys,
                              parse_constant=_reject_constant)
    except (ValueError, RecursionError) as error:
        raise ValueError('Invalid signing metadata') from error
    if not isinstance(metadata, dict):
        raise ValueError('Signing metadata must be a JSON object')
    return metadata, _read_exact(stream, pdf_size)


def write_frame(stream, metadata, pdf):
    """Write metadata and PDF bytes using the same length limits as the reader."""
    if not isinstance(metadata, dict) or not isinstance(pdf, bytes):
        raise ValueError('Invalid signing frame types')
    encoded = json.dumps(metadata, separators=(',', ':'), allow_nan=False).encode('utf-8')
    if len(encoded) > MAX_META_BYTES or len(pdf) > MAX_PDF_BYTES:
        raise ValueError('Signing frame exceeds its size limit')
    stream.write(_HEADER.pack(len(encoded), len(pdf)))
    stream.write(encoded)
    stream.write(pdf)
