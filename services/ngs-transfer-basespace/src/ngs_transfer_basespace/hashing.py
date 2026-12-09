"""Checksums computed while streaming: MD5, S3 CRC64NVME, and the source's S3 ETag."""

from __future__ import annotations

import base64
import hashlib
import math

from awscrt import checksums

MIB = 1024 * 1024
MIN_PART = 5 * MIB  # S3 minimum part size (except the last part)


class Crc64Nvme:
    """Running CRC64NVME, in the base64 form S3 uses for x-amz-checksum-crc64nvme."""

    def __init__(self) -> None:
        self.value = 0

    def update(self, data: bytes) -> None:
        self.value = checksums.crc64nvme(data, self.value)

    def b64(self) -> str:
        return base64.b64encode(self.value.to_bytes(8, "big")).decode()


def crc64nvme_b64(data: bytes) -> str:
    c = Crc64Nvme()
    c.update(data)
    return c.b64()


def parse_etag(etag: str | None) -> tuple[str, int | None] | None:
    """'"abc-3"' -> ('abc', 3); '"abc"' -> ('abc', None); None/'' -> None."""
    if not etag:
        return None
    etag = etag.strip().strip('"').lower()
    if "-" in etag:
        digest, _, parts = etag.partition("-")
        return digest, int(parts)
    return etag, None


def candidate_part_sizes(size: int, parts: int, max_candidates: int = 4) -> list[int]:
    """Whole-MiB part sizes that split `size` bytes into exactly `parts` parts.

    Upload tools use MiB-multiple part sizes (BaseSpace CLI: 5 MiB). Returns [] when the
    answer is too ambiguous to check cheaply (more than `max_candidates` sizes fit).
    """
    if parts < 1 or size < 0:
        return []
    if parts == 1:
        return [max(size, 1)]
    # ceil(size / p) == parts  <=>  size / parts <= p < size / (parts - 1)
    p = max(MIN_PART, math.ceil(size / parts / MIB) * MIB)
    found: list[int] = []
    while p * (parts - 1) < size:
        found.append(p)
        if len(found) > max_candidates:
            return []
        p += MIB
    return found


class _PartHasher:
    def __init__(self, part_size: int) -> None:
        self.part_size = part_size
        self.current = hashlib.md5(usedforsecurity=False)
        self.filled = 0
        self.digests: list[bytes] = []

    def update(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            take = min(len(view), self.part_size - self.filled)
            self.current.update(view[:take])
            self.filled += take
            view = view[take:]
            if self.filled == self.part_size:
                self.digests.append(self.current.digest())
                self.current = hashlib.md5(usedforsecurity=False)
                self.filled = 0

    def etag(self) -> tuple[str, int]:
        digests = list(self.digests)
        if self.filled or not digests:
            # Last partial part; or an empty object, which is uploaded as one empty part.
            digests.append(self.current.digest())
        return hashlib.md5(b"".join(digests), usedforsecurity=False).hexdigest(), len(digests)


class SourceEtagCheck:
    """Recomputes the source object's S3 ETag from the streamed bytes.

    BaseSpace serves files from S3; the GET response's ETag is either a plain MD5
    (single PUT) or md5(concat(part md5s))-N (multipart). For multipart, the part size
    isn't known, so each plausible whole-MiB size is tried in parallel.

    result():
      True   matches
      False  definite mismatch (plain MD5, or a single-part ETag): the bytes are wrong
      None   couldn't verify (no ETag, too many candidate part sizes, or no candidate matched)
    """

    def __init__(self, etag: str | None, size: int) -> None:
        parsed = parse_etag(etag)
        self.expected: str | None = None
        self.parts: int | None = None
        self.hashers: list[_PartHasher] = []
        if parsed is None:
            return
        self.expected, self.parts = parsed
        if self.parts is not None:
            self.hashers = [_PartHasher(p) for p in candidate_part_sizes(size, self.parts)]

    def update(self, data: bytes) -> None:
        for h in self.hashers:
            h.update(data)

    def result(self, full_md5_hex: str) -> bool | None:
        if self.expected is None:
            return None
        if self.parts is None:
            return full_md5_hex == self.expected
        for h in self.hashers:
            digest, n = h.etag()
            if n == self.parts and digest == self.expected:
                return True
        # A single-part ETag has only one possible value, so a miss is a real mismatch.
        if self.parts == 1 and self.hashers:
            return False
        return None
