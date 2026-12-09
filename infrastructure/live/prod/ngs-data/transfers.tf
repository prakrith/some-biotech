# Transfer status: one row per transfer unit (a BaseSpace project now, PacBio later).
# Shared by the transfer stacks, which look it up by name and grant their own roles access.
# Row shape, statuses and who writes what: notes/ngs-raw-layout.md ("Transfer status table").
resource "aws_dynamodb_table" "ngs_transfers" {
  #checkov:skip=CKV_AWS_119:Rows hold IDs, statuses and counts only; the default AWS-owned encryption key is sufficient.
  name         = "ngs-transfers"
  billing_mode = "PAY_PER_REQUEST" # pay per read/write, nothing when idle
  hash_key     = "unit"            # e.g. basespace#project#378853479

  attribute {
    name = "unit"
    type = "S"
  }

  # Restore the table to any point in the last 35 days (e.g. after a bad manual edit).
  point_in_time_recovery {
    enabled = true
  }

  # AWS refuses to delete the table until this is switched off.
  deletion_protection_enabled = true

  tags = {
    data_class = "transfer-status"
  }
}
