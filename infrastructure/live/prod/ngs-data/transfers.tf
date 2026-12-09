# Transfer status: one row per project (BaseSpace now, PacBio later). Shared by the transfer
# stacks, which look it up by name and grant their own roles access.
# Columns, statuses and who writes what: notes/ngs-raw-layout.md (design doc).
resource "aws_dynamodb_table" "ngs_transfers" {
  #checkov:skip=CKV_AWS_119:Rows hold IDs, statuses and counts only; the default AWS-owned encryption key is sufficient.
  name         = "ngs-transfers"
  billing_mode = "PAY_PER_REQUEST" # pay per read/write, nothing when idle

  # A row is identified by system + project_id together (DynamoDB composite primary key),
  # e.g. system = "basespace", project_id = "378853479". Only key columns are declared here;
  # the others (ngsr_id, project_name, status, ...) appear when rows are written.
  hash_key  = "system"     # partition key: basespace, pacbio
  range_key = "project_id" # sort key: that system's project ID

  attribute {
    name = "system"
    type = "S"
  }

  attribute {
    name = "project_id"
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
