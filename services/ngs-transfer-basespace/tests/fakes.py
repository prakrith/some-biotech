"""In-memory BaseSpace and source streams for tests."""

import hashlib
import io

from ngs_transfer_basespace.basespace import SourceFile
from ngs_transfer_basespace.uploader import Source


def s3_etag(data: bytes, part: int = 5 * 1024 * 1024) -> str:
    """ETag S3 would return for `data` uploaded in `part`-sized multipart parts."""
    digests = [hashlib.md5(data[i : i + part]).digest() for i in range(0, len(data), part)] or [
        hashlib.md5(b"").digest()
    ]
    return f'"{hashlib.md5(b"".join(digests)).hexdigest()}-{len(digests)}"'


class FakeBaseSpace:
    def __init__(self, run_files=None, datasets=None, run_name="RUN", project_name="PROJ",
                 run_status="Complete", upload_completed="2023-01-14T01:59:17Z",
                 dataset_status="Completed"):
        self.files = {}  # id -> bytes
        self._run_files = [self._add(p, d) for p, d in (run_files or {}).items()]
        self._datasets = {}
        for name, files in (datasets or {}).items():
            ds_id = f"ds.{len(self._datasets)}"
            self._datasets[ds_id] = (name, [self._add(p, d) for p, d in files.items()])
        self.run_name = run_name
        self.project_name = project_name
        self.run_status = run_status
        self.upload_completed = upload_completed
        self.dataset_status = dataset_status

    def _add(self, path, data):
        fid = str(len(self.files) + 1)
        self.files[fid] = data
        return SourceFile(fid, path, len(data), s3_etag(data).strip('"').split("-")[0], None)

    def run(self, run_id):
        return {"Id": run_id, "Name": self.run_name, "Status": self.run_status,
                "DateUploadCompleted": self.upload_completed, "IsArchived": False}

    def project(self, project_id):
        return {"Id": project_id, "Name": self.project_name}

    def run_files(self, run_id):
        return iter(self._run_files)

    def project_datasets(self, project_id):
        return iter({"Id": k, "Name": v[0], "UploadStatus": self.dataset_status}
                    for k, v in self._datasets.items())

    def dataset_files(self, ds_id):
        return iter(self._datasets[ds_id][1])

    def opener(self, f, refresh):
        data = self.files[f.id]
        return None, Source(io.BytesIO(data), f.size, s3_etag(data), f.id)
