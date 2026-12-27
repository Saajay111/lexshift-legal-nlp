# SEC Discovery Coverage and Limitations

## Synthetic coverage

The discovery test suite covers:

- valid filing discovery and primary/exhibit classification;
- inclusive date-range and form filtering;
- duplicate filings and conflicting accession metadata;
- malformed filing archive paths;
- conflicting accession directory identity;
- custom configuration IDs and changed-configuration resume;
- changed completed source text and accession JSON during resume;
- configuration fingerprints across date, form, schema, ID, timestamp, and
  issuer-mapping dimensions;
- resume duplicate/conflict detection across checkpoints;
- malformed configuration types and issuer mappings;
- whitespace-only configuration IDs and schema versions;
- zero, malformed, and noncanonical explicit issuer CIKs;
- successful and failed accession requests;
- accession request provenance for malformed, empty, and partially parsed
  inventories;
- missing exhibit inventories;
- invalid request URLs;
- duplicate listed and header filenames;
- the primary rule: sequence 1 with the filing's form type;
- exact filename matching between listing and header page;
- every reason for holding back or not classifying a document, with counts;
- listings and header pages arriving in any order and across resumes;
- work that grows in step with the number of filings;
- missing primary-document inventory reporting;
- missing exhibit sequences;
- deterministic reruns;
- checkpoint resume;
- deterministic manifest serialization across equivalent record order;
- configuration-safe request observation IDs with explicit series IDs;
- combined retry-series chronology during resume;
- checkpoint integrity for missing, duplicated, orphaned, and inconsistent
  completed metadata;
- duplicate prior observation IDs with identical and conflicting request
  metadata;
- duplicate filing-form candidate rejection;
- prior request observation semantic validation;
- malformed checkpoint collection types and members;
- failed and malformed accession responses without parsed provenance;
- partial accession provenance and contradictory source identity;
- manifest compatibility and manifest validation.

Most tests use synthetic fixtures. The parsers are also tested against the real
samples described in `sec_real_samples.md`. No network request is made.

## Reproducibility

The engine is deterministic for identical explicit inputs and configuration.
It uses:

- exact source-text SHA-256 digests from the accepted parser;
- stable request and series IDs;
- explicit request timestamps;
- explicit discovery timestamps;
- source-array order;
- canonical manifest serialization for compatible records.

The caller must supply a distinct source ID or path when identical text from
different real artifacts must remain distinguishable.

## Known limitations

- No live SEC access, crawl, or download is implemented.
- No real SEC User-Agent or rate-limit behavior is verified.
- No coverage claim is made for all SEC filing types or historical layouts.
- The default filing-form candidate tuple is provisional and not frozen.
- The 2021–2025 date window is provisional and not frozen.
- Format support rests on two master-index excerpts, one listing, and one header
  page. No real matching set for one filing has been tested.
- Source URLs are derived from the source-index URL and safe relative path;
  no network response verifies that derivation.
- A successful index request does not prove that listed document content was
  retrieved.
- A failed request does not prove source unavailability.
- One header page matching the primary rule, plus three derived excerpts, does not show
  that the rule holds for every form type.
- A party named only in the header page is reported but not added as a registrant.
- Rows rejected by the master-index parser are errors, not part of the reason counts.
- Each out-of-scope row also gives a warning, which will be heavy on a full
  quarterly file.
- No agreement eligibility, contract completeness, duplicate-contract
  adjudication, amendment grouping, or legal classification is performed.
- No issuer resolution or filing-to-issuer inference is performed.
- Checkpoint resume is in-memory and deterministic; persistent storage,
  locking, and operational recovery are not implemented.
- Retry series validation is schema-based; transport retry policy, backoff,
  and rate limiting are not implemented.
- Configuration validation is structural; it does not establish that a
  configuration is an approved research protocol.
- Checkpoint configuration fingerprints cover the implemented discovery
  dimensions but do not validate live SEC access behavior or research approval.

## Open sampling decisions

These belong to the research protocol and are not decided by the code:

1. **Amended filings.** Are forms such as `8-K/A`, `S-1/A`, and `10-K/A` in scope? The
   default forms contain only the unamended types, and a form must match exactly, so
   every `/A` row is out of scope. Such rows are kept and counted under
   `OUT_OF_SCOPE_FORM`. Including them could add agreements that were first filed with
   an amendment, and also repeat agreements that the original filing already has.
2. **Form list and dates.** The default forms and the 2021–2025 window are provisional.

## Access assumptions requiring review

Before operational collection:

1. Re-check current SEC automated-access guidance and fair-access rules.
2. Confirm a descriptive User-Agent and contact policy.
3. Define and test conservative request rates and retry backoff.
4. Confirm supported SEC index and archive URL layouts.
5. Confirm filing-form and date-range candidates for the research protocol.
6. Decide persistent checkpoint and cache formats.
7. Define response-byte hashing and document-content verification.
8. Define source coverage and failure-rate reporting.

These assumptions remain unresolved until they are tested against approved
synthetic or live-access procedures. No live access behavior is claimed by
this implementation.
