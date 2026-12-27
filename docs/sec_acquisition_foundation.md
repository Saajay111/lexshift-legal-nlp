# SEC Acquisition Foundation (v0.5.0 Phase 1)

This phase adds typed acquisition records and an injectable transport contract.
It performs no production networking, redirect execution, filesystem persistence,
or live SEC access. It does not perform legal interpretation or agreement-family
identification. `FakeTransport` is deterministic and cannot contact a network.

## Boundaries and identity

`SelectedArtifact` identifies one explicitly selected discovery source
occurrence. Its occurrence ID remains distinct from a content-addressed
`AcquiredArtifact.artifact_id` (`sha256:<digest>`). Discovery records and the
v0.4.4 schema are unchanged. Manifest validation checks references represented
inside an acquisition manifest. The Phase 2A selection layer, described below,
checks that a selection matches its external discovery manifest.

The frozen Phase 1 identity rule is one selected artifact to one artifact
request: `selection_id` is the `artifact_request_id`. Retries retain that
request ID and use distinct attempt IDs and numbers. Multiple source
occurrences with identical bytes may point to one content-addressed blob, but
retain separate selection/request identities.

`AcquisitionAttempt` records decoded HTTP entity-byte observations. It must not
be described as a wire capture. Persisted artifact SHA-256 and byte count refer
to the exact entity bytes later written to disk; independent on-disk checking
belongs to the artifact-store phase. The schema can record `independently_verified`
but this phase does not perform that verification.

## Frozen policy

The policy validator enforces HTTPS and exact host `www.sec.gov`, one request
per second, concurrency one, at most three attempts, a maximum 25 MiB artifact,
and timeouts no greater than 10 seconds connect and 30 seconds read. Bounded
retry parameters are validated but not executed here. Runtime configuration
defaults live networking off. A real transport requires an explicitly supplied
truthful User-Agent and an established project contact arrangement; fake
transport does not.

The one-request-per-second pace is a LexShift policy. SEC public guidance gives
a maximum of 10 requests per second total, requests moderation and a declared
User-Agent, and disallows unclassified crawler activity. The local policy does
not establish SEC approval or successful access. Local rate limiting cannot
coordinate multiple processes or machines; future orchestration must prevent
uncoordinated concurrent instances or introduce coordinated enforcement.

## Transport contract

`Transport.get` performs one exchange and returns a typed `TransportResponse`.
That response records only that exchange's requested URL, status, headers, and
body; it never represents a redirect destination as already reached. Redirect
following belongs to future orchestration. The orchestration layer must validate
each HTTPS same-host target before issuing the next request. Every redirect
exchange counts as a separate request for pacing and accounting. Redirect
observations can be validated for status, URL, loop, and hop-limit constraints,
but Phase 1 does not follow redirects or issue network requests. Entity body
chunks can be consumed as a stream. The fake supports configured responses,
headers, timeouts, connection failures, and interrupted streams. The fake
validates request and response shapes and never opens sockets. An interruption
setting of `N` yields exactly the first N chunks, then raises; zero interrupts
before any chunk, and a value equal to the chunk count raises after the final
chunk has been yielded.

Header names must use HTTP field-name token syntax. Values reject CR, LF, and
other prohibited control characters (horizontal tab is allowed). Duplicate
header names are rejected case-insensitively, so lookup can return at most one
value and never chooses arbitrarily.

Attempts for one artifact request have contiguous attempt numbers and unique
IDs. They are ordered chronologically and must not overlap: for each
consecutive pair, `next_attempt.started_at >= previous_attempt.completed_at`.
An attempt may start at exactly the preceding attempt's completion timestamp.
Attempts belonging to different artifact requests are checked independently.

Successful attempts require a complete body, HTTP 2xx status, and no failure
category. Partial attempts require an incomplete body and a transport, response
validation, or HTTP failure category; retained partial entity bytes require a
SHA-256 digest. A transport failure cannot claim an HTTP status. Failed attempts
require a failure category; HTTP error responses retain the HTTP category even
when their response bodies were fully read. No attempt may use the `selection`
category, because selection errors are found before any network attempt. Only successful attempts can
support acquired artifact records. Distinct request and source-occurrence
records may share an artifact ID and canonical blob path when their bytes have
the same SHA-256 digest.

Every attempt, whether successful, failed, or partial, is bound to its selected
artifact: `requested_url` must equal the selection's `requested_url`. When no
redirect is recorded, any `final_url` must equal `requested_url`. When redirects
are recorded, `final_url` must equal the terminal redirect target; it may not be
omitted, even if the attempt failed after the redirect. It names the last URL
targeted and does not claim that URL responded.

Each attempt stores immutable redirect observations with status code, source
URL, and target URL. The schema checks recognized redirect statuses, HTTPS
`www.sec.gov` URLs, source continuity from the original request URL, loops, and
the caller-supplied hop limit. Redirect observations document provenance only;
they do not mean a destination request occurred. Future orchestration must
validate each target before issuing the next request, and count every redirect
exchange toward pacing and accounting.

## Serialization

Acquisition manifests serialize as canonical compact JSON with sorted keys and
stable collection ordering. Records that share a sort key are ordered by their
full canonical content, so input order never affects the output. Deserialization reconstructs typed records and
rejects manifests that fail structural/integrity validation. Arrays and objects
may nest at most 64 levels; deeper text raises `ValueError` before parsing. Selection digests
sort by selection ID, then full canonical content; policy fingerprints include all policy fields. No local
filesystem paths are included in these digests except the runtime output root,
which is intentionally not part of the policy fingerprint.

The default data location for later phases is `data/raw/sec_acquisition/`.
Existing `.gitignore` rule `data/raw/*` excludes its contents while retaining
`data/raw/.gitkeep`; implementation acceptance should verify this with
`git check-ignore` against a representative artifact path.

## Phase 2A discovery-backed selection boundary

`sec_selection.build_selection_set` derives records from selected occurrence
IDs. `sec_selection.validate_selection_set` accepts a typed `SecManifest` and
candidate selections. Both validate the manifest with the existing
`validate_sec_manifest` API and compute its SHA-256 from
the existing deterministic `manifest_to_json` representation encoded as UTF-8.
The caller supplies a manifest that it has loaded as a typed project record;
this repository does not currently provide a SEC manifest JSON loader.

Each selection must match one manifest `ExhibitOccurrence` exactly for
occurrence ID, accession number, source URL, and document role. Its discovery
manifest digest must match the validated manifest. Its request observation IDs
must preserve the occurrence's complete ordered provenance tuple, and each ID
must exist in the manifest's validated request observations. Empty, duplicate,
contradictory, ungrounded, or mismatched selections produce structured
`AcquisitionIssue` records. Valid outputs are sorted by selection ID and receive
a deterministic selection digest.

Selection-layer issues use the `selection` failure category. `checkpoint` is
reserved for corrupted persisted manifests and checkpoints, including an
acquisition manifest whose embedded selections are invalid.

A corrupted discovery manifest passed to the selection layer is also reported as
`selection`. That layer receives a typed in-memory `SecManifest` and cannot tell
whether it was ever saved, so it reports only that selection could not proceed.
Classifying a corrupted saved file belongs to the code that loads it.

The schema version
remains `sec-acquisition-1`: no field changed, and this repository has no code
that persists acquisition manifests, so none need migration. A reader predating
the `selection` category rejects manifests that use it rather than misreading
them. Once manifests are persisted, a further category or validation change
should be reviewed for a version bump.

The current `SecManifest` stores exhibit source occurrences but does not store
primary-document occurrence IDs and URLs as separate records. Phase 2A
therefore builds and validates `exhibit_candidate` selections only. Primary
document selection requires a discovery schema record that binds its occurrence
ID and URL to the manifest digest; this phase does not add that schema record.

## Open items

These gaps were found in the Phase 2A review and are not fixed yet:

1. A failed or partial attempt with no recorded redirect may omit `final_url`
   even when a server responded, such as an HTTP 404 or an incomplete HTTP 200.
2. `manifest_from_json` reports a corrupted saved manifest as a plain
   `ValueError`. The `checkpoint` category and individual issues are lost.
3. Text that cannot be encoded as UTF-8, such as a lone surrogate in a selection
   ID, makes `validate_manifest` and `validate_selection_set` raise
   `UnicodeEncodeError` instead of returning an issue.
