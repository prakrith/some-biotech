import pytest
from fakes import FakeBaseSpace

from ngs_transfer_basespace.errors import PermanentError
from ngs_transfer_basespace.ids import Overrides, fastq_sample_name
from ngs_transfer_basespace.plan import (
    parse_samplesheet_run_name,
    plan_project,
    plan_run,
    safe_relpath,
)

SHEET_V2 = "[Header],,\nFileFormatVersion,2,\nRunName,NGSR001,\n,,\n[Reads],,\nRead1Cycles,301,\n"


def read_text(bs):
    return lambda f: bs.files[f.id].decode()


def test_samplesheet_run_name():
    assert parse_samplesheet_run_name(SHEET_V2) == "NGSR001"
    assert parse_samplesheet_run_name("[Header]\nExperiment Name,NGSR002\n") == "NGSR002"
    assert parse_samplesheet_run_name("[Reads]\n151\n") is None


@pytest.mark.parametrize(
    "name,sample",
    [
        ("BSMP001_S1_L001_R1_001.fastq.gz", "BSMP001"),
        ("BSMP001_S1_R2_001.fastq.gz", "BSMP001"),  # NoLaneSplitting
        ("Exp02-06-B-T-100-IGH-NEB-NS2K-P1-600c-1_S26_L001_R2_001.fastq.gz",
         "Exp02-06-B-T-100-IGH-NEB-NS2K-P1-600c-1"),
        ("Reports/fastq_list.csv", None),
    ],
)
def test_fastq_sample_name(name, sample):
    assert fastq_sample_name(name) == sample


@pytest.mark.parametrize("bad", ["/etc/passwd", "../x", "a/../../x", "_transfer/manifest.json",
                                 "a//b", ""])
def test_unsafe_paths_rejected(bad):
    with pytest.raises(PermanentError):
        safe_relpath(bad)


def test_run_plan_excludes_bcl_by_default():
    bs = FakeBaseSpace(run_files={
        "SampleSheet.csv": SHEET_V2.encode(),
        "RunInfo.xml": b"<x/>",
        "Data/Intensities/BaseCalls/L001/C1.1/L001_1.cbcl": b"bcl",
    })
    plan = plan_run(bs, "250990772", "NGSR001", Overrides(), False, read_text(bs))
    assert sorted(t.key for t in plan.tasks) == [
        "NGSR001/bs-run-250990772/RunInfo.xml",
        "NGSR001/bs-run-250990772/SampleSheet.csv",
    ]
    assert plan.excluded == 1
    with_bcl = plan_run(bs, "250990772", "NGSR001", Overrides(), True, read_text(bs))
    assert len(with_bcl.tasks) == 3


def test_run_plan_rejects_wrong_run_id():
    bs = FakeBaseSpace(run_files={"SampleSheet.csv": SHEET_V2.encode()})
    with pytest.raises(PermanentError, match="NGSR001"):
        plan_run(bs, "1", "NGSR002", Overrides(), False, read_text(bs))
    with pytest.raises(PermanentError, match="not a Sequencing Run ID"):
        plan_run(bs, "1", "SQR001", Overrides(), False, read_text(bs))


def test_run_plan_override_replaces_samplesheet():
    bs = FakeBaseSpace(run_files={"SampleSheet.csv": b"[Header]\nRunName,NEB_trial\n"})
    o = Overrides(run_by_basespace_run={"250990772": "NGSR001"})
    assert plan_run(bs, "250990772", "NGSR001", o, False, read_text(bs)).tasks


def test_project_plan_flat_fastqs_and_nested_other_datasets():
    bs = FakeBaseSpace(datasets={
        "BSMP001_L1": {"BSMP001_S1_L001_R1_001.fastq.gz": b"r1",
                       "BSMP001_S1_L001_R2_001.fastq.gz": b"r2"},
        "Fastq Report": {"Reports/fastq_list.csv": b"csv", "Logs/Info.log": b"log"},
    })
    plan = plan_project(bs, "378853479", "NGSR001", Overrides())
    keys = sorted(t.key for t in plan.tasks)
    assert keys == [
        "NGSR001/bs-project-378853479/BSMP001_S1_L001_R1_001.fastq.gz",
        "NGSR001/bs-project-378853479/BSMP001_S1_L001_R2_001.fastq.gz",
        "NGSR001/bs-project-378853479/Fastq Report/Logs/Info.log",
        "NGSR001/bs-project-378853479/Fastq Report/Reports/fastq_list.csv",
    ]
    assert plan.biosamples() == {"BSMP001": ["BSMP001_S1_L001_R1_001.fastq.gz",
                                             "BSMP001_S1_L001_R2_001.fastq.gz"]}


def test_project_plan_needs_biosample_ids_or_overrides():
    bs = FakeBaseSpace(datasets={"Exp01_L1": {"Exp01_S1_L001_R1_001.fastq.gz": b"r1"}})
    with pytest.raises(PermanentError, match="Biosample"):
        plan_project(bs, "1", "NGSR001", Overrides())
    plan = plan_project(bs, "1", "NGSR001", Overrides(biosamples={"Exp01": "BSMP007"}))
    assert plan.biosamples() == {"BSMP007": ["Exp01_S1_L001_R1_001.fastq.gz"]}


def test_project_plan_rejects_key_collisions():
    bs = FakeBaseSpace(datasets={
        "a": {"BSMP001_S1_L001_R1_001.fastq.gz": b"1"},
        "b": {"BSMP001_S1_L001_R1_001.fastq.gz": b"2"},
    })
    with pytest.raises(PermanentError, match="same key"):
        plan_project(bs, "1", "NGSR001", Overrides())


def test_trial_fixture_loads():
    from pathlib import Path

    path = Path(__file__).parents[3] / "lims/fixtures/basespace-trial.yaml"
    o = Overrides.load(path)
    assert o.run_by_basespace_run["250990772"] == "NGSR001"
    assert o.run_by_basespace_project["378853479"] == "NGSR001"
    assert len(o.biosamples) == 32


@pytest.mark.parametrize("status,completed", [
    ("Uploading", "2023-01-14T01:59:17Z"),
    ("Running", "0001-01-01T00:00:00Z"),
    ("Complete", "0001-01-01T00:00:00Z"),
])
def test_run_not_finished_uploading_is_refused(status, completed):
    bs = FakeBaseSpace(run_files={"SampleSheet.csv": SHEET_V2.encode()},
                       run_status=status, upload_completed=completed)
    with pytest.raises(PermanentError, match="hasn't finished uploading"):
        plan_run(bs, "1", "NGSR001", Overrides(), False, read_text(bs))


def test_needs_attention_run_with_completed_upload_is_accepted():
    # The trial run's real status: upload finished, QC flagged.
    bs = FakeBaseSpace(run_files={"SampleSheet.csv": SHEET_V2.encode()},
                       run_status="Needs Attention")
    assert plan_run(bs, "1", "NGSR001", Overrides(), False, read_text(bs)).tasks


def test_project_with_incomplete_dataset_is_refused():
    bs = FakeBaseSpace(datasets={"BSMP001_L1": {"BSMP001_S1_L001_R1_001.fastq.gz": b"r1"}},
                       dataset_status="Pending")
    with pytest.raises(PermanentError, match="not Completed"):
        plan_project(bs, "1", "NGSR001", Overrides())
