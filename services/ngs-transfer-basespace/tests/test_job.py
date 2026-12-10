"""Transfer job: selection rules (on a real BaseSpace listing), checks, and the whole job with
fake bs / AWS CLI / status table."""

import json
import subprocess
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from ngs_transfer_basespace import job
from ngs_transfer_basespace.job import Stop, check_datasets, select_datasets

# Project NGSR002_requeue_test (Dec 2026): BCL Convert run with a bad sample sheet, the
# corrected sheet uploaded with `bs upload dataset`, then BCL Convert requeued. User fields
# removed. notes/ngs-basespace-requeue-test.md.
REAL = json.loads((Path(__file__).parent / "data/ngsr002_datasets.json").read_text())
FIRST, REQUEUE = "984634687", "984730747"
GIB = 1024**3


def ds(name, *, session="1", app="BCL Convert", created="2026-01-01T00:00:00Z", qc="Undefined",
       size=100, upload="Completed", status="Complete", id_=None):
    return {
        "Id": id_ or f"ds.{name}.{session}", "Name": name, "QcStatus": qc, "UploadStatus": upload,
        "TotalSize": size,
        "AppSession": {"Id": session, "DateCreated": created, "ExecutionStatus": status,
                       "Application": {"Name": app}},
    }


def fastqs(sample):
    return [{"Path": f"{sample}_S1_L001_R{r}_001.fastq.gz", "Size": 50} for r in (1, 2)]


# --- select_datasets -----------------------------------------------------------------------


def test_real_requeue_copies_newest_analysis_and_uploaded_sheet():
    sel = select_datasets(REAL)
    assert len(sel.copy) == 39 and len(sel.skipped) == 38
    sessions = {d["AppSession"]["Id"] for d in sel.copy}
    assert sessions == {REQUEUE, "984522545"}  # requeue + the uploaded sheet (BaseSpace CLI)
    names = [d["Name"] for d in sel.copy]
    assert len(names) == len(set(names))
    assert "SampleSheet.csv" in names and "Undetermined_from_NGSR002" in names
    assert {s["reason"] for s in sel.skipped} == {"older BCL Convert analysis"}
    skipped_sessions = {d["AppSession"]["Id"] for d in REAL if d["Id"] in
                        {s["dataset_id"] for s in sel.skipped}}
    assert skipped_sessions == {FIRST}


def test_real_requeue_passes_checks():
    sel = select_datasets(REAL)
    files = {d["Id"]: fastqs(d["Name"]) if d["Name"].startswith("BSMP") else [] for d in sel.copy}
    files[next(d["Id"] for d in sel.copy if d["Name"].startswith("Undetermined"))] = fastqs(
        "Undetermined")
    check_datasets(sel.copy, files, 190 * GIB)


def test_qc_failed_marked_by_a_person_is_skipped():
    sel = select_datasets([ds("BSMP001"), ds("BSMP002", qc="QcFailed")])
    assert [d["Name"] for d in sel.copy] == ["BSMP001"]
    assert sel.skipped == [{"dataset": "BSMP002", "dataset_id": "ds.BSMP002.1",
                            "reason": "QcFailed"}]


def test_app_name_containing_bcl_convert_counts():
    old = ds("Undetermined_from_NGSR001", session="1", app="Illumina DRAGEN BCL Convert",
             created="2026-01-01T00:00:00Z")
    new = ds("Undetermined_from_NGSR001", session="2", created="2026-01-02T00:00:00Z")
    sel = select_datasets([old, new])
    assert [d["AppSession"]["Id"] for d in sel.copy] == ["2"]


def test_datasets_not_from_bcl_convert_are_all_kept():
    # The trial project: every sample uploaded with the CLI, each its own app session.
    sel = select_datasets([ds(f"S{i}", session=str(i), app="BaseSpace CLI") for i in range(3)])
    assert len(sel.copy) == 3 and not sel.skipped


# --- check_datasets ------------------------------------------------------------------------


def test_free_text_fastq_names_are_unmatched():
    d = ds("Exp02-07-B-T")
    with pytest.raises(Stop) as e:
        check_datasets([d], {d["Id"]: fastqs("Exp02-07-B-T")}, GIB)
    assert e.value.status == "UNMATCHED"
    assert "Exp02-07-B-T_S1_L001_R1_001.fastq.gz" in e.value.reason


def test_fastq_not_in_bcl_convert_naming_is_unmatched():
    d = ds("BSMP001")
    with pytest.raises(Stop) as e:
        check_datasets([d], {d["Id"]: [{"Path": "reads.fastq.gz", "Size": 1}]}, GIB)
    assert e.value.status == "UNMATCHED"


def test_lowercase_bsmp_is_unmatched():
    d = ds("bsmp001")
    with pytest.raises(Stop) as e:
        check_datasets([d], {d["Id"]: fastqs("bsmp001")}, GIB)
    assert e.value.status == "UNMATCHED"


def test_report_files_are_not_name_checked():
    d = ds("BCL Convert Reports")
    check_datasets([d], {d["Id"]: [{"Path": "Demultiplex_Stats.csv", "Size": 1}]}, GIB)


@pytest.mark.parametrize(
    ("datasets", "needle"),
    [
        ([], "no datasets"),
        ([ds("BSMP001", session="1"), ds("BSMP001", session="2", app="Other")], "two datasets"),
        ([ds("a/b")], "folder name"),
        ([ds("_transfer")], "folder name"),
        ([ds("BSMP001", status="Running")], "isn't finished"),
        ([ds("BSMP001", upload="Pending")], "isn't finished"),
        ([ds("BSMP001", size=2 * GIB)], "larger than the job's disk"),
    ],
)
def test_checks_fail(datasets, needle):
    with pytest.raises(Stop) as e:
        check_datasets(datasets, {d["Id"]: [] for d in datasets}, GIB)
    assert e.value.status == "FAILED" and needle in e.value.reason


# --- the whole job, with fakes -------------------------------------------------------------


class FakeTable:
    """Just enough of a DynamoDB Table: get the row, apply the job's conditional updates."""

    def __init__(self, item):
        self.item = dict(item)

    def update_item(self, Key, UpdateExpression, ConditionExpression,  # noqa: N803
                    ExpressionAttributeNames, ExpressionAttributeValues, ReturnValues=None):
        v = ExpressionAttributeValues
        status, owner = self.item.get("status"), self.item.get("job_id")
        if ConditionExpression.startswith("#s = :submitted"):
            ok = status == "SUBMITTED" or (status == "RUNNING" and owner == v[":me"])
        else:
            ok = status == "RUNNING" and owner == v[":me"]
        if not ok:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "Update")
        sets, _, removes = UpdateExpression.removeprefix("SET ").partition(" REMOVE ")
        for part in sets.split(", "):
            name, value = (s.strip() for s in part.split("="))
            self.item[ExpressionAttributeNames.get(name, name)] = v[value]
        for name in filter(None, removes.split(", ")):
            self.item.pop(ExpressionAttributeNames.get(name, name), None)
        return {"Attributes": dict(self.item)}


class FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body):  # noqa: N803
        self.objects[Key] = Body.decode()


class FakeBs(job.BaseSpaceCli):
    def __init__(self, datasets, files, short=None):
        self._datasets, self._files, self.short = datasets, files, short

    def project_name(self, project_id):
        return "NGSR001 NEB P1 600c"

    def datasets(self, project_id):
        return self._datasets

    def files(self, dataset_id):
        return self._files[dataset_id]

    def download(self, dataset_id, out):
        for f in self._files[dataset_id]:
            p = out / f["Path"]
            p.parent.mkdir(parents=True, exist_ok=True)
            size = f["Size"] - 1 if f["Path"] == self.short else f["Size"]
            p.write_bytes(b"x" * size)
        (out / f"meta_{dataset_id}.json").write_text("{}")  # like bs's metadata JSON

    def version(self):
        return "1.7.1"


@pytest.fixture
def world(monkeypatch, tmp_path):
    d1, d2, old = ds("BSMP001", session="2"), ds("BSMP002", session="2"), ds("BSMP001")
    files = {d1["Id"]: fastqs("BSMP001"), d2["Id"]: fastqs("BSMP002"), old["Id"]: []}
    synced = []
    table = FakeTable({"system": "basespace", "project_id": "401234567", "ngsr_id": "NGSR001",
                       "status": "SUBMITTED", "job_id": "job-1"})
    s3 = FakeS3()
    w = {"table": table, "s3": s3, "synced": synced, "bs": FakeBs([d1, d2, old], files)}

    def fake_sync(folder, bucket, prefix):
        synced.append((prefix, sorted(str(p.relative_to(folder)) for p in folder.rglob("*")
                                      if p.is_file())))

    monkeypatch.setattr(job, "s3_sync", fake_sync)
    monkeypatch.setattr(job, "BaseSpaceCli", lambda: w["bs"])
    monkeypatch.setattr(job.boto3, "resource", lambda name: type(
        "R", (), {"Table": lambda self, n: table})())
    monkeypatch.setattr(job.boto3, "client", lambda name: s3)
    monkeypatch.setenv("AWS_BATCH_JOB_ID", "job-1")
    monkeypatch.setenv("NGS_RAW_BUCKET", "bucket")
    monkeypatch.setenv("SCRATCH", str(tmp_path))
    return w


def test_job_copies_and_completes(world):
    assert job.main(["--system", "basespace", "--project-id", "401234567"]) == 0
    row = world["table"].item
    assert row["status"] == "COMPLETE" and row["files"] == 4 and row["bytes"] == 200
    assert row["skipped"] == 1 and "error" not in row
    prefixes = [p for p, _ in world["synced"]]
    assert prefixes == ["NGSR001/bs-project-401234567/BSMP001",
                        "NGSR001/bs-project-401234567/BSMP002"]
    sums = world["s3"].objects["NGSR001/bs-project-401234567/_transfer/md5sums.txt"]
    assert "  BSMP001/BSMP001_S1_L001_R1_001.fastq.gz\n" in sums
    assert "  BSMP001/meta_ds.BSMP001.2.json\n" in sums
    record = json.loads(world["s3"].objects["NGSR001/bs-project-401234567/_transfer/transfer.json"])
    assert record["datasets"] == 2 and record["bs_version"] == "1.7.1"
    assert record["skipped"] == [{"dataset": "BSMP001", "dataset_id": "ds.BSMP001.1",
                                  "reason": "older BCL Convert analysis"}]


def test_short_download_fails_the_row(world):
    world["bs"].short = "BSMP002_S1_L001_R2_001.fastq.gz"
    assert job.main(["--system", "basespace", "--project-id", "401234567"]) == 1
    row = world["table"].item
    assert row["status"] == "FAILED" and "downloaded 49 bytes, BaseSpace lists 50" in row["error"]


def test_bad_names_set_unmatched_before_copying(world):
    bad = ds("Exp02-07", session="2")
    world["bs"] = FakeBs([bad], {bad["Id"]: fastqs("Exp02-07")})
    assert job.main(["--system", "basespace", "--project-id", "401234567"]) == 1
    assert world["table"].item["status"] == "UNMATCHED" and not world["synced"]


def test_bad_ngsr_id_fails(world):
    world["table"].item["ngsr_id"] = "NGSR1"
    assert job.main(["--system", "basespace", "--project-id", "401234567"]) == 1
    assert world["table"].item["status"] == "FAILED" and not world["synced"]


def test_row_owned_by_another_job_is_left_alone(world):
    world["table"].item.update(status="RUNNING", job_id="job-0")
    assert job.main(["--system", "basespace", "--project-id", "401234567"]) == 1
    assert world["table"].item["job_id"] == "job-0" and not world["synced"]


def test_batch_retry_of_the_same_job_continues(world):
    world["table"].item["status"] = "RUNNING"
    assert job.main(["--system", "basespace", "--project-id", "401234567"]) == 0
    assert world["table"].item["status"] == "COMPLETE"


def test_dry_run_writes_nothing(world, capsys):
    assert job.main(["--system", "basespace", "--project-id", "401234567", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would copy 2 datasets" in out and "skip  BSMP001 (ds.BSMP001.1)" in out
    assert world["table"].item["status"] == "SUBMITTED" and not world["synced"]


def test_command_errors_are_redacted(monkeypatch):
    url = "https://x.s3.amazonaws.com/f?X-Amz-Signature=abc"

    def fake_run(*a, **k):
        return subprocess.CompletedProcess(a, 1, "", f"GET {url} failed\n")

    monkeypatch.setattr(job.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError) as e:
        job.run(["bs", "download"])
    assert "X-Amz" not in str(e.value)


def test_md5sums_uses_relative_paths(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a b.txt").write_bytes(b"hello")
    assert job.md5sums(tmp_path) == [("5d41402abc4b2a76b9719d911017c592", "sub/a b.txt")]


def test_bs_single_item_output_becomes_a_list(monkeypatch):
    one = {"Path": "SampleSheet.csv", "Size": 2399}
    monkeypatch.setattr(job, "run", lambda cmd, cwd=None: json.dumps(one))
    assert job.BaseSpaceCli().files("ds.1") == [one]
    monkeypatch.setattr(job, "run", lambda cmd, cwd=None: "[]")
    assert job.BaseSpaceCli().datasets("1") == []
