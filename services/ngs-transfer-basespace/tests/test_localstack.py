"""Uploader + transfer against LocalStack S3 (real If-None-Match / CRC64NVME behaviour).

Uses its own throwaway versioned bucket, not ngs-raw.
"""

import io
import json
import os
import uuid

import boto3
import pytest
import requests
from fakes import FakeBaseSpace, s3_etag

from ngs_transfer_basespace.errors import PermanentError
from ngs_transfer_basespace.hashing import MIB
from ngs_transfer_basespace.ids import Overrides
from ngs_transfer_basespace.plan import plan_project
from ngs_transfer_basespace.transfer import run_plan
from ngs_transfer_basespace.uploader import Source, Uploader

EP = os.environ.get("LOCALSTACK_ENDPOINT", "http://localhost:4566")


def _up():
    try:
        return requests.get(f"{EP}/_localstack/health", timeout=2).ok
    except requests.RequestException:
        return False


pytestmark = [pytest.mark.localstack, pytest.mark.skipif(not _up(), reason="no LocalStack")]


@pytest.fixture
def s3():
    return boto3.client("s3", endpoint_url=EP, region_name="us-east-1",
                        aws_access_key_id="test", aws_secret_access_key="test")


@pytest.fixture
def bucket(s3):
    name = f"test-{uuid.uuid4().hex[:12]}"
    s3.create_bucket(Bucket=name)
    s3.put_bucket_versioning(Bucket=name, VersioningConfiguration={"Status": "Enabled"})
    yield name
    versions = s3.list_object_versions(Bucket=name)
    for v in versions.get("Versions", []) + versions.get("DeleteMarkers", []):
        s3.delete_object(Bucket=name, Key=v["Key"], VersionId=v["VersionId"])
    s3.delete_bucket(Bucket=name)


def src(data: bytes, etag_part: int = 5 * MIB) -> Source:
    return Source(io.BytesIO(data), len(data), s3_etag(data, etag_part), "f1")


def test_small_put_then_resume(s3, bucket):
    up = Uploader(s3, bucket)
    r1 = up.transfer("NGSR001/bs-run-1/a.txt", src(b"hello\n"))
    assert (r1.status, r1.crc64nvme, r1.etag_verified) == ("uploaded", "akP7S61aVgc=", True)
    r2 = up.transfer("NGSR001/bs-run-1/a.txt", src(b"hello\n"))
    assert r2.status == "already_present"
    assert r2.md5 == r1.md5


def test_existing_key_with_different_content_is_permanent_error(s3, bucket):
    up = Uploader(s3, bucket)
    up.transfer("k", src(b"one"))
    with pytest.raises(PermanentError, match="different content"):
        up.transfer("k", src(b"two"))
    assert s3.get_object(Bucket=bucket, Key="k")["Body"].read() == b"one"


def test_multipart_full_object_checksum(s3, bucket):
    data = os.urandom(11 * MIB + 5)
    up = Uploader(s3, bucket, part_size=5 * MIB)
    r = up.transfer("big.bin", src(data))
    head = s3.head_object(Bucket=bucket, Key="big.bin", ChecksumMode="ENABLED")
    assert head["ContentLength"] == len(data)
    assert head["ChecksumCRC64NVME"] == r.crc64nvme
    assert head.get("ChecksumType") == "FULL_OBJECT"
    assert r.etag_verified is True
    assert s3.list_multipart_uploads(Bucket=bucket).get("Uploads") is None
    assert up.transfer("big.bin", src(data)).status == "already_present"


def test_short_read_aborts_multipart(s3, bucket):
    data = os.urandom(11 * MIB)
    up = Uploader(s3, bucket, part_size=5 * MIB)
    short = Source(io.BytesIO(data[: 6 * MIB]), len(data), None, "f1")
    with pytest.raises(Exception, match="read"):
        up.transfer("short.bin", short)
    assert s3.list_multipart_uploads(Bucket=bucket).get("Uploads") is None
    assert up.head("short.bin") is None


def test_project_transfer_writes_manifest_last(s3, bucket):
    bs = FakeBaseSpace(datasets={
        "BSMP001_L1": {"BSMP001_S1_L001_R1_001.fastq.gz": os.urandom(6 * MIB),
                       "BSMP001_S1_L001_R2_001.fastq.gz": b"r2"},
        "Fastq Report": {"Reports/fastq_list.csv": b"csv"},
    })
    plan = plan_project(bs, "378853479", "NGSR001", Overrides())
    up = Uploader(s3, bucket, part_size=5 * MIB)
    run_plan(plan, up, bs.opener, concurrency=4, options={})
    body = s3.get_object(Bucket=bucket, Key=plan.manifest_key)["Body"].read()
    m = json.loads(body)
    assert m["run_id"] == "NGSR001" and m["source"]["type"] == "project"
    assert [f["status"] for f in m["files"]] == ["uploaded"] * 3
    assert all(f["source"]["etag_verified"] for f in m["files"])
    assert m["biosamples"] == {"BSMP001": ["BSMP001_S1_L001_R1_001.fastq.gz",
                                           "BSMP001_S1_L001_R2_001.fastq.gz"]}
    # The manifest itself is write-once.
    with pytest.raises(s3.exceptions.ClientError):
        s3.put_object(Bucket=bucket, Key=plan.manifest_key, Body=b"x", IfNoneMatch="*")


def test_existing_manifest_without_bcl_refuses_bcl_request(s3, bucket):
    from ngs_transfer_basespace.cli import check_existing_manifest

    key = "NGSR001/bs-run-1/_transfer/manifest.json"
    body = json.dumps({"transfer": {"options": {"include_bcl": False}}}).encode()
    s3.put_object(Bucket=bucket, Key=key, Body=body)
    check_existing_manifest(s3, bucket, key, include_bcl=False)
    with pytest.raises(PermanentError, match="without BCLs"):
        check_existing_manifest(s3, bucket, key, include_bcl=True)


def test_rerun_of_completed_unit_skips_source_checks(s3, bucket, monkeypatch):
    """Manifest present: exit 0 without touching BaseSpace (it may be archived by now)."""
    from ngs_transfer_basespace import cli

    key = "NGSR001/bs-project-378853479/_transfer/manifest.json"
    s3.put_object(Bucket=bucket, Key=key, Body=b'{"transfer": {"options": {}}}')

    class _Secrets:
        def get_secret_value(self, SecretId):
            return {"SecretString": "token"}

    class _NoBaseSpace:
        def __init__(self, *a, **k):
            pass

        def __getattr__(self, name):
            raise AssertionError(f"BaseSpace.{name} called")

    monkeypatch.setenv("NGS_RAW_BUCKET", bucket)
    monkeypatch.setenv("BASESPACE_SECRET_ID", "x")
    monkeypatch.setattr(cli, "aws_clients", lambda c: (s3, _Secrets()))
    monkeypatch.setattr(cli, "BaseSpace", _NoBaseSpace)
    args = ["--unit", "project", "--source-id", "378853479", "--run-id", "NGSR001",
            "--include-bcl", "true"]  # BCL flag is irrelevant for projects
    assert cli.main(args) == 0
