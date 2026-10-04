"""Authenticated file encryption for backups.

AES-256-GCM in 1 MiB chunks, key derived from a passphrase with scrypt. Every chunk carries its
index, so chunks can't be reordered or dropped, and the stream ends with an empty chunk marked
final, so a truncated file is reported instead of silently restored short.

Layout: "HALV" | version (1 byte) | salt (16) | nonce prefix (8) | chunks...
Chunk:  ciphertext length (4 bytes, big-endian) | ciphertext (plaintext + 16-byte tag)

Also usable on its own:  python -m media_analyzer.storage.vault decrypt <file.enc> <output>
"""
import os
import struct
import sys
from collections.abc import Iterable, Iterator

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"HALV"
VERSION = 1
CHUNK = 1 << 20
TAG = 16
HEADER = struct.Struct(">4sB16s8s")
LENGTH = struct.Struct(">I")
SUFFIX = ".enc"


class VaultError(ValueError):
    pass


def _key(passphrase: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=1 << 15, r=8, p=1).derive(passphrase.encode("utf-8"))


def _nonce(prefix: bytes, index: int) -> bytes:
    return prefix + struct.pack(">I", index)


def _aad(index: int, final: bool) -> bytes:
    return struct.pack(">I?", index, final)


def _reblock(chunks: Iterable[bytes], size: int = CHUNK) -> Iterator[bytes]:
    """Regroup arbitrary-sized pieces into full blocks; the last one may be shorter, never empty."""
    buf = bytearray()
    for piece in chunks:
        buf += piece
        while len(buf) >= size:
            yield bytes(buf[:size])
            del buf[:size]
    if buf:
        yield bytes(buf)


class _Reader:
    def __init__(self, chunks: Iterable[bytes]):
        self._it = iter(chunks)
        self._buf = bytearray()

    def take(self, n: int) -> bytes:
        while len(self._buf) < n:
            try:
                self._buf += next(self._it)
            except StopIteration:
                break
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out


def encrypt(chunks: Iterable[bytes], passphrase: str) -> Iterator[bytes]:
    salt, prefix = os.urandom(16), os.urandom(8)
    aes = AESGCM(_key(passphrase, salt))
    yield HEADER.pack(MAGIC, VERSION, salt, prefix)
    index = 0
    for block in _reblock(chunks):
        ct = aes.encrypt(_nonce(prefix, index), block, _aad(index, False))
        yield LENGTH.pack(len(ct)) + ct
        index += 1
    ct = aes.encrypt(_nonce(prefix, index), b"", _aad(index, True))
    yield LENGTH.pack(len(ct)) + ct


def decrypt(chunks: Iterable[bytes], passphrase: str) -> Iterator[bytes]:
    reader = _Reader(chunks)
    head = reader.take(HEADER.size)
    if len(head) < HEADER.size or head[:4] != MAGIC:
        raise VaultError("Not a file encrypted by Media Analyzer")
    _, version, salt, prefix = HEADER.unpack(head)
    if version != VERSION:
        raise VaultError(f"Unsupported encryption format version {version}")
    aes = AESGCM(_key(passphrase, salt))
    index = 0
    while True:
        raw = reader.take(LENGTH.size)
        if len(raw) < LENGTH.size:
            raise VaultError("File is truncated")
        (n,) = LENGTH.unpack(raw)
        if n < TAG or n > CHUNK + TAG:
            raise VaultError("File is corrupted")
        ct = reader.take(n)
        if len(ct) < n:
            raise VaultError("File is truncated")
        # An empty chunk only ever appears as the final marker.
        final = n == TAG
        try:
            block = aes.decrypt(_nonce(prefix, index), ct, _aad(index, final))
        except InvalidTag:
            raise VaultError("Wrong passphrase, or the file was modified" if index == 0 else "File is corrupted") from None
        if final:
            if reader.take(1):
                raise VaultError("Unexpected data after the end of the file")
            return
        yield block
        index += 1


def _read_file(path: str) -> Iterator[bytes]:
    with open(path, "rb") as f:
        while piece := f.read(CHUNK):
            yield piece


def main(argv: list[str]) -> int:
    import getpass

    if len(argv) != 3 or argv[0] not in ("encrypt", "decrypt"):
        print("usage: python -m media_analyzer.storage.vault (encrypt|decrypt) <input> <output>", file=sys.stderr)
        return 2
    mode, src, dest = argv
    passphrase = getpass.getpass("Passphrase: ")
    if mode == "encrypt" and passphrase != getpass.getpass("Repeat passphrase: "):
        print("Passphrases do not match", file=sys.stderr)
        return 1
    work = encrypt if mode == "encrypt" else decrypt
    try:
        with open(dest, "wb") as out:
            for piece in work(_read_file(src), passphrase):
                out.write(piece)
    except VaultError as e:
        os.unlink(dest)
        print(f"Failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
