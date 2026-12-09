import hashlib
import os

from ngs_transfer_basespace.hashing import (
    MIB,
    SourceEtagCheck,
    candidate_part_sizes,
    crc64nvme_b64,
    parse_etag,
)


def multipart_etag(data: bytes, part: int) -> str:
    digests = [hashlib.md5(data[i : i + part]).digest() for i in range(0, len(data), part)]
    return f'"{hashlib.md5(b"".join(digests)).hexdigest()}-{len(digests)}"'


def feed(check: SourceEtagCheck, data: bytes, chunk: int = 777_777) -> None:
    for i in range(0, len(data), chunk):
        check.update(data[i : i + chunk])


def test_crc64nvme_matches_s3():
    # Value S3 (LocalStack) returned for PutObject of b"hello\n" with CRC64NVME.
    assert crc64nvme_b64(b"hello\n") == "akP7S61aVgc="


def test_parse_etag():
    assert parse_etag('"ABC-3"') == ("abc", 3)
    assert parse_etag("abc") == ("abc", None)
    assert parse_etag(None) is None


def test_candidates_bracket_the_part_count():
    size = 838_724_859  # real BaseSpace FASTQ, uploaded in 5 MiB parts (160 parts)
    assert 5 * MIB in candidate_part_sizes(size, 160)
    assert candidate_part_sizes(100, 1) == [100]
    assert candidate_part_sizes(12 * MIB, 2) == []  # 6..11 MiB all fit: too ambiguous


def test_multipart_etag_verified():
    data = os.urandom(12 * MIB + 123)
    check = SourceEtagCheck(multipart_etag(data, 5 * MIB), len(data))
    feed(check, data)
    assert check.result(hashlib.md5(data).hexdigest()) is True


def test_single_part_etag_mismatch_is_definite():
    data = os.urandom(1000)
    etag = multipart_etag(data, 5 * MIB)  # "<md5 of md5>-1"
    corrupt = data[:-1] + bytes([data[-1] ^ 0xFF])  # always differs from data
    check = SourceEtagCheck(etag, len(data))
    feed(check, corrupt)
    assert check.result(hashlib.md5(corrupt).hexdigest()) is False


def test_plain_md5_etag():
    data = b"hello"
    check = SourceEtagCheck(hashlib.md5(data).hexdigest(), len(data))
    feed(check, data)
    assert check.result(hashlib.md5(data).hexdigest()) is True


def test_unknown_part_size_is_unverified_not_failed():
    data = os.urandom(12 * MIB)
    check = SourceEtagCheck(multipart_etag(data, 7_000_000), len(data))  # non-MiB parts
    feed(check, data)
    assert check.result(hashlib.md5(data).hexdigest()) is None


def test_empty_object_single_part_etag():
    # Real case: an empty qsub.stdout.txt in BaseSpace has ETag md5(md5(b""))-1.
    check = SourceEtagCheck('"59adb24ef3cdbe0297f05b395827453f-1"', 0)
    assert check.result(hashlib.md5(b"").hexdigest()) is True
