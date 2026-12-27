# SEC Filing-Index Frame Construction v0.4.0

This module parses SEC master-index text and accession listings into deterministic
filing candidates and document-occurrence metadata. It performs no network
access, document retrieval, legal classification, family inference, or human
eligibility screening.

## Supported inputs

### Quarterly and daily master index

`parse_global_master_index` accepts text with the standard five-column header:

```text
CIK|Company Name|Form Type|Date Filed|Filename
```

Quarterly indexes name the last column `Filename`; daily indexes name it
`File Name`. Both are accepted.

It accepts the preamble labels `Description:`, `Last Data Received:`,
`Comments:`, `Anonymous FTP:`, and `Cloud HTTP:`, blank lines, and dash separators. Data rows must contain
exactly five pipe-delimited fields. The supported archive path form is:

```text
edgar/data/<path-CIK>/<accession>.txt
```

The accession uses the dashed `10-2-6` form, for example
`0000000001-25-000001`. No other path form is accepted: no leading slash,
`Archives/` prefix, accession folder, or percent escapes. The path names the
complete submission file, so it does not say which document is primary.

For `index.json`, both dashed and undashed accession inputs are accepted. In both
inputs, the ten-digit CIK component must be non-zero. A malformed or zero CIK in either the supplied
accession or `directory.name` prevents document records from being emitted.

The row CIK must contain 1–10 non-zero digits and is preserved as the filing
registrant CIK, including leading zeros. Registrant IDs use a canonical
10-digit CIK form, so differently padded representations of the same CIK do
not create different registrant identities.
The accession prefix is stored separately as `Filing.accession_prefix_cik`;
the parser does not infer a research issuer from either value. If the row CIK
differs from the archive path CIK, both values are retained and a warning is
returned. The accession prefix may differ from the path CIK, because the prefix
often belongs to a filing agent.

Filing dates must be valid `YYYY-MM-DD` (quarterly) or `YYYYMMDD` (daily) dates.
They are stored as `YYYY-MM-DD`; the raw row is kept unchanged. The parser retains unexpected
forms and returns an `UNEXPECTED_FORM_TYPE` warning rather than filtering them.
Exact duplicate rows and an accession repeated under the same CIK produce errors.
If only the company name differs, the repeated accession is a warning instead.
One accession listed under several CIKs is normal and produces neither. Each
otherwise valid source row remains a separate candidate record.

### Accession-level `index.json`

`parse_accession_index_json` accepts a JSON object with the SEC structure
`{"directory": {"item": [...]}}` and reads it only as a file listing. If
`directory.name` is present, it must be exactly
`/Archives/edgar/data/<CIK>/<18-digit accession>`. Its accession must match any
supplied accession. An invalid or conflicting identity prevents document records
from being emitted. `parent-dir` and `last-modified` are kept when present.

Each valid item must have a safe relative `name`. The parser exposes its basename,
relative path, source-array order, and non-negative `size`, including comma-grouped
sizes. A blank size, as SEC uses for submission files, is unknown and not an error.

In a real listing `type` is an icon name such as `text.gif`. The item is kept as
canonical JSON, but the parser never reads a document type, sequence, or description
from it. Those fields are empty until discovery fills them in from the header page.

Items remain distinct by source-array position, even when their names and all
other values are identical. Absolute paths, traversal components, encoded
traversal or separators, colon-bearing or drive-qualified components,
backslashes, Unicode control characters (C0, DEL, and C1), malformed percent
escapes, invalid UTF-8 percent sequences, and raw or encoded query/fragment
markers are rejected. The
master-index archive path parser applies the same percent-decoding checks
before interpreting path components. Non-line-ending control characters in
master-index text are rejected before line splitting.

## Results, validation, and provenance

Both parsers return records plus separate `errors` and `warnings`. Each issue
includes a stable source identifier, optional source path, record location,
parser name/version, and (for row-level issues) the raw source record. A
malformed row or unsafe document entry is not converted into a normal record;
the associated error identifies exactly where it occurred. Invalid optional
document metadata is reported, while other safely parsed fields are retained.
Malformed or excessively nested JSON, non-finite constants, and unsupported
numeric representations return structured errors rather than escaping as
parser exceptions. Arrays and objects may nest at most 64 levels. This is checked
before parsing, ignores brackets inside strings, and gives `MALFORMED_JSON`, so
the result does not depend on the Python version. JSON numbers are parsed without binary floating-point
conversion. Canonical metadata JSON sorts object keys, uses compact JSON
separators and ASCII string escaping, and preserves each numeric token exactly.
Thus `1.00000000000000001`, `1.0`, and `1E+03` remain distinguishable; equivalent
numeric spellings can intentionally have different canonical serializations.
Supplied source labels must be trimmed, non-empty strings without Unicode
control characters. A supplied `source_index_url` must be a valid absolute
HTTP(S) URL and may not contain Unicode control characters; the metadata
schema applies the same URL validation to exhibit source URLs.

Global-index results use the existing `Filing` and `FilingRegistrant` types.
Registrants receive deterministic IDs derived from the canonical 10-digit CIK
while retaining the exact source CIK string in the record.
Filing accession numbers remain strings. Filing candidates have no inferred
issuer links, submitting entity, agreement family, or content version.

Accession-index results use `ParsedDocumentOccurrence` for each successfully
parsed inventory item, including primary filing documents and attachments.
This generic type does not assert that an item is an exhibit and does not
carry agreement-family or content-version assignments. It preserves
source-array order, `RetrievalState.NOT_REQUESTED`, and deterministic
document-occurrence IDs. Successful record provenance includes the SHA-256
digest of the exact input text encoded as UTF-8.
Document content is not opened or retrieved.

The existing manifest schema requires request-observation IDs for filing and
exhibit provenance. These offline fixture parsers do not invent HTTP
request observations to satisfy that constraint. They keep fixture/path and
record-location provenance alongside the schema filing records; a later
ingestion step must attach actual manifest-compatible request provenance.
`ParsedDocumentOccurrence` leaves the sequence empty and does not invent a
document URL, because the foundation's `ExhibitOccurrence` currently requires
a sequence and source URLs. A separate, explicit mapping step must identify
which indexed document entries are exhibits before creating schema
`ExhibitOccurrence` records. Conversion must supply required fields from
appropriate sources and include valid provenance.

## Identifier and identity policy

- `Filing.accession_number` is derived only from the archive path.
- `FilingRegistrant.cik` is copied from the global-index row, not the accession
  prefix.
- A filing candidate ID includes source ID, optional source path, the SHA-256
  digest of the complete input text, row number, and parsed source fields.
- A document occurrence ID includes source ID, optional source path, the
  complete input-text SHA-256 digest, accession, JSON pointer, and canonical
  source item.
- The source-artifact digest is computed from the exact decoded input text
  encoded as UTF-8; it is not a digest of original source bytes if the caller
  decoded or transformed those bytes before parsing.
- `source_id` is a caller-provided namespace and `source_path` is a caller-
  provided location label. The content digest distinguishes different input
  text even if those labels are reused. Identical text with identical labels
  cannot distinguish separate real-world artifacts; callers must supply a
  distinct source ID or path when that distinction matters.
- These IDs identify source occurrences, not documents across changed or
  reordered inventories. Any input-text change changes the artifact digest and
  therefore changes occurrence IDs, including changes elsewhere in the source
  artifact. Reordering source records also changes their locations and IDs.
- Repeated rows/documents are reported or preserved, never deduplicated by name.
- `issuer_ids` remain empty unless a later, separate process explicitly resolves
  issuer identity.
- No agreement party, family, legal relationship, or eligibility decision is
  inferred.

## Filing candidates are not eligible agreements

A master-index row establishes that a filing candidate is listed in the input.
An accession-level inventory establishes that a document entry is listed for
that accession. Neither establishes that an exhibit is a commercial agreement,
that its contents have been acquired, or that it is eligible for a research
sample. In particular, an `EX-10` document type is only source metadata; it is
not a legal-content or eligibility determination.

The parser sets document occurrences to `NOT_REQUESTED`, with no content
version. An inventory entry or successful response for `index.json` does not
establish that the listed document was retrieved. Content retrieval requires a
separate acquisition process and provenance that binds acquired bytes to the
intended document.

## Format evidence and limitations

- Master-index parsing is tested against one quarterly and one daily excerpt; see
  `sec_real_samples.md`. Other SEC path layouts are rejected rather than guessed.
- Listing parsing is tested against one real `index.json`.
- Only the five listed master-index preamble labels are recognized; unknown
  pre-header lines are reported.
- The parser reports forms outside a finite common-form set as warnings. That
  set is diagnostic only and is not an authoritative SEC form registry.
- The parser validates paths and metadata structure, not the existence,
  authenticity, or contents of any remote filing or document.
