# SEC Discovery Engine v0.5.0

## Scope

The discovery engine consumes explicit synthetic request outcomes and produces
deterministic filing candidates and document inventories. It performs no
network access. A later operational adapter may supply request outcomes, but
the adapter contract and SEC access behavior are not implemented here.

The engine does not determine agreement eligibility, issuer identity, legal
relationship, amendment grouping, or document content completeness. An
`EX-10` document type is source metadata only.

## Architecture

### Configuration

`DiscoveryConfig` fixes:

- an inclusive filing-date range;
- a configurable filing-form candidate tuple;
- an explicit discovery timestamp;
- a configuration ID;
- a schema version;
- optional explicit accession-to-issuer-CIK mappings.

Configuration values are validated before use. Dates must be `date` objects,
the filing-form collection must be a tuple of trimmed non-empty strings,
duplicate filing-form candidates are rejected,
configuration IDs and schema versions must be non-empty after trimming, and
issuer mappings must use canonical accession keys and canonical 10-digit,
non-zero CIK values. Invalid configuration returns structured errors rather
than leaking Python type exceptions.

The default filing-form tuple is provisional. It is derived from the accepted
parser's common-form diagnostic set, not from a frozen SEC form registry or
approved research protocol. The protocol still requires a frozen candidate
form list before main-study selection.

### Explicit request inputs

`DiscoveryInput` represents one immutable request attempt:

- request kind (`master_index` or `accession_index`);
- requested URL;
- explicit retrieval timestamp;
- successful text or failed-request metadata;
- attempt number and optional retry-series ID;
- HTTP status, failure category, and diagnostic;
- optional source ID/path and accession number.

The engine converts valid inputs to `RequestObservation` records using the
existing schema validator. Invalid requests return structured discovery issues
and do not become successful records.

### Filing discovery

`discover_from_inputs` processes master-index inputs first, then accession-index
inputs. It reuses `parse_global_master_index` and preserves its parsing errors,
warnings, source artifact digest, raw fields, row location, and candidate IDs.

Candidates are filtered by the configured inclusive date range and form tuple.
Each valid row outside them produces a warning and stays in
`DiscoveryResult.out_of_scope_rows` with a reason: `OUT_OF_SCOPE_DATE` or
`OUT_OF_SCOPE_FORM`. A row that fails both tests has the date reason.

A filing is listed once under each of its CIKs. `DiscoveryResult.filings` keeps one
entry per source row. The rows of one accession must agree, and rows that are out
of scope are compared too. If they disagree, the filing is held back:

| Reason | Rows of one accession differ in |
|---|---|
| `FORM_TYPE_CONFLICT` | form type |
| `FILING_DATE_CONFLICT` | filing date |
| `ARCHIVE_PATH_CONFLICT` | archive path CIK, for the same CIK |

A held-back filing keeps its rows and documents in the result, is listed in
`held_filings` with every reason, and produces one `CONFLICTING_FILING_METADATA`
error. It does not reach the manifest. Which company is the filer or the subject
is not inferred. Identical rows for the same CIK produce a duplicate warning.

Different company names for one CIK on one accession do not hold the filing back.
A `REGISTRANT_NAMES_DIFFER` warning records every name. The name from the latest
source is used: the most recently retrieved master index, then the later line in it.
Sources with the same retrieval time are ordered by request ID, so the choice is
repeatable but arbitrary.

`counts_by_reason` counts out-of-scope rows (`unit="row"`) and held-back filings
(`unit="filing"`). It counts source rows, so a row that appears in both a daily and
a quarterly index counts twice. A filing with several reasons counts once under
each. Rows that the parser rejects are not in these counts; each one remains as a
parser error with its raw text.

The source CIK remains a filing registrant CIK. `issuer_cik` is populated only
from an explicit `issuer_cik_by_accession` mapping. The discovery engine does
not infer issuer identity from an accession prefix.

### Exhibit inventory

`parse_accession_index_json` supplies generic document occurrences. Discovery
classifies an occurrence as `primary` when its sequence is 1 and its type equals
the filing's form type. The master index names only the complete submission file,
so it cannot identify the primary document. Sequence and type are currently read
from synthetic listings; real listings do not supply them. Every other occurrence is an
`exhibit_candidate`; this label does not establish exhibit eligibility.

The engine:

- preserves source-array order and duplicate occurrences;
- retains optional sequence, type, description, size, raw metadata, and digest;
- derives a document source URL from the source-index URL and safe relative
  path;
- records missing or invalid document URLs as structured issues;
- reports duplicate filenames without deduplicating them;
- reports an empty non-primary inventory as `MISSING_EXHIBITS`;
- preserves failed accession requests as structured request failures.

The primary filing document is not converted to an `ExhibitOccurrence`.

### Provenance and checkpoint resume

Every valid request input receives a deterministic request observation ID.
Request series IDs are stable for a URL and configuration unless explicitly
supplied. Attempt numbers and timestamps remain schema-compatible.

The active `DiscoveryConfig.configuration_id` is authoritative. An optional
`DiscoveryInput.configuration_id` must match it when supplied. Resume rejects
a checkpoint whose configuration ID differs from the active configuration.

Each checkpoint persists a deterministic configuration fingerprint covering
the start/end dates, filing-form candidates, configuration ID, schema version,
discovery timestamp, and explicit issuer mapping. Resume rejects a checkpoint
when the active configuration fingerprint differs.

`DiscoveryResult` is an immutable checkpoint containing:

- discovered filing candidates;
- out-of-scope rows with their reasons;
- document occurrences;
- request observations;
- structured errors and warnings;
- completed request IDs;
- completed request source/content metadata;
- the configuration fingerprint;
- the explicit discovery timestamp.

Before resume, the checkpoint is checked as a whole. Every completed request
ID must have exactly one corresponding completed source-metadata record,
every request observation must correspond to a completed ID, and completed
metadata must not be orphaned or duplicated. Successful text requests require
a valid source SHA-256 hash. Available filing/document provenance hashes must
match the completed source metadata. Malformed checkpoint collections return
structured integrity errors and are never normalized by dropping records.

Every prior request observation is validated with the existing schema
validator before resume dereferences or combines it. The active configuration
ID, schema version, and parser version are also checked against the prior
observation. Malformed collection types or members return structured
checkpoint-integrity errors.

A failed request or successful request with malformed or partially parsed
content may legitimately have no usable filing/document provenance. Source
ID, source path, and accession identity are compared only when corresponding
parsed provenance exists. A contradiction between metadata and existing
provenance remains an integrity error.

`resume_discovery` accepts a prior checkpoint and pending inputs. It skips
completed request attempts, detects conflicting retry metadata, and attaches
new accession request provenance to existing filing candidates. Pending
accession inventories are matched and classified against the checkpoint's
filings as well as newly discovered ones.

For a completed attempt supplied again, resume compares the prior completed
request metadata with the new input. This includes the exact source-text
SHA-256 digest for successful text requests, request kind, source ID/path,
and accession identity. Identical attempts are skipped; changed content or
metadata returns a structured `CONFLICTING_COMPLETED_REQUEST` error and does
not overwrite prior observations.

Duplicate prior observation IDs are rejected before dictionaries are
constructed, even if request-series IDs, URLs, or outcomes differ.

Resume validates filing identity across the combined prior and pending result,
using the same duplicate and conflict rules as a fresh discovery run. Identity
issues are recalculated from all rows, so repeated resumes do not repeat them.

Resume also combines prior and pending observations before validating request
series invariants. Backwards timestamps, duplicate attempts, and noncontiguous
attempt numbers return structured discovery errors immediately.

### Manifest conversion

`discovery_to_manifest` creates a manifest-compatible subset:

- filings retain master and accession request provenance;
- the rows of one accession become one filing with every registrant attached;
- each CIK becomes one registrant, with the company name from its latest filing.
  A `REGISTRANT_NAME_CHANGED` warning reports CIKs with several names;
- valid exhibit candidates become `ExhibitOccurrence` records;
- a type that does not start with `EX-` prevents exhibit conversion with a
  `MANIFEST_NOT_AN_EXHIBIT` issue;
- missing sequences or invalid source URLs prevent exhibit conversion with a
  structured issue;
- held-back filings and their exhibits are not converted, and are reported as
  `MANIFEST_CONFLICTING_FILING` and `MANIFEST_EXHIBIT_FILING_HELD`;
- orphan exhibits are not silently emitted;
- `validate_sec_manifest` is run before conversion succeeds.

The conversion does not invent a sequence, source URL, issuer link, content
version, or agreement-family assignment.

Every accession request observation is attached to the matching filing before
or after parsing, including successful requests whose content is malformed,
empty, or only partially usable. A successful HTTP/request outcome does not
assert successful parsing.

When a valid accession inventory has no document with sequence 1 and the filing's
form type, discovery emits
`MISSING_PRIMARY_DOCUMENT`. An unrelated document with the same basename is
not promoted to primary status.

## Failure policy

The engine never raises a parser exception for malformed synthetic input.
Malformed source text, invalid requests, conflicting identity, and partial
request failures are represented by structured issues. A failed request does
not establish that a filing or exhibit does not exist.

## Operational boundaries

No SEC access behavior is claimed as verified. The engine has not tested a
real User-Agent, rate limit, response format, authentication requirement,
archive availability, or large-scale coverage. A future operational adapter
must re-check current SEC guidance, use a descriptive User-Agent, cache
responses, use conservative request rates, and retain request/response
provenance.
