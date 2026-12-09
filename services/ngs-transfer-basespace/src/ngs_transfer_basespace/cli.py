"""Entry point: one invocation transfers one BaseSpace run or project.

    ngs-transfer-basespace --unit run --source-id 250990772 --run-id NGSR001 [--include-bcl true]
    ngs-transfer-basespace --unit project --source-id 378853479 --run-id NGSR001

Configuration (environment):
    NGS_RAW_BUCKET         target bucket
    BASESPACE_SECRET_ID    Secrets Manager secret holding the access token
    BASESPACE_API_SERVER   default https://api.basespace.illumina.com
    AWS_ENDPOINT_URL       LocalStack only

Exit codes: 0 done (or already complete), 1 retryable failure, 2 permanent failure.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

import boto3
from botocore.config import Config

from .basespace import BaseSpace
from .errors import PermanentError, TransientError
from .ids import Overrides, require_run_id
from .plan import manifest_key, plan_project, plan_run, unit_prefix
from .transfer import BaseSpaceOpener, run_plan
from .uploader import Uploader

log = logging.getLogger("ngs_transfer_basespace")

_STD = set(vars(logging.makeLogRecord({})))


class JsonFormatter(logging.Formatter):
    """One JSON object per line (CloudWatch Logs Insights can query the fields)."""

    def format(self, record: logging.LogRecord) -> str:
        out = {"level": record.levelname, "msg": record.getMessage(), "logger": record.name}
        out.update({k: v for k, v in vars(record).items() if k not in _STD})
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def _bool(v: str) -> bool:
    if v.lower() in ("true", "1", "yes"):
        return True
    if v.lower() in ("false", "0", "no", ""):
        return False
    raise argparse.ArgumentTypeError(f"expected true/false, got {v!r}")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="ngs-transfer-basespace", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--unit", required=True, choices=["run", "project"])
    p.add_argument("--source-id", required=True, help="BaseSpace run or project ID")
    p.add_argument("--run-id", required=True, help="LIMS Sequencing Run ID (NGSR###)")
    p.add_argument("--include-bcl", type=_bool, default=False, help="run units: copy Data/ too")
    p.add_argument("--overrides", default="", help="ID override YAML (trial data only)")
    p.add_argument("--concurrency", type=int, default=int(os.environ.get("CONCURRENCY", "8")))
    p.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    return p.parse_args(argv)


def aws_clients(concurrency: int):
    # botocore reads AWS_DEFAULT_REGION (and ~/.aws/config), not AWS_REGION, so pass it.
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    cfg = Config(
        region_name=region,
        retries={"mode": "adaptive", "max_attempts": 10},
        max_pool_connections=concurrency + 4,
        # LocalStack via a container hostname needs path-style addressing.
        s3={"addressing_style": "path"} if os.environ.get("AWS_ENDPOINT_URL") else {},
    )
    return boto3.client("s3", config=cfg), boto3.client("secretsmanager", config=cfg)


def check_existing_manifest(s3, bucket: str, key: str, include_bcl: bool) -> None:
    """A finished run unit only counts as done if it covered what this job was asked to copy.
    (Project units have no BCL option.)"""
    manifest = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
    had_bcl = bool(manifest.get("transfer", {}).get("options", {}).get("include_bcl"))
    if include_bcl and not had_bcl:
        raise PermanentError(
            f"{key} exists from a transfer without BCLs, and manifests are write-once. "
            "Adding BCLs to a transferred run isn't supported yet (notes/ngs-raw-layout.md)."
        )


def main(argv: list[str] | None = None) -> int:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.getLogger("botocore").setLevel(logging.WARNING)

    args = parse_args(argv)
    try:
        return _run(args)
    except PermanentError as e:
        log.error("permanent failure", extra={"error": str(e)})
        return 2
    except TransientError as e:
        log.error("retryable failure", extra={"error": str(e)})
        return 1


def _run(args: argparse.Namespace) -> int:
    bucket = os.environ["NGS_RAW_BUCKET"]
    s3, secrets = aws_clients(args.concurrency)
    token = secrets.get_secret_value(SecretId=os.environ["BASESPACE_SECRET_ID"])["SecretString"]
    bs = BaseSpace(os.environ.get("BASESPACE_API_SERVER", "https://api.basespace.illumina.com"),
                   token.strip())
    opener = BaseSpaceOpener(bs)
    overrides = Overrides.load(args.overrides)
    uploader = Uploader(s3, bucket)

    # A finished unit stays finished, even if the source has since been archived or the
    # project gained datasets: check the destination before any source-readiness checks.
    done_key = manifest_key(unit_prefix(require_run_id(args.run_id), args.unit, args.source_id))
    if not args.dry_run and uploader.head(done_key) is not None:
        if args.unit == "run":
            check_existing_manifest(s3, bucket, done_key, args.include_bcl)
        log.info("already complete", extra={"manifest": done_key})
        return 0

    if args.unit == "run":
        def read_text(f):
            # Fresh URL: the one cached from the listing may have expired during paging.
            resp, src = opener(f, True)
            try:
                return src.stream.read(f.size + 1).decode("utf-8-sig")
            finally:
                resp.close()

        plan = plan_run(bs, args.source_id, args.run_id, overrides, args.include_bcl, read_text)
    else:
        plan = plan_project(bs, args.source_id, args.run_id, overrides)

    if args.dry_run:
        print(json.dumps({
            "prefix": plan.prefix, "files": len(plan.tasks), "excluded": plan.excluded,
            "bytes": sum(t.source.size for t in plan.tasks),
            "biosamples": {k: len(v) for k, v in plan.biosamples().items()},
            "sample_keys": [t.key for t in plan.tasks[:10]],
        }, indent=1))
        return 0

    run_plan(plan, uploader, opener, args.concurrency,
             options={"include_bcl": args.include_bcl, "overrides": args.overrides or None},
             job_id=os.environ.get("AWS_BATCH_JOB_ID"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
