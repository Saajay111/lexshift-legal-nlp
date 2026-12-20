# SEC Metadata Schema Foundation

**Status:** Implemented typed metadata records, validation, and canonical JSON
serialization. The offline discovery engine is implemented; retrieval,
extraction, and operational screening remain future work.

## Entities and identity

The SEC schema is separate from CUAD annotation schemas.

| Entity | Identity and meaning |
|---|---|
| Research issuer | Stable internal `issuer_id`; issuer CIK is preserved as a digit string. A filing may have no resolved issuer links or multiple explicit issuer links. |
| Filing registrant | Separate `registrant_id`; optional CIK. A registrant is not automatically an agreement party. |
| Submitting entity | Separate `submitting_entity_id`; optional CIK. It may be a filing agent and is not automatically the issuer. |
| Filing | Accession number is a string key; issuer, registrant, submitting entity, and provenance references are explicit. An observed accession-prefix CIK is never used to infer issuer identity. |
| Exhibit occurrence | One source index-row occurrence in one filing. Repeated rows remain distinct by internal `occurrence_id`. Sequence, filename, and URL are not universally unique keys. |
| Agreement party | Stable `party_id`, optionally linked to a research issuer. |
| Agreement family | Stable `family_id`; party links may be empty when parties have not yet been identified. Empty party membership does not establish that no parties exist. |
| Content version | Stable `content_version_id`, with optional source-byte and normalized-text SHA-256 values. |
| Entity relationship | Explicitly typed source and target IDs, status, and final-decision evidence. Hash equality never creates a family relationship. |

CIKs, accession numbers, identifiers, and index-row sequence values remain
strings. Foreign keys are checked for every represented reference. Unresolved
filing-to-issuer links and families with no identified parties are permitted;
there is no automatic inference to fill them.

## Exhibit occurrence and request provenance

An exhibit occurrence preserves its internal ID, accession number, original
index-row sequence, filename, description, source URL, source index URL,
document type, retrieval state, content-version reference, and request
observation IDs. Required source metadata is validated; optional descriptions
and document types may be absent.

Each `RequestObservation` is an immutable attempt independent of filing records.
Its `request_series_id` groups retries; attempts in a series share one URL and
configuration, have unique contiguous attempt numbers starting at 1, and are
nondecreasing by parsed UTC instant. Equal instants are permitted; attempt
number provides the order for such ties. Different series may independently
start at attempt 1 for the same URL.

Timestamps must be ISO timestamps with an explicit UTC offset and at most six
fractional-second digits. They are parsed as instants before chronology checks
and emitted in fixed-precision UTC form; higher precision is rejected rather
than truncated.
Two status observations for one entity at the same instant are invalid.

Request result combinations are enforced:

| Outcome | HTTP status | Failure category |
|---|---|---|
| `succeeded` | Required, integer 200–299 | Must be absent |
| `failed` | May be absent, or an integer 100–599 other than 200–299 | Required |

Thus no-response transport failures are representable, and a 2xx response
cannot be labeled failed. An HTTP success records a response, not acquisition
of document content. Request observations retain parser version, schema
version, configuration ID, attempt number, timestamp, and optional diagnostic.
Credentials and personal contact information are not schema fields.

## Retrieval-state semantics

Exhibit retrieval state and source-URL request observations are validated
together:

- `not_requested`: no matching source request and no content-version link.
- `unresolved`: no matching source request outcome; a successful or failed
  source request requires a more specific state.
- `source_unavailable`: requires a separate explicit, evidence-backed
  `source_unavailable` status. A failed request alone does not establish
  unavailability; no successful retrieval or content version may be linked.
- `retrieval_failed`: requires one or more failed matching source requests and
  no successful matching request or content version.
- `response_received`: requires a successful matching request but no linked
  content version.
- `content_retrieved`: an asserted acquisition state requiring a successful
  matching request, a linked content version, and that version's source-byte
  hash.

`response_received` means only that a response was received. In this schema
version, `content_retrieved` is an assertion: the metadata-only validator
cannot verify that the digest was computed from acquired bytes or that those
bytes correspond to the intended exhibit. Actual verification requires
acquisition provenance, source-byte hashing, and validation that acquired
content matches the exhibit reference. The future acquisition pipeline must
provide those checks. A request failure is not an assertion that the filing,
exhibit, or agreement does not exist.

## Stage status and human screening

Collection, index, reference-resolution, content, extraction, and screening
statuses are represented separately. Human screening decisions use a
`ScreeningRecord` with a decision, basis, UTC review time, reviewer ID,
rationale, and typed evidence references. Evidence references use
`url:<absolute HTTP(S) URL>`, `request:<observation_id>`, or
`record:<entity_type>:<entity_id>`. Internal record evidence must identify the
screened record itself, except that an exhibit occurrence may cite its directly
assigned content version or an adjudicated `occurrence_of_version` target.
Other record types, including a filing, issuer, or another exhibit, do not
qualify merely through shared filing or issuer links. Request evidence must be
directly listed as target provenance or, for exhibits, target the exhibit's
source or source-index URL; a final decision requires a successful request.
Failed request IDs alone are technical-failure provenance, not eligibility
evidence. An independent review can cite a different external source URL
without a successful retry of the original request.

An external URL is stored as an explicitly unbound source pointer: URL syntax
does not prove that the material is relevant to the screening decision. Its
relevance requires later acquisition or human verification. The reviewer,
rationale, and evidence reference identify the decision record; the validator
does not establish the substantive adequacy of the cited material. Internal
record references establish only the permitted direct identity/linkage above;
they do not verify the referenced record's substantive evidentiary relevance.

`technical_inability_to_assess` is not an eligibility decision. Human-confirmed
inclusion or exclusion must follow a `human_screening_unresolved` status and
match a screening record for the same entity and instant. Duplicate status
instants are rejected, and confirmed decisions are terminal. Technical
collection failure therefore cannot silently become a negative eligibility
label.

## Content equivalence and relationship policy

Source-byte SHA-256 and normalized-text SHA-256 are separate optional fields;
valid digests are canonicalized to lowercase. `ContentEquivalence` distinguishes
exact source-byte equality from exact normalized-text equality and checks the
corresponding hashes. It does not imply legal identity.

The implemented relationship allow-list and endpoint directions are:

| Type | Allowed source → target |
|---|---|
| `occurrence_of_version` | exhibit occurrence → content version |
| `member_of_family` | content version or exhibit occurrence → agreement family |
| `same_family_as` | content version ↔ content version |
| `amends`, `supersedes` | content version → content version |
| `related_transaction` | agreement family ↔ agreement family |

These are exactly the relationship types currently accepted by the schema
allow-list. `supplements`, `terminates`, and `incorporates` are not currently
supported and are rejected by validation, as are all other unlisted types.
Unsupported legal relationship types must not be silently interpreted as
`same_family_as`. Adding a relationship type requires an explicit schema
change, endpoint rules, validation semantics, and regression tests.

Self-links, unsupported endpoint pairs, duplicate links, reversed duplicates
for symmetric types, conflicting adjudicated family assignments, conflicting
adjudicated occurrence-to-version links, and cycles in adjudicated `amends` or
`supersedes` edges are rejected. An adjudicated and rejected record for the
same canonical relationship is contradictory. Candidate records may coexist
with adjudicated or rejected records because they represent proposals rather
than a decision. `unresolved` is a distinct non-adjudicated state and, like
`candidate`, never establishes identity or participates in transitive
consistency checks. `same_family_as` is treated as symmetric and its adjudicated
components may not be assigned to different families. Adjudicated
`occurrence_of_version` links also propagate family consistency between an
occurrence and its content version; non-adjudicated links do not. These identity
implications are checked transitively: a rejected `same_family_as` or
`member_of_family` relationship cannot contradict an adjudicated implication.
An `occurrence_of_version` rejection conflicts with the same adjudicated pair
or an occurrence's direct `content_version_id`; sharing an agreement family
alone does not imply identical content versions.
Different relationship types between the same endpoints may coexist unless
another consistency rule above rejects them; adjudicated and rejected states
are mutually exclusive for the same canonical relationship type and endpoints.
Only `same_family_as` and `occurrence_of_version` participate in family
identity propagation. `amends`, `supersedes`, and other legal relationship
types that are explicitly added to the allow-list must retain their own
semantics and must not be treated as transitive family identity.

Relationships marked `adjudicated` or `rejected` require evidence and an
adjudicator; candidate and unresolved relationships may omit them. These checks
enforce metadata consistency, not legal conclusions. The legal meaning and appropriate
use of links such as `amends`, `supersedes`, and `related_transaction` remain
subject to research adjudication. This foundation does not select a canonical
legal version or infer family membership from hashes.

## Canonical serialization

`manifest_to_json` sorts top-level record collections by stable identifiers,
sorts unordered nested identifier tuples, normalizes timestamps to UTC and
hashes to lowercase, and orders requests by series and attempt. It preserves
meaningful request-attempt ordering and emits stable JSON for logically
equivalent manifests.

## Deliberately not established

This foundation does not discover SEC filings, contact SEC sources, retrieve
documents, extract text, determine issuer identity from accession prefixes,
decide agreement eligibility, deduplicate legal agreements, determine a latest
complete agreement version, or establish that a hash match means the same
agreement. SEC source coverage, legal relationship policy, and operational
review workflows remain future work.
