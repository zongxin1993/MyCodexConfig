# Feature Specification: Self-Service CSV Import

**Feature Branch**: `001-csv-import`

**Created**: 2026-12-17

**Status**: Draft

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Import a well-formed file end to end (Priority: P1)

An operations user has a CSV whose column names match known fields. They
choose the file, the product reports how many rows it found, shows a preview,
and the user confirms the import.

**Independent Test**: Prepare a small valid file (10 rows, all recognised
columns); run inspection, then confirm, and verify 10 records exist.

1. **Given** a valid CSV with a header row of known column names, **When** the
   user supplies the file, **Then** inspection reports the row count and the
   recognised columns without creating any records.
2. **Given** an approved preview, **When** the user confirms the import,
   **Then** every valid row becomes a record that is immediately visible.
3. **Given** a header row plus a trailing empty line, **When** the file is
   inspected, **Then** the trailing line is not counted as a data row.

### User Story 2 - Reject malformed input safely (Priority: P2)

1. **Given** a file where some rows have more fields than the header, **When**
   inspection runs, **Then** those rows are rejected with a per-row reason and
   no record is created for them.
2. **Given** an empty file (header only, zero data rows), **When** the user
   attempts import, **Then** the product refuses the import and explains that
   there is nothing to import.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The system MUST parse RFC 4180 CSV files up to 50 MB.
- **FR-002**: The system MUST map header names to known fields and report
  unmapped columns.
- **FR-003**: The system MUST create, change or delete records only after the
  user approves the preview.
- **FR-004**: The system MUST validate every row and report each rejection
  with its row number and reason.
- **FR-005**: The system MUST reject rows whose field count differs from the
  header.
- **FR-006**: The system MUST treat a file with zero data rows as nothing to
  import and refuse the commit.
- **FR-007**: The system SHALL keep inserted plus rejected equal to the total
  parsed data rows.
- **FR-008**: The system MAY offer an optional dry-run mode that skips the
  commit phase.
