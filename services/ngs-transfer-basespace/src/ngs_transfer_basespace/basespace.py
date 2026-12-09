"""Minimal BaseSpace Sequence Hub API client (v1pre3 + v2).

Docs: https://developer.basespace.illumina.com/docs/content/documentation/rest-api/api-reference
- Auth: `x-access-token` header.
- Run metadata: v1pre3. Run files, project datasets and dataset files: v2.
- v2 run-file listings return presigned S3 URLs when asked (`filehrefcontentresolution`);
  dataset listings don't (checked Dec 2026). Otherwise `v1pre3/files/{id}/content` answers
  302 to a presigned URL.
- Authenticated requests never follow redirects: requests keeps custom headers such as
  `x-access-token` across origins, so a redirect could hand the token to another host.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import urlparse

import requests

from .errors import PermanentError, TransientError

log = logging.getLogger(__name__)

PAGE = 1000  # documented maximum for file listings


@dataclass(frozen=True)
class SourceFile:
    id: str
    path: str  # relative path within the run / dataset
    size: int
    etag: str | None  # BaseSpace ETag (S3 ETag without the -N suffix)
    href_content: str | None  # presigned S3 URL if the listing resolved it


class BaseSpace:
    def __init__(self, api_server: str, token: str, timeout: float = 60) -> None:
        self.api = api_server.rstrip("/")
        self._token = token
        self.timeout = timeout
        self._local = threading.local()

    @property
    def http(self) -> requests.Session:
        # requests.Session isn't guaranteed thread-safe; one per worker thread.
        s = getattr(self._local, "session", None)
        if s is None:
            s = self._local.session = requests.Session()
        return s

    # --- low level ---------------------------------------------------------------------

    def _request(self, path: str, params: dict | None = None) -> requests.Response:
        url = f"{self.api}/{path.lstrip('/')}"
        for attempt in range(6):
            try:
                r = self.http.get(
                    url,
                    params=params,
                    headers={"x-access-token": self._token},
                    timeout=self.timeout,
                    allow_redirects=False,
                )
            except requests.RequestException as e:
                err: Exception = e
            else:
                if r.status_code in (429, 500, 502, 503, 504):
                    wait = float(r.headers.get("X-Retry-After") or 2**attempt)
                    err = TransientError(f"GET {path}: HTTP {r.status_code}")
                    log.warning("basespace retry", extra={"path": path, "status": r.status_code})
                    time.sleep(min(wait, 60))
                    continue
                if r.status_code in (401, 403, 404):
                    raise PermanentError(f"GET {path}: HTTP {r.status_code}")
                return r
            time.sleep(min(2**attempt, 30))
        raise TransientError(f"GET {path}: gave up after retries ({err})")

    def _json(self, path: str, params: dict | None = None) -> dict:
        r = self._request(path, params)
        if 300 <= r.status_code < 400:
            raise PermanentError(f"GET {path}: unexpected redirect (HTTP {r.status_code})")
        if r.status_code != 200:
            raise TransientError(f"GET {path}: HTTP {r.status_code}")
        body = r.json()
        return body.get("Response", body)  # v1pre3 wraps in "Response"; v2 doesn't

    def _paged(self, path: str, params: dict | None = None) -> Iterator[dict]:
        v2 = path.startswith("v2/")
        offset = 0
        while True:
            paging = {"offset": offset, "limit": PAGE} if v2 else {"Offset": offset, "Limit": PAGE}
            page = self._json(path, {**(params or {}), **paging})
            items = page.get("Items") or []
            yield from items
            paging = page.get("Paging") or page
            total = paging.get("TotalCount")
            offset += len(items)
            if not items or (total is not None and offset >= int(total)):
                return

    # --- resources ---------------------------------------------------------------------

    def run(self, run_id: str) -> dict:
        return self._json(f"v1pre3/runs/{run_id}")

    def project(self, project_id: str) -> dict:
        return self._json(f"v1pre3/projects/{project_id}")

    def run_files(self, run_id: str) -> Iterator[SourceFile]:
        params = {
            "directory": "/",
            "recursive": "true",
            "filehrefcontentresolution": "true",
            "sortby": "Path",
        }
        for f in self._paged(f"v2/runs/{run_id}/files", params):
            yield _source_file(f)

    def recent_runs(self) -> Iterator[dict]:
        """Runs visible to the token, newest first (v2: includes V1Pre3Id, Status,
        DateUploadCompleted)."""
        yield from self._paged("v2/runs", {"sortby": "DateCreated", "sortdir": "Desc"})

    def run_root_files(self, run_id: str) -> Iterator[SourceFile]:
        """Top-level run files only (SampleSheet.csv, RunInfo.xml, ...)."""
        params = {"directory": "/", "recursive": "false", "filehrefcontentresolution": "true"}
        for f in self._paged(f"v2/runs/{run_id}/files", params):
            yield _source_file(f)

    def projects(self) -> Iterator[dict]:
        yield from self._paged("v2/projects")

    def project_datasets(self, project_id: str) -> Iterator[dict]:
        yield from self._paged(f"v2/projects/{project_id}/datasets")

    def dataset_files(self, dataset_id: str) -> Iterator[SourceFile]:
        params = {"includesubdirectories": "true", "sortby": "Path"}
        for f in self._paged(f"v2/datasets/{dataset_id}/files", params):
            yield _source_file(f)

    def content_url(self, f: SourceFile, refresh: bool = False) -> str:
        """Presigned S3 URL for a file. Uses the listing's URL unless refresh is asked."""
        if f.href_content and not refresh and _is_presigned(f.href_content, self.api):
            return f.href_content
        r = self._request(f"v1pre3/files/{f.id}/content")
        location = r.headers.get("Location")
        if r.status_code not in (301, 302, 303, 307) or not location:
            raise TransientError(f"file {f.id}: expected a redirect, got HTTP {r.status_code}")
        return location


def _is_presigned(url: str, api: str) -> bool:
    u = urlparse(url)
    return u.scheme == "https" and u.netloc != urlparse(api).netloc and "X-Amz-" in u.query


def _source_file(f: dict) -> SourceFile:
    return SourceFile(
        id=str(f["Id"]),
        path=f.get("Path") or f["Name"],
        size=int(f["Size"]),
        etag=f.get("ETag"),
        href_content=f.get("HrefContent"),
    )
