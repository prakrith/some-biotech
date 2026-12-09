"""LIMS IDs (lims/README.md) and the trial-data override file (lims/fixtures/)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .errors import PermanentError

RUN_ID_RE = re.compile(r"^NGSR[0-9]{3,}$")
BIOSAMPLE_ID_RE = re.compile(r"^BSMP[0-9]{3,}$")

# bcl-convert / BaseSpace FASTQ names: <Sample_ID>_S<n>[_L<lane>]_<R|I><n>_001.fastq.gz
FASTQ_RE = re.compile(r"^(?P<sample>.+?)_S\d+(?:_L\d{3})?_[RI]\d_\d{3}\.fastq\.gz$")


def require_run_id(run_id: str) -> str:
    if not RUN_ID_RE.match(run_id):
        raise PermanentError(f"run ID {run_id!r} is not a Sequencing Run ID (NGSR + 3+ digits)")
    return run_id


def fastq_sample_name(filename: str) -> str | None:
    m = FASTQ_RE.match(filename)
    return m.group("sample") if m else None


@dataclass
class Overrides:
    """IDs for source data that doesn't carry LIMS IDs (the BaseSpace trial data)."""

    run_by_basespace_run: dict[str, str] = field(default_factory=dict)
    run_by_basespace_project: dict[str, str] = field(default_factory=dict)
    biosamples: dict[str, str] = field(default_factory=dict)  # FASTQ sample name -> BSMP

    @classmethod
    def load(cls, path: str | Path | None) -> Overrides:
        if not path:
            return cls()
        doc = yaml.safe_load(Path(path).read_text()) or {}
        o = cls()
        for run in doc.get("sequencing_runs", []):
            rid = require_run_id(str(run["id"]))
            if run.get("basespace_run_id"):
                o.run_by_basespace_run[str(run["basespace_run_id"])] = rid
            if run.get("basespace_project_id"):
                o.run_by_basespace_project[str(run["basespace_project_id"])] = rid
        for name, bsmp in (doc.get("biosamples") or {}).items():
            if not BIOSAMPLE_ID_RE.match(str(bsmp)):
                raise PermanentError(f"override for {name!r}: {bsmp!r} is not a Biosample ID")
            o.biosamples[str(name)] = str(bsmp)
        return o

    def biosample_for(self, sample_name: str) -> str:
        """BSMP ID for a FASTQ sample name: the name itself in production, else an override."""
        if BIOSAMPLE_ID_RE.match(sample_name):
            return sample_name
        if sample_name in self.biosamples:
            return self.biosamples[sample_name]
        raise PermanentError(
            f"FASTQ sample {sample_name!r} is not a Biosample ID (BSMP###) and has no override"
        )
