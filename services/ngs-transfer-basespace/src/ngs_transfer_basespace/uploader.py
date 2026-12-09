"""Stream one source file into ngs-raw: write-once, checksummed, verified on resume.

- New keys: PutObject (small) or multipart upload, always with If-None-Match: * and a
  full-object CRC64NVME that S3 verifies.
- Existing keys (HEAD finds it, or the write gets 412): re-hash the source and compare with
  the stored object's CRC64NVME. Same = skip; different = PermanentError. Never overwrite.
"""

from __future__ import annotations

import hashlib
import logging
import math
from dataclasses import dataclass
from typing import Protocol

from botocore.exceptions import ClientError

from .errors import PermanentError, TransientError
from .hashing import MIB, Crc64Nvme, SourceEtagCheck

log = logging.getLogger(__name__)

DEFAULT_PART_SIZE = 16 * MIB
MAX_PARTS = 10_000


class Readable(Protocol):
    def read(self, n: int) -> bytes: ...


@dataclass
class Source:
    """An open byte stream for one file, plus what the source says about it."""

    stream: Readable
    size: int
    etag: str | None  # ETag header from the source GET (keeps the -N part count)
    source_id: str


@dataclass
class Result:
    key: str
    size: int
    md5: str
    crc64nvme: str
    etag_verified: bool | None
    status: str  # "uploaded" | "already_present"


def part_size_for(size: int, minimum: int = DEFAULT_PART_SIZE) -> int:
    return max(minimum, math.ceil(size / (MAX_PARTS - 1) / MIB) * MIB)


def _code(e: ClientError) -> str:
    return str(e.response.get("Error", {}).get("Code", ""))


def _status(e: ClientError) -> int:
    return int(e.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0))


class Hashes:
    def __init__(self, src: Source) -> None:
        self.md5 = hashlib.md5(usedforsecurity=False)
        self.crc = Crc64Nvme()
        self.etag = SourceEtagCheck(src.etag, src.size)
        self.count = 0

    def update(self, data: bytes) -> None:
        self.md5.update(data)
        self.crc.update(data)
        self.etag.update(data)
        self.count += len(data)


def _read_exact(stream: Readable, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.read(min(n - len(buf), 8 * MIB))
        if not chunk:
            break
        buf += chunk
    return bytes(buf)


class Uploader:
    def __init__(self, s3, bucket: str, part_size: int = DEFAULT_PART_SIZE) -> None:
        self.s3 = s3
        self.bucket = bucket
        self.min_part_size = part_size

    # --- public ------------------------------------------------------------------------

    def head(self, key: str) -> dict | None:
        try:
            return self.s3.head_object(Bucket=self.bucket, Key=key, ChecksumMode="ENABLED")
        except ClientError as e:
            if _status(e) == 404 or _code(e) in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def transfer(self, key: str, src: Source) -> Result:
        existing = self.head(key)
        if existing is not None:
            return self._verify_existing(key, src, existing)
        if src.size <= self._part_size(src.size):
            return self._put(key, src)
        return self._multipart(key, src)

    # --- paths -------------------------------------------------------------------------

    def _part_size(self, size: int) -> int:
        return part_size_for(size, self.min_part_size)

    def _finish(self, key: str, src: Source, h: Hashes, status: str) -> Result:
        if h.count != src.size:
            raise TransientError(f"{key}: read {h.count} bytes, source says {src.size}")
        md5 = h.md5.hexdigest()
        verified = h.etag.result(md5)
        if verified is False:
            raise TransientError(f"{key}: bytes don't match the source ETag {src.etag}")
        return Result(key, src.size, md5, h.crc.b64(), verified, status)

    def _verify_existing(self, key: str, src: Source, existing: dict) -> Result:
        h = Hashes(src)
        while chunk := src.stream.read(8 * MIB):
            h.update(chunk)
        result = self._finish(key, src, h, "already_present")
        stored = existing.get("ChecksumCRC64NVME")
        if existing.get("ContentLength") != src.size or stored != result.crc64nvme:
            raise PermanentError(
                f"{key} already exists with different content "
                f"(size {existing.get('ContentLength')}, crc64nvme {stored}); not overwriting"
            )
        log.info("already present", extra={"key": key})
        return result

    def _metadata(self, src: Source) -> dict[str, str]:
        return {"source-id": src.source_id, "source-etag": (src.etag or "").strip('"')}

    def _put(self, key: str, src: Source) -> Result:
        h = Hashes(src)
        data = _read_exact(src.stream, src.size)
        h.update(data)
        if src.stream.read(1):
            raise TransientError(f"{key}: source returned more than {src.size} bytes")
        result = self._finish(key, src, h, "uploaded")
        try:
            self.s3.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=data,
                IfNoneMatch="*",
                ChecksumAlgorithm="CRC64NVME",
                ChecksumCRC64NVME=result.crc64nvme,
                Metadata=self._metadata(src),
            )
        except ClientError as e:
            if _status(e) == 412:
                return self._compare_after_conflict(key, result)
            raise
        return result

    def _multipart(self, key: str, src: Source) -> Result:
        part_size = self._part_size(src.size)
        upload_id = self.s3.create_multipart_upload(
            Bucket=self.bucket,
            Key=key,
            ChecksumAlgorithm="CRC64NVME",
            ChecksumType="FULL_OBJECT",
            Metadata=self._metadata(src),
        )["UploadId"]
        try:
            h = Hashes(src)
            parts = []
            number = 1
            while chunk := _read_exact(src.stream, part_size):
                h.update(chunk)
                part_crc = Crc64Nvme()
                part_crc.update(chunk)
                r = self.s3.upload_part(
                    Bucket=self.bucket,
                    Key=key,
                    UploadId=upload_id,
                    PartNumber=number,
                    Body=chunk,
                    ChecksumAlgorithm="CRC64NVME",
                    ChecksumCRC64NVME=part_crc.b64(),
                )
                parts.append(
                    {"PartNumber": number, "ETag": r["ETag"], "ChecksumCRC64NVME": part_crc.b64()}
                )
                number += 1
            result = self._finish(key, src, h, "uploaded")
            try:
                self.s3.complete_multipart_upload(
                    Bucket=self.bucket,
                    Key=key,
                    UploadId=upload_id,
                    MultipartUpload={"Parts": parts},
                    ChecksumType="FULL_OBJECT",
                    ChecksumCRC64NVME=result.crc64nvme,
                    MpuObjectSize=src.size,
                    IfNoneMatch="*",
                )
            except ClientError as e:
                if _status(e) == 412:
                    self._abort(key, upload_id)
                    return self._compare_after_conflict(key, result)
                raise
            return result
        except BaseException:
            self._abort(key, upload_id)
            raise

    def _abort(self, key: str, upload_id: str) -> None:
        try:
            self.s3.abort_multipart_upload(Bucket=self.bucket, Key=key, UploadId=upload_id)
        except ClientError as e:
            if _code(e) != "NoSuchUpload":  # already completed or aborted
                log.warning("abort failed", extra={"key": key, "error": str(e)})

    def _compare_after_conflict(self, key: str, ours: Result) -> Result:
        """Someone wrote the key between our HEAD and our write (412)."""
        existing = self.head(key) or {}
        if (
            existing.get("ContentLength") == ours.size
            and existing.get("ChecksumCRC64NVME") == ours.crc64nvme
        ):
            ours.status = "already_present"
            return ours
        raise PermanentError(f"{key} was written concurrently with different content")
