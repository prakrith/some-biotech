"""Run a plan: stream every file (in parallel), then write the manifest last."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime

import requests
from botocore.exceptions import ClientError

from . import __version__
from .basespace import BaseSpace, SourceFile
from .errors import PermanentError, TransientError
from .plan import FileTask, Plan
from .uploader import Result, Source, Uploader

log = logging.getLogger(__name__)

FILE_ATTEMPTS = 3

# requests/urllib3 errors embed the URL, and a presigned URL's query string is a credential.
_QUERY = re.compile(r"\?[^\s'\"]*")


def redact(text: object) -> str:
    return _QUERY.sub("?<redacted>", str(text))


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class BaseSpaceOpener:
    """Opens a source file as a raw byte stream (no content decoding)."""

    def __init__(self, bs: BaseSpace) -> None:
        self.bs = bs

    def __call__(self, f: SourceFile, refresh: bool) -> tuple[requests.Response, Source]:
        url = self.bs.content_url(f, refresh=refresh)
        try:
            # No auth header: this is a presigned S3 URL.
            r = requests.get(url, stream=True, timeout=(10, 300))  # noqa: S113 (timeout set)
        except requests.RequestException as e:
            raise TransientError(f"GET content of {f.path}: {redact(e)}") from None
        if r.status_code == 403:
            r.close()
            raise _ExpiredUrl(f.path)
        if r.status_code != 200:
            r.close()
            raise TransientError(f"GET content of {f.path}: HTTP {r.status_code}")
        raw = r.raw
        stream = _RawReader(raw)
        return r, Source(stream, f.size, r.headers.get("ETag"), f.id)


class _ExpiredUrl(Exception):
    pass


class _RawReader:
    def __init__(self, raw) -> None:
        self.raw = raw

    def read(self, n: int) -> bytes:
        try:
            return self.raw.read(n, decode_content=False)
        except Exception as e:  # urllib3 protocol/read errors mid-stream
            raise TransientError(f"read failed: {redact(e)}") from None


Opener = Callable[[SourceFile, bool], tuple[object, Source]]


def transfer_file(uploader: Uploader, opener: Opener, task: FileTask) -> Result:
    refresh = False
    for attempt in range(1, FILE_ATTEMPTS + 1):
        resp = None
        try:
            resp, src = opener(task.source, refresh)
            return uploader.transfer(task.key, src)
        except _ExpiredUrl:
            refresh = True  # presigned URL from the listing expired; ask BaseSpace again
        except (TransientError, requests.RequestException) as e:
            if attempt == FILE_ATTEMPTS:
                raise TransientError(f"{task.key}: {redact(e)}") from None
            log.warning("file retry",
                        extra={"key": task.key, "attempt": attempt, "error": redact(e)})
            time.sleep(2**attempt)
        except ClientError as e:
            status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
            if status in (403, 400) or attempt == FILE_ATTEMPTS:
                raise
            time.sleep(2**attempt)
        finally:
            if resp is not None and hasattr(resp, "close"):
                resp.close()
    raise TransientError(f"{task.key}: presigned URL kept failing")


def run_plan(
    plan: Plan,
    uploader: Uploader,
    opener: Opener,
    concurrency: int,
    options: dict,
    job_id: str | None = None,
) -> dict:
    started = now()
    total_bytes = sum(t.source.size for t in plan.tasks)
    log.info(
        "transfer start",
        extra={"prefix": plan.prefix, "files": len(plan.tasks), "bytes": total_bytes,
               "excluded": plan.excluded},
    )
    results: dict[str, Result] = {}
    errors: list[tuple[str, Exception]] = []
    done_bytes = 0
    last_log = time.monotonic()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = {pool.submit(transfer_file, uploader, opener, t): t for t in plan.tasks}
        for fut in as_completed(futures):
            task = futures[fut]
            try:
                results[task.key] = fut.result()
                done_bytes += task.source.size
            except Exception as e:  # collect all failures, report at the end
                errors.append((task.key, e))
                log.error("file failed", extra={"key": task.key, "error": redact(e)})
            if time.monotonic() - last_log > 30:
                last_log = time.monotonic()
                log.info("progress", extra={"files_done": len(results), "bytes_done": done_bytes,
                                            "files_failed": len(errors)})

    if errors:
        permanent = [k for k, e in errors if isinstance(e, PermanentError)]
        msg = f"{len(errors)} of {len(plan.tasks)} files failed; manifest not written"
        if permanent:
            raise PermanentError(f"{msg} ({len(permanent)} permanent, e.g. {permanent[0]})")
        raise TransientError(msg)

    manifest = build_manifest(plan, results, started, options, job_id)
    body = json.dumps(manifest, indent=1).encode()
    uploader.s3.put_object(
        Bucket=uploader.bucket,
        Key=plan.manifest_key,
        Body=body,
        ContentType="application/json",
        IfNoneMatch="*",
        ChecksumAlgorithm="CRC64NVME",
    )
    log.info("transfer complete", extra={"manifest": plan.manifest_key, "files": len(results)})
    return manifest


def build_manifest(
    plan: Plan, results: dict[str, Result], started: str, options: dict, job_id: str | None
) -> dict:
    files = []
    for t in sorted(plan.tasks, key=lambda t: t.key):
        r = results[t.key]
        files.append({
            "key": t.key,
            "size": r.size,
            "md5": r.md5,
            "crc64nvme": r.crc64nvme,
            "biosample": t.biosample,
            "source": {
                "id": t.source.id,
                "path": t.source.path,
                "etag": t.source.etag,
                "etag_verified": bool(r.etag_verified),
            },
            "status": r.status,
        })
    return {
        "schema_version": 1,
        "run_id": plan.run_id,
        "source": {
            "system": "basespace",
            "type": plan.unit,
            "id": plan.source_id,
            "name": plan.source_name,
        },
        "transfer": {
            "tool": "ngs-transfer-basespace",
            "version": __version__,
            "job_id": job_id,
            "started_at": started,
            "completed_at": now(),
            "options": options,
            "excluded_files": plan.excluded,
        },
        "biosamples": plan.biosamples(),
        "files": files,
    }
