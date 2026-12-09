"""Error types. The exit code tells AWS Batch whether a retry can help (see batch.tf)."""


class PermanentError(Exception):
    """Retrying won't help: bad IDs, key collisions, a stored object that differs from the
    source. Exit code 2 (Batch: don't retry)."""


class TransientError(Exception):
    """Network/API trouble or a short read; the job can be retried. Exit code 1."""
