"""
The game's packet format: one request in, one answer out, and the step that
turns an answer's session key into the next request's.

A REQUEST, before base64
------------------------
    4 bytes    the header's length, little-endian (164)
    164 bytes  the header (below)
    n bytes    the body: MessagePack behind its own 4-byte length, padded
               (PKCS#7) and encrypted with AES-256-CBC
    32 bytes   the AES key for that body, new for every request

The header, by offset:

    0-51     a fixed start, the same for everyone
    52-67    the session key (SID) for THIS request
    68-83    the device's id; the AES IV is made from it too
    84-115   random, new for every request
    116-163  the account's own login material

An ANSWER is simpler: base64 of (encrypted body + its 32-byte key), with the
same IV.

Only offsets and lengths live in this file. The header itself is part of the
account's secret (account.py) and is never committed.

`msgpack` and `cryptography` are imported inside the functions, so importing
this module costs nothing and works where they aren't installed.
"""

import base64
import hashlib
import os
import struct

HEADER_BYTES = 164
SID_AT = slice(52, 68)
DEVICE_AT = slice(68, 84)
RANDOM_AT = slice(84, 116)
KEY_BYTES = 32
BLOCK_BYTES = 16

# Mixed into every SID step. The game's client carries it, so it is the same
# for every player and is not a secret of our account.
SID_SALT = b"co!=Y;(UQCGxJ_n82"


class BadPacket(Exception):
    """An answer that can't be read. Says why, never what was in it."""


def next_sid(server_sid):
    """The 16-byte key for the next request, from the `sid` in an answer.

    The game hashes the sid's TEXT: hex-decoding it first gives a different
    key, and the next request is refused with code 217.
    """
    # MD5 because the game uses it. Nothing here relies on it being strong.
    return hashlib.md5(server_sid.encode("ascii") + SID_SALT, usedforsecurity=False).digest()


def _cipher(key, header):
    from cryptography.hazmat.primitives.ciphers import (  # pylint: disable=import-outside-toplevel
        Cipher, algorithms, modes,
    )
    # The IV is TEXT: the first 16 hex characters of the device id, which
    # cover its first 8 bytes.
    iv = bytes(header[DEVICE_AT]).hex()[:BLOCK_BYTES].encode("ascii")
    return Cipher(algorithms.AES(key), modes.CBC(iv))


def _seal(payload, header):
    """`payload` as an encrypted body with its key on the end."""
    import msgpack  # pylint: disable=import-outside-toplevel
    from cryptography.hazmat.primitives import padding  # pylint: disable=import-outside-toplevel

    packed = msgpack.packb(payload, use_bin_type=True)
    padder = padding.PKCS7(BLOCK_BYTES * 8).padder()
    plain = padder.update(struct.pack("<I", len(packed)) + packed) + padder.finalize()
    key = os.urandom(KEY_BYTES)
    encryptor = _cipher(key, header).encryptor()
    return encryptor.update(plain) + encryptor.finalize() + key


def _unseal(body, header):
    """The reverse of _seal()."""
    import msgpack  # pylint: disable=import-outside-toplevel
    from cryptography.hazmat.primitives import padding  # pylint: disable=import-outside-toplevel

    # At least one block and the key, and whole blocks only.
    if len(body) < BLOCK_BYTES + KEY_BYTES or (len(body) - KEY_BYTES) % BLOCK_BYTES:
        raise BadPacket("wrong length")
    decryptor = _cipher(body[-KEY_BYTES:], header).decryptor()
    padded = decryptor.update(body[:-KEY_BYTES]) + decryptor.finalize()
    unpadder = padding.PKCS7(BLOCK_BYTES * 8).unpadder()
    plain = unpadder.update(padded) + unpadder.finalize()
    if len(plain) < 4 or struct.unpack_from("<I", plain)[0] != len(plain) - 4:
        raise BadPacket("wrong inner length")
    # strict_map_key=False: the game may use numbers as keys.
    return msgpack.unpackb(plain[4:], raw=False, strict_map_key=False)


def encode_request(header, sid, payload):
    """The POST body for one request. `header` is the account's captured one;
    it is copied, never changed."""
    stamped = bytearray(header)
    stamped[SID_AT] = sid
    stamped[RANDOM_AT] = os.urandom(RANDOM_AT.stop - RANDOM_AT.start)
    wire = struct.pack("<I", len(stamped)) + bytes(stamped) + _seal(payload, stamped)
    return base64.b64encode(wire)


def decode_answer(raw, header):
    """An answer's HTTP body as the dict inside it. Raises BadPacket for
    anything else, so a caller has one exception to handle."""
    try:
        answer = _unseal(base64.b64decode(raw.strip(), validate=True), header)
    except BadPacket:
        raise
    except Exception as error:
        # `from None`: the original can quote the bytes it choked on.
        raise BadPacket(type(error).__name__) from None
    if not isinstance(answer, dict):
        raise BadPacket("not an object")
    return answer
