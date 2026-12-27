"""Deterministic, offline SEC filing discovery and exhibit inventory."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from enum import StrEnum
from urllib.parse import urljoin

from lexshift.sec_filing_index import (
    ParsedDocumentOccurrence,
    ParsedFilingCandidate,
    ParseIssue,
    parse_accession_index_json,
    parse_global_master_index,
)
from lexshift.sec_header_page import (
    FilingHeader,
    HeaderDocument,
    parse_filing_header_page,
)
from lexshift.sec_manifest import SecManifest, validate_sec_manifest
from lexshift.sec_schema import (
    ExhibitOccurrence,
    FailureCategory,
    Filing,
    FilingRegistrant,
    RequestObservation,
    RequestOutcome,
    RetrievalState,
    is_valid_http_url,
    parse_utc_timestamp,
    validate_request_observation,
)

DISCOVERY_PARSER_VERSION = "0.5.0"
DISCOVERY_SCHEMA_VERSION = "0.4.0"
DEFAULT_CONFIGURATION_ID = "lexshift-sec-discovery-v0.4"
DEFAULT_FILING_FORM_CANDIDATES = frozenset(
    {
        "1-a",
        "10-k",
        "10-q",
        "20-f",
        "424b2",
        "424b3",
        "424b4",
        "424b5",
        "6-k",
        "8-k",
        "d",
        "def 14a",
        "f-1",
        "f-3",
        "f-4",
        "s-1",
        "s-3",
        "s-4",
        "s-8",
    }
)


class DiscoveryInputKind(StrEnum):
    MASTER_INDEX = "master_index"
    ACCESSION_INDEX = "accession_index"
    HEADER_PAGE = "header_page"


class DocumentRole(StrEnum):
    PRIMARY = "primary"
    EXHIBIT_CANDIDATE = "exhibit_candidate"
    OTHER = "other"
    UNCLASSIFIED = "unclassified"


class DocumentReason(StrEnum):
    """Why a document is held back or unclassified. Such a document is never converted."""

    NO_MATCHING_FILING = "NO_MATCHING_FILING"
    FILING_HELD = "FILING_HELD"
    HEADER_PAGES_DISAGREE = "HEADER_PAGES_DISAGREE"
    HEADER_FORM_CONFLICT = "HEADER_FORM_CONFLICT"
    LISTINGS_DISAGREE = "LISTINGS_DISAGREE"
    FILE_NOT_LISTED = "FILE_NOT_LISTED"
    DUPLICATE_HEADER_FILENAME = "DUPLICATE_HEADER_FILENAME"
    DUPLICATE_LISTED_FILENAME = "DUPLICATE_LISTED_FILENAME"
    INVALID_HEADER_ENTRY = "INVALID_HEADER_ENTRY"
    HEADER_TYPE_MISSING = "HEADER_TYPE_MISSING"
    HEADER_NOT_SUPPLIED = "HEADER_NOT_SUPPLIED"
    HEADER_UNUSABLE = "HEADER_UNUSABLE"
    NOT_IN_HEADER = "NOT_IN_HEADER"
    SUBMISSION_FILE = "SUBMISSION_FILE"


class FilingReason(StrEnum):
    """Why a master-index row or a filing is not used downstream."""

    OUT_OF_SCOPE_DATE = "OUT_OF_SCOPE_DATE"
    OUT_OF_SCOPE_FORM = "OUT_OF_SCOPE_FORM"
    ARCHIVE_PATH_CONFLICT = "ARCHIVE_PATH_CONFLICT"
    FILING_DATE_CONFLICT = "FILING_DATE_CONFLICT"
    FORM_TYPE_CONFLICT = "FORM_TYPE_CONFLICT"


@dataclass(frozen=True)
class DiscoveryConfig:
    start_date: date
    end_date: date
    discovery_timestamp: str
    filing_forms: tuple[str, ...] = tuple(sorted(DEFAULT_FILING_FORM_CANDIDATES))
    configuration_id: str = DEFAULT_CONFIGURATION_ID
    schema_version: str = DISCOVERY_SCHEMA_VERSION
    issuer_cik_by_accession: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class DiscoveryInput:
    kind: DiscoveryInputKind
    requested_url: str
    retrieved_at: str
    text: str | None = None
    outcome: RequestOutcome = RequestOutcome.SUCCEEDED
    http_status: int | None = 200
    failure_category: FailureCategory | None = None
    attempt_number: int = 1
    request_series_id: str | None = None
    configuration_id: str | None = None
    diagnostic: str | None = None
    source_id: str | None = None
    source_path: str | None = None
    accession_number: str | None = None


@dataclass(frozen=True)
class DiscoveryIssue:
    code: str
    message: str
    location: str
    requested_url: str | None = None
    request_observation_id: str | None = None
    raw_record: str | None = None


@dataclass(frozen=True)
class DiscoveredFiling:
    candidate: ParsedFilingCandidate
    issuer_cik: str | None
    request_observation_ids: tuple[str, ...]
    discovered_at: str


@dataclass(frozen=True)
class DiscoveredDocument:
    occurrence: ParsedDocumentOccurrence
    role: DocumentRole
    source_url: str | None
    request_observation_ids: tuple[str, ...]
    discovered_at: str
    reason: DocumentReason | None = None
    header_record_location: str | None = None


@dataclass(frozen=True)
class DiscoveredListing:
    """One parsed ``index.json``, kept so that documents can be rebuilt on resume."""

    accession_number: str
    cik: str | None
    requested_url: str
    request_observation_id: str
    source_id: str
    source_path: str | None
    source_artifact_sha256: str | None
    occurrences: tuple[ParsedDocumentOccurrence, ...]


@dataclass(frozen=True)
class DiscoveredHeader:
    """One parsed header page, kept so that documents can be rebuilt on resume."""

    requested_url: str
    request_observation_id: str
    header: FilingHeader


@dataclass(frozen=True)
class OutOfScopeRow:
    """A valid master-index row outside the configured dates or forms."""

    accession_number: str
    cik: str
    company_name: str
    form_type: str
    filing_date: str
    path_cik: str
    reason: FilingReason
    record_location: str
    request_observation_id: str


@dataclass(frozen=True)
class HeldFiling:
    """An in-scope filing withheld because its master-index rows disagree."""

    accession_number: str
    reasons: tuple[FilingReason, ...]


@dataclass(frozen=True)
class ReasonCount:
    """``unit`` is "row", "filing", or "document", so that units are never mixed."""

    reason: FilingReason | DocumentReason
    unit: str
    count: int


@dataclass(frozen=True)
class DiscoveryResult:
    filings: tuple[DiscoveredFiling, ...]
    documents: tuple[DiscoveredDocument, ...]
    requests: tuple[RequestObservation, ...]
    errors: tuple[DiscoveryIssue, ...]
    warnings: tuple[DiscoveryIssue, ...]
    completed_request_ids: tuple[str, ...]
    discovery_timestamp: str
    configuration_id: str
    configuration_fingerprint: str
    completed_request_metadata: tuple[CompletedRequestMetadata, ...] = ()
    out_of_scope_rows: tuple[OutOfScopeRow, ...] = ()
    listings: tuple[DiscoveredListing, ...] = ()
    headers: tuple[DiscoveredHeader, ...] = ()

    @property
    def held_filings(self) -> tuple[HeldFiling, ...]:
        """In-scope filings whose rows, including out-of-scope rows, disagree."""
        rows_by_accession: dict[str, list[_RowIdentity]] = {}
        for filing in self.filings:
            identity = _filing_row_identity(filing)
            rows_by_accession.setdefault(identity.accession_number, []).append(identity)
        for row in self.out_of_scope_rows:
            if row.accession_number in rows_by_accession:
                rows_by_accession[row.accession_number].append(_scope_row_identity(row))
        held = []
        for accession, rows in sorted(rows_by_accession.items()):
            reasons = _conflict_reasons(rows)
            if reasons:
                held.append(HeldFiling(accession, reasons))
        return tuple(held)

    @property
    def counts_by_reason(self) -> tuple[ReasonCount, ...]:
        """Count out-of-scope rows, held filings, and documents that have a reason.

        A filing counts once for each of its reasons. A document has one reason.
        """
        counts = Counter((row.reason, "row") for row in self.out_of_scope_rows)
        counts.update(
            (reason, "filing") for held in self.held_filings for reason in held.reasons
        )
        counts.update(
            (document.reason, "document")
            for document in self.documents
            if document.reason is not None
        )
        return tuple(
            ReasonCount(reason, unit, count)
            for (reason, unit), count in sorted(counts.items())
        )


@dataclass(frozen=True)
class CompletedRequestMetadata:
    observation_id: str
    kind: DiscoveryInputKind
    source_artifact_sha256: str | None
    source_id: str | None
    source_path: str | None
    accession_number: str | None


def _stable_id(prefix: str, *parts: object) -> str:
    payload = json.dumps(parts, ensure_ascii=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"{prefix}-{digest[:24]}"


def _series_id(item: DiscoveryInput, config: DiscoveryConfig) -> str:
    if item.request_series_id is not None:
        return item.request_series_id
    return _stable_id(
        "sec-request-series",
        item.requested_url,
        config.configuration_id,
    )


def _observation_id(item: DiscoveryInput, config: DiscoveryConfig) -> str:
    return _stable_id(
        "sec-request",
        _series_id(item, config),
        item.attempt_number,
        item.requested_url,
        _config_fingerprint(config),
    )


def _issue(
    code: str,
    message: str,
    location: str,
    *,
    requested_url: str | None = None,
    request_observation_id: str | None = None,
    raw_record: str | None = None,
) -> DiscoveryIssue:
    return DiscoveryIssue(
        code=code,
        message=message,
        location=location,
        requested_url=requested_url,
        request_observation_id=request_observation_id,
        raw_record=raw_record,
    )


def _valid_checkpoint_id(value: object) -> bool:
    if not isinstance(value, str) or not str.strip(value):
        return False
    try:
        hash(value)
    except TypeError:
        return False
    return True


def _preserved_checkpoint_errors(
    previous: DiscoveryResult,
) -> tuple[DiscoveryIssue, ...]:
    if not isinstance(previous.errors, tuple):
        return ()
    return tuple(
        error
        for error in previous.errors
        if isinstance(error, DiscoveryIssue)
    )


def _request_observation(
    item: DiscoveryInput,
    config: DiscoveryConfig,
) -> tuple[RequestObservation | None, DiscoveryIssue | None]:
    if not isinstance(item.kind, DiscoveryInputKind):
        return None, _issue(
            "INVALID_REQUEST_KIND",
            "request kind must be a DiscoveryInputKind.",
            "$",
            requested_url=item.requested_url,
        )
    if not is_valid_http_url(item.requested_url):
        return None, _issue(
            "INVALID_REQUEST_URL",
            "requested_url must be a valid absolute HTTP(S) URL.",
            "$",
            requested_url=item.requested_url,
        )
    if (
        item.configuration_id is not None
        and item.configuration_id != config.configuration_id
    ):
        return None, _issue(
            "CONFIGURATION_ID_MISMATCH",
            "request configuration_id must match the active discovery configuration.",
            "$",
            requested_url=item.requested_url,
        )
    if parse_utc_timestamp(item.retrieved_at) is None:
        return None, _issue(
            "INVALID_REQUEST_TIMESTAMP",
            "retrieved_at must include a valid explicit UTC offset.",
            "$",
            requested_url=item.requested_url,
        )
    if item.outcome == RequestOutcome.SUCCEEDED:
        if not isinstance(item.text, str):
            return None, _issue(
                "MISSING_REQUEST_TEXT",
                "successful requests require text.",
                "$",
                requested_url=item.requested_url,
            )
    elif item.outcome == RequestOutcome.FAILED:
        if item.text is not None:
            return None, _issue(
                "UNEXPECTED_REQUEST_TEXT",
                "failed requests must not contain text.",
                "$",
                requested_url=item.requested_url,
            )
    else:
        return None, _issue(
            "INVALID_REQUEST_OUTCOME",
            "outcome must be a RequestOutcome.",
            "$",
            requested_url=item.requested_url,
        )

    observation = RequestObservation(
        observation_id=_observation_id(item, config),
        request_series_id=_series_id(item, config),
        requested_url=item.requested_url,
        retrieved_at=item.retrieved_at,
        attempt_number=item.attempt_number,
        outcome=item.outcome,
        http_status=item.http_status,
        failure_category=item.failure_category,
        parser_version=DISCOVERY_PARSER_VERSION,
        schema_version=config.schema_version,
        configuration_id=config.configuration_id,
        diagnostic=item.diagnostic,
    )
    errors = validate_request_observation(observation)
    if errors:
        return None, _issue(
            "INVALID_REQUEST_OBSERVATION",
            "; ".join(errors),
            "$",
            requested_url=item.requested_url,
        )
    return observation, None


def _completed_request_metadata(
    item: DiscoveryInput,
    observation: RequestObservation,
) -> CompletedRequestMetadata:
    source_artifact_sha256 = None
    if isinstance(item.text, str):
        try:
            source_artifact_sha256 = hashlib.sha256(
                item.text.encode("utf-8")
            ).hexdigest()
        except UnicodeEncodeError:
            source_artifact_sha256 = None
    return CompletedRequestMetadata(
        observation_id=observation.observation_id,
        kind=item.kind,
        source_artifact_sha256=source_artifact_sha256,
        source_id=item.source_id,
        source_path=item.source_path,
        accession_number=item.accession_number,
    )


def _completed_request_metadata_matches(
    prior: CompletedRequestMetadata,
    item: DiscoveryInput,
    observation: RequestObservation,
) -> bool:
    current = _completed_request_metadata(item, observation)
    return prior == current


def _config_issues(config: DiscoveryConfig) -> tuple[DiscoveryIssue, ...]:
    issues: list[DiscoveryIssue] = []
    if type(config.start_date) is not date or type(config.end_date) is not date:
        issues.append(_issue(
            "INVALID_DATE_TYPE",
            "start_date and end_date must be date objects.",
            "$",
        ))
    elif config.start_date > config.end_date:
        issues.append(_issue(
            "INVALID_DATE_RANGE",
            "start_date must not be later than end_date.",
            "$",
        ))
    if not isinstance(config.filing_forms, tuple):
        issues.append(_issue(
            "INVALID_FILING_FORMS",
            "filing_forms must be a tuple of non-empty strings.",
            "$",
        ))
    elif not config.filing_forms:
        issues.append(_issue(
            "INVALID_FILING_FORMS",
            "filing_forms must not be empty.",
            "$",
        ))
    elif any(
        not isinstance(form, str)
        or not form
        or form != form.strip()
        for form in config.filing_forms
    ):
        issues.append(_issue(
            "INVALID_FILING_FORMS",
            "filing_forms must contain only trimmed, non-empty strings.",
            "$",
        ))
    elif len(config.filing_forms) != len({
        form.casefold() for form in config.filing_forms
    }):
        issues.append(_issue(
            "DUPLICATE_FILING_FORMS",
            "filing_forms must not contain duplicate candidates.",
            "$",
        ))
    if parse_utc_timestamp(config.discovery_timestamp) is None:
        issues.append(_issue(
            "INVALID_DISCOVERY_TIMESTAMP",
            "discovery_timestamp must include a valid explicit UTC offset.",
            "$",
        ))
    if (
        not isinstance(config.configuration_id, str)
        or not config.configuration_id.strip()
    ):
        issues.append(_issue(
            "INVALID_CONFIGURATION_ID",
            "configuration_id must be non-empty.",
            "$",
        ))
    if (
        not isinstance(config.schema_version, str)
        or not config.schema_version.strip()
    ):
        issues.append(_issue(
            "INVALID_SCHEMA_VERSION",
            "schema_version must be a non-empty string.",
            "$",
        ))
    if not isinstance(config.issuer_cik_by_accession, Mapping):
        issues.append(_issue(
            "INVALID_ISSUER_MAPPING",
            "issuer_cik_by_accession must be a mapping.",
            "$",
        ))
    else:
        normalized_accessions: set[str] = set()
        for accession, cik in config.issuer_cik_by_accession.items():
            normalized = _canonical_accession_key(accession)
            if normalized is None:
                issues.append(_issue(
                    "INVALID_ISSUER_MAPPING",
                    "issuer mapping keys must be 18-digit or canonical accessions.",
                    "$",
                ))
                continue
            if normalized in normalized_accessions:
                issues.append(_issue(
                    "INVALID_ISSUER_MAPPING",
                    "issuer mapping contains duplicate normalized accession keys.",
                    "$",
                ))
            normalized_accessions.add(normalized)
            if not isinstance(cik, str) or re.fullmatch(r"[0-9]{10}", cik) is None:
                issues.append(_issue(
                    "INVALID_ISSUER_CIK",
                    "issuer mapping CIKs must be canonical 10-digit strings.",
                    "$",
                ))
            elif cik == "0000000000":
                issues.append(_issue(
                    "INVALID_ISSUER_CIK",
                    "issuer mapping CIKs must be non-zero.",
                    "$",
                ))
    return tuple(issues)


def _config_fingerprint(config: DiscoveryConfig) -> str:
    issuer_mapping = {}
    if isinstance(config.issuer_cik_by_accession, Mapping):
        for key, value in config.issuer_cik_by_accession.items():
            normalized = _canonical_accession_key(key)
            if normalized is not None:
                issuer_mapping[normalized] = value
    parsed_discovery_timestamp = parse_utc_timestamp(config.discovery_timestamp)
    payload = (
        config.start_date.isoformat()
        if type(config.start_date) is date
        else repr(config.start_date),
        config.end_date.isoformat()
        if type(config.end_date) is date
        else repr(config.end_date),
        _canonical_filing_forms(config)
        if isinstance(config.filing_forms, tuple)
        and all(isinstance(form, str) for form in config.filing_forms)
        else repr(config.filing_forms),
        config.configuration_id,
        config.schema_version,
        parsed_discovery_timestamp.isoformat()
        if parsed_discovery_timestamp is not None
        else config.discovery_timestamp,
        tuple(sorted(issuer_mapping.items())),
    )
    encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _canonical_filing_forms(config: DiscoveryConfig) -> tuple[str, ...]:
    if not isinstance(config.filing_forms, tuple):
        return ()
    return tuple(sorted({
        form.casefold()
        for form in config.filing_forms
        if isinstance(form, str)
    }))


def _parser_issue(
    issue: ParseIssue,
    *,
    requested_url: str,
    observation_id: str,
) -> DiscoveryIssue:
    return _issue(
        issue.code,
        issue.message,
        issue.provenance.record_location,
        requested_url=requested_url,
        request_observation_id=observation_id,
        raw_record=issue.raw_record,
    )


@dataclass(frozen=True)
class _RowIdentity:
    accession_number: str
    cik: str
    company_name: str
    form_type: str
    filing_date: str
    path_cik: str


def _padded_cik(value: str) -> str:
    return value.lstrip("0").zfill(10)


def _filing_row_identity(filing: DiscoveredFiling) -> _RowIdentity:
    candidate = filing.candidate
    return _RowIdentity(
        candidate.filing.accession_number,
        _padded_cik(candidate.registrant.cik or ""),
        candidate.registrant.name or "",
        candidate.filing.form_type.casefold(),
        candidate.filing.filing_date,
        _padded_cik(candidate.path_cik),
    )


def _scope_row_identity(row: OutOfScopeRow) -> _RowIdentity:
    return _RowIdentity(
        row.accession_number,
        _padded_cik(row.cik),
        row.company_name,
        row.form_type.casefold(),
        row.filing_date,
        _padded_cik(row.path_cik),
    )


def _conflict_reasons(rows: list[_RowIdentity]) -> tuple[FilingReason, ...]:
    """Compare rows of one accession. Paths may differ between CIKs; names are not compared."""
    reasons: list[FilingReason] = []
    ciks = {row.cik for row in rows}
    if len({(row.cik, row.path_cik) for row in rows}) > len(ciks):
        reasons.append(FilingReason.ARCHIVE_PATH_CONFLICT)
    if len({row.filing_date for row in rows}) > 1:
        reasons.append(FilingReason.FILING_DATE_CONFLICT)
    if len({row.form_type for row in rows}) > 1:
        reasons.append(FilingReason.FORM_TYPE_CONFLICT)
    return tuple(reasons)


def _latest_rows_by_cik(
    rows: list[DiscoveredFiling],
    retrieved_at: Mapping[str, datetime | None],
) -> dict[str, DiscoveredFiling]:
    """Pick, for each CIK of one accession, the row from the latest source.

    The latest source is the most recently retrieved master index, then the later
    line in it. Equal retrieval times are ordered by request ID, which is arbitrary
    but does not depend on input order.
    """
    def source_order(row: DiscoveredFiling) -> tuple[datetime, str, int]:
        request_id = row.request_observation_ids[0]
        line = row.candidate.provenance.record_location.removeprefix("line:")
        return (
            retrieved_at.get(request_id) or datetime.min.replace(tzinfo=UTC),
            request_id,
            int(line) if line.isdecimal() else 0,
        )

    return {
        _filing_row_identity(row).cik: row for row in sorted(rows, key=source_order)
    }


def _retrieval_times(
    requests: tuple[RequestObservation, ...],
) -> dict[str, datetime | None]:
    return {
        request.observation_id: parse_utc_timestamp(request.retrieved_at)
        for request in requests
    }


_FOLDER_CIK_RE = re.compile(r"/edgar/data/([0-9]{1,10})/")


def _document_source_url(source_index_url: str, relative_path: str) -> str:
    return urljoin(source_index_url, relative_path)


def _canonical_accession(value: str) -> str:
    digits = value.replace("-", "")
    if len(digits) != 18:
        return value
    return f"{digits[:10]}-{digits[10:12]}-{digits[12:]}"


def _canonical_accession_key(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    if re.fullmatch(r"[0-9]{18}", value):
        return _canonical_accession(value)
    if re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", value):
        return value
    return None


def _issuer_ciks(config: DiscoveryConfig) -> dict[str | None, str]:
    return {
        _canonical_accession_key(accession): cik
        for accession, cik in config.issuer_cik_by_accession.items()
    }


def _sort_result(result: DiscoveryResult) -> DiscoveryResult:
    filings = tuple(sorted(
        result.filings,
        key=lambda item: (
            item.candidate.filing.accession_number,
            item.candidate.candidate_id,
            item.request_observation_ids,
        ),
    ))
    documents = tuple(sorted(
        result.documents,
        key=lambda item: (
            item.occurrence.accession_number or "",
            item.occurrence.document_order,
            item.occurrence.document_occurrence_id,
        ),
    ))
    requests = tuple(sorted(
        result.requests,
        key=lambda item: (item.request_series_id, item.attempt_number),
    ))
    completed = tuple(sorted(set(result.completed_request_ids)))
    errors = tuple(sorted(
        result.errors,
        key=lambda item: (
            item.code,
            item.location,
            item.request_observation_id or "",
            item.requested_url or "",
            item.raw_record or "",
        ),
    ))
    warnings = tuple(sorted(
        result.warnings,
        key=lambda item: (
            item.code,
            item.location,
            item.request_observation_id or "",
            item.requested_url or "",
            item.raw_record or "",
        ),
    ))
    out_of_scope_rows = tuple(sorted(
        result.out_of_scope_rows,
        key=lambda row: (
            row.accession_number,
            row.request_observation_id,
            row.record_location,
        ),
    ))
    listings = tuple(sorted(
        result.listings, key=lambda item: item.request_observation_id
    ))
    headers = tuple(sorted(
        result.headers, key=lambda item: item.request_observation_id
    ))
    completed_metadata = tuple(sorted(
        result.completed_request_metadata,
        key=lambda item: item.observation_id,
    ))
    return replace(
        result,
        filings=filings,
        documents=documents,
        requests=requests,
        errors=errors,
        warnings=warnings,
        completed_request_ids=completed,
        completed_request_metadata=completed_metadata,
        out_of_scope_rows=out_of_scope_rows,
        listings=listings,
        headers=headers,
    )


_IDENTITY_ISSUE_CODES = frozenset(
    {
        "CONFLICTING_FILING_METADATA",
        "DUPLICATE_FILING",
        "REGISTRANT_NAME_CHANGED",
        "REGISTRANT_NAMES_DIFFER",
    }
)


def _with_identity_issues(result: DiscoveryResult) -> DiscoveryResult:
    """Replace filing-identity issues with ones derived from all rows in the result."""
    errors = [item for item in result.errors if item.code not in _IDENTITY_ISSUE_CODES]
    warnings = [item for item in result.warnings if item.code not in _IDENTITY_ISSUE_CODES]
    held = {item.accession_number: item.reasons for item in result.held_filings}
    first_requests: dict[str, str] = {}
    seen_rows: set[_RowIdentity] = set()
    rows_by_accession: dict[str, list[DiscoveredFiling]] = {}
    for filing in sorted(
        result.filings,
        key=lambda item: (
            item.candidate.filing.accession_number,
            item.request_observation_ids,
            item.candidate.candidate_id,
        ),
    ):
        identity = _filing_row_identity(filing)
        request_id = filing.request_observation_ids[0]
        first_requests.setdefault(identity.accession_number, request_id)
        rows_by_accession.setdefault(identity.accession_number, []).append(filing)
        if identity in seen_rows:
            warnings.append(_issue(
                "DUPLICATE_FILING",
                "the same filing metadata was discovered more than once.",
                "filing",
                request_observation_id=request_id,
                raw_record=filing.candidate.raw_row,
            ))
        seen_rows.add(identity)
    for accession, reasons in held.items():
        errors.append(_issue(
            "CONFLICTING_FILING_METADATA",
            f"filing is held back because its rows disagree: {', '.join(reasons)}.",
            "filing",
            request_observation_id=first_requests[accession],
            raw_record=accession,
        ))
    retrieved_at = _retrieval_times(result.requests)
    names_by_cik: dict[str, set[str]] = {}
    for accession, rows in rows_by_accession.items():
        filing_names: dict[str, set[str]] = {}
        for row in rows:
            identity = _filing_row_identity(row)
            filing_names.setdefault(identity.cik, set()).add(identity.company_name)
        for cik, latest in _latest_rows_by_cik(rows, retrieved_at).items():
            latest_name = _filing_row_identity(latest).company_name
            if accession not in held:
                names_by_cik.setdefault(cik, set()).add(latest_name)
            if len(filing_names[cik]) > 1:
                names = ", ".join(repr(name) for name in sorted(filing_names[cik]))
                warnings.append(_issue(
                    "REGISTRANT_NAMES_DIFFER",
                    f"CIK {cik} has several names on this filing: {names}; "
                    f"the latest source's name is {latest_name!r}.",
                    "filing",
                    request_observation_id=latest.request_observation_ids[0],
                    raw_record=accession,
                ))
    for cik, names in names_by_cik.items():
        if len(names) > 1:
            warnings.append(_issue(
                "REGISTRANT_NAME_CHANGED",
                f"CIK {cik} has {len(names)} names; the latest filing's name is used.",
                "registrant",
                raw_record=cik,
            ))
    return replace(result, errors=tuple(errors), warnings=tuple(warnings))


_COMBINATION_ISSUE_CODES = frozenset(
    {
        "DUPLICATE_HEADER_FILENAME",
        "DUPLICATE_LISTED_FILENAME",
        "FILES_NOT_IN_HEADER",
        "FILE_NOT_LISTED",
        "HEADER_CIKS_DIFFER",
        "HEADER_DATE_DIFFERS",
        "HEADER_FORM_CONFLICT",
        "HEADER_PAGES_DISAGREE",
        "INVALID_DOCUMENT_URL",
        "LISTINGS_DISAGREE",
        "MISSING_ACCESSION_INDEX",
        "MISSING_EXHIBITS",
        "MISSING_HEADER_PAGE",
        "MISSING_PRIMARY_DOCUMENT",
        "ORPHAN_ACCESSION_INDEX",
        "ORPHAN_HEADER_PAGE",
    }
)


def _cik_order(cik: str | None) -> tuple[bool, int]:
    return (cik is None, int(cik or 0))


def _header_cik(header: DiscoveredHeader) -> str | None:
    """Return the CIK of the folder that a header page was requested from."""
    match = _FOLDER_CIK_RE.search(header.requested_url)
    return match.group(1) if match else None


def _header_occurrence(
    page: DiscoveredHeader,
    entry: HeaderDocument,
) -> ParsedDocumentOccurrence:
    """Represent a header entry that has no listing row of its own."""
    return ParsedDocumentOccurrence(
        document_occurrence_id=entry.document_occurrence_id,
        accession_number=page.header.accession_number,
        document_order=entry.document_order,
        index_row_sequence=entry.sequence,
        filename=entry.filename or "",
        relative_path=entry.filename or "",
        document_type=entry.document_type,
        description=entry.description,
        size_bytes=None,
        source_index_url=page.requested_url,
        retrieval_state=RetrievalState.NOT_REQUESTED,
        provenance=replace(
            page.header.provenance, record_location=entry.record_location
        ),
    )


class _FilingCombiner:
    """Match one filing's listing and header page, and classify its documents."""

    def __init__(
        self,
        accession: str,
        rows: list[DiscoveredFiling],
        listings: list[DiscoveredListing],
        headers: list[DiscoveredHeader],
        *,
        filing_held: bool,
        header_requested: bool,
        discovered_at: str,
    ) -> None:
        self.accession = accession
        self.rows = rows
        # The lowest CIK's folder is used when several hold the same filing.
        self.listings = sorted(
            listings,
            key=lambda item: (
                _cik_order(item.cik), item.requested_url, item.request_observation_id
            ),
        )
        self.headers = sorted(
            headers,
            key=lambda item: (
                _cik_order(_header_cik(item)),
                item.requested_url,
                item.request_observation_id,
            ),
        )
        self.header_requested = header_requested
        self.discovered_at = discovered_at
        self.errors: list[DiscoveryIssue] = []
        self.warnings: list[DiscoveryIssue] = []
        self.documents: list[DiscoveredDocument] = []
        self.forms = {row.candidate.filing.form_type.casefold() for row in rows}
        self.headers_agree = len({
            item.header.provenance.source_artifact_sha256 for item in headers
        }) <= 1
        self.listings_agree = len({
            tuple(sorted(row.relative_path for row in item.occurrences))
            for item in listings
        }) <= 1
        self.page = self.headers[0] if headers and self.headers_agree else None
        self.filing_reason = self._filing_reason(filing_held)

    def _report(
        self,
        issues: list[DiscoveryIssue],
        code: str,
        message: str,
        source: DiscoveredListing | DiscoveredHeader,
        location: str = "$",
    ) -> None:
        issues.append(_issue(
            code,
            message,
            location,
            requested_url=source.requested_url,
            request_observation_id=source.request_observation_id,
            raw_record=self.accession,
        ))

    def _filing_reason(self, filing_held: bool) -> DocumentReason | None:
        """Report filing-level problems; return the reason that holds every document."""
        reasons: list[DocumentReason] = []
        if not self.rows:
            for listing in self.listings:
                self._report(
                    self.errors, "ORPHAN_ACCESSION_INDEX",
                    "accession index has no matching discovered filing.", listing,
                )
            for page in self.headers:
                self._report(
                    self.errors, "ORPHAN_HEADER_PAGE",
                    "header page has no matching discovered filing.", page,
                )
            reasons.append(DocumentReason.NO_MATCHING_FILING)
        elif filing_held:
            reasons.append(DocumentReason.FILING_HELD)
        if not self.headers_agree:
            self._report(
                self.errors, "HEADER_PAGES_DISAGREE",
                f"{len(self.headers)} header pages for this filing have different content.",
                self.headers[0],
            )
            reasons.append(DocumentReason.HEADER_PAGES_DISAGREE)
        if self.page is not None and self.rows and self._compare_header_with_rows():
            reasons.append(DocumentReason.HEADER_FORM_CONFLICT)
        if not self.listings_agree:
            self._report(
                self.errors, "LISTINGS_DISAGREE",
                f"{len(self.listings)} listings for this filing name different files.",
                self.listings[0],
            )
            reasons.append(DocumentReason.LISTINGS_DISAGREE)
        return reasons[0] if reasons else None

    def _compare_header_with_rows(self) -> bool:
        """Compare header facts with the master rows; return whether the form differs."""
        assert self.page is not None
        header = self.page.header
        dates = sorted({row.candidate.filing.filing_date for row in self.rows})
        if header.filing_date is not None and header.filing_date not in dates:
            self._report(
                self.warnings, "HEADER_DATE_DIFFERS",
                f"header date {header.filing_date} differs from master date "
                f"{', '.join(dates)}; the master date is used.",
                self.page,
            )
        master_ciks = {_filing_row_identity(row).cik for row in self.rows}
        header_ciks = set(header.roles_by_cik)
        if master_ciks != header_ciks:
            only_header = ", ".join(sorted(header_ciks - master_ciks)) or "none"
            only_master = ", ".join(sorted(master_ciks - header_ciks)) or "none"
            self._report(
                self.warnings, "HEADER_CIKS_DIFFER",
                f"CIKs only in the header: {only_header}; only in the master index: "
                f"{only_master}. Registrants still come from the master index.",
                self.page,
            )
        if header.form_type.casefold() in self.forms:
            return False
        forms = sorted({row.candidate.filing.form_type for row in self.rows})
        self._report(
            self.errors, "HEADER_FORM_CONFLICT",
            f"header form {header.form_type!r} differs from master form "
            f"{', '.join(repr(form) for form in forms)}.",
            self.page,
        )
        return True

    def _roles(self, entries: tuple[HeaderDocument, ...]) -> dict[int, DocumentRole]:
        possible_primary = [
            entry.document_order
            for entry in entries
            if entry.sequence is not None
            and entry.sequence.lstrip("0") == "1"
            and entry.document_type is not None
            and entry.document_type.casefold() in self.forms
        ]
        roles: dict[int, DocumentRole] = {}
        for entry in entries:
            if entry.document_type is None:
                role = DocumentRole.UNCLASSIFIED
            elif possible_primary == [entry.document_order]:
                role = DocumentRole.PRIMARY
            elif entry.document_type.casefold().startswith("ex-"):
                role = DocumentRole.EXHIBIT_CANDIDATE
            else:
                role = DocumentRole.OTHER
            roles[entry.document_order] = role
        return roles

    def _add(
        self,
        occurrence: ParsedDocumentOccurrence,
        role: DocumentRole,
        reason: DocumentReason | None,
        sources: tuple[DiscoveredListing | DiscoveredHeader, ...],
        entry: HeaderDocument | None = None,
    ) -> None:
        source_url: str | None = None
        if occurrence.relative_path:
            source_url = _document_source_url(
                sources[0].requested_url, occurrence.relative_path
            )
            if not is_valid_http_url(source_url):
                self._report(
                    self.errors, "INVALID_DOCUMENT_URL",
                    "derived document URL is not a valid absolute HTTP(S) URL.",
                    sources[0], occurrence.provenance.record_location,
                )
                source_url = None
        self.documents.append(DiscoveredDocument(
            occurrence=occurrence,
            role=role,
            source_url=source_url,
            request_observation_ids=tuple(
                source.request_observation_id for source in sources
            ),
            discovered_at=self.discovered_at,
            reason=self.filing_reason or reason,
            header_record_location=entry.record_location if entry else None,
        ))

    def _unmatched_reason(self, filename: str) -> DocumentReason:
        if filename in {
            f"{self.accession}.txt",
            f"{self.accession}-index.html",
            f"{self.accession}-index-headers.html",
        }:
            return DocumentReason.SUBMISSION_FILE
        if self.page is not None:
            return DocumentReason.NOT_IN_HEADER
        if self.header_requested:
            return DocumentReason.HEADER_UNUSABLE
        return DocumentReason.HEADER_NOT_SUPPLIED

    def combine(self) -> None:
        entries = self.page.header.documents if self.page is not None else ()
        roles = self._roles(entries)
        entries_by_name: dict[str, list[HeaderDocument]] = {}
        for entry in entries:
            if entry.filename is not None:
                entries_by_name.setdefault(entry.filename, []).append(entry)
        listings = self.listings[:1] if self.listings_agree else self.listings
        listed_names: set[str] = set()
        unlisted_in_header = 0
        for listing in listings:
            name_counts = Counter(row.relative_path for row in listing.occurrences)
            listed_names.update(name_counts)
            for name, count in name_counts.items():
                if count > 1:
                    self._report(
                        self.warnings, "DUPLICATE_LISTED_FILENAME",
                        f"filename {name!r} is listed {count} times.", listing,
                    )
            for row in listing.occurrences:
                matches = entries_by_name.get(row.relative_path, [])
                if name_counts[row.relative_path] > 1:
                    self._add(
                        row, DocumentRole.UNCLASSIFIED,
                        DocumentReason.DUPLICATE_LISTED_FILENAME, (listing,),
                    )
                elif not matches:
                    reason = self._unmatched_reason(row.relative_path)
                    unlisted_in_header += reason == DocumentReason.NOT_IN_HEADER
                    self._add(row, DocumentRole.UNCLASSIFIED, reason, (listing,))
                elif len(matches) == 1:
                    entry = matches[0]
                    assert self.page is not None
                    self._add(
                        replace(
                            row,
                            index_row_sequence=entry.sequence,
                            document_type=entry.document_type,
                            description=entry.description,
                        ),
                        roles[entry.document_order],
                        DocumentReason.HEADER_TYPE_MISSING
                        if entry.document_type is None
                        else None,
                        (listing, self.page),
                        entry,
                    )
                # Entries that repeat a filename are added from the header below.
        self._add_unmatched_header_entries(entries_by_name, listed_names, roles)
        self._report_filing_warnings(roles, unlisted_in_header)

    def _add_unmatched_header_entries(
        self,
        entries_by_name: dict[str, list[HeaderDocument]],
        listed_names: set[str],
        roles: dict[int, DocumentRole],
    ) -> None:
        if self.page is None:
            # Pages that disagree classify nothing, but files only they name are kept.
            for page in self.headers:
                for entry in page.header.documents:
                    if entry.filename in listed_names:
                        continue
                    self._add(
                        _header_occurrence(page, entry), DocumentRole.UNCLASSIFIED,
                        DocumentReason.HEADER_PAGES_DISAGREE, (page,), entry,
                    )
            return
        for name, entries in entries_by_name.items():
            if len(entries) > 1:
                self._report(
                    self.errors, "DUPLICATE_HEADER_FILENAME",
                    f"filename {name!r} is used by {len(entries)} header entries.",
                    self.page,
                )
        for entry in self.page.header.documents:
            if entry.filename is None:
                reason = DocumentReason.INVALID_HEADER_ENTRY
            elif len(entries_by_name[entry.filename]) > 1:
                reason = DocumentReason.DUPLICATE_HEADER_FILENAME
            elif entry.filename in listed_names:
                continue
            elif self.listings:
                reason = DocumentReason.FILE_NOT_LISTED
                self._report(
                    self.errors, "FILE_NOT_LISTED",
                    f"header file {entry.filename!r} is not in the listing.",
                    self.page, entry.record_location,
                )
            elif entry.document_type is None:
                reason = DocumentReason.HEADER_TYPE_MISSING
            else:
                reason = None
            self._add(
                _header_occurrence(self.page, entry),
                roles[entry.document_order], reason, (self.page,), entry,
            )

    def _report_filing_warnings(
        self, roles: dict[int, DocumentRole], unlisted_in_header: int
    ) -> None:
        if unlisted_in_header:
            self._report(
                self.warnings, "FILES_NOT_IN_HEADER",
                f"{unlisted_in_header} listed files are not in the header page and stay "
                "unclassified.",
                self.listings[0],
            )
        if self.filing_reason is not None:
            return
        if self.page is None:
            self._report(
                self.warnings, "MISSING_HEADER_PAGE",
                "no usable header page; the filing's documents stay unclassified.",
                self.listings[0],
            )
            return
        if not self.listings:
            self._report(
                self.warnings, "MISSING_ACCESSION_INDEX",
                "no usable listing; the header page's documents are used unchecked.",
                self.page,
            )
        if DocumentRole.PRIMARY not in roles.values():
            self._report(
                self.warnings, "MISSING_PRIMARY_DOCUMENT",
                "no single document has sequence 1 and the filing's form type.", self.page,
            )
        if DocumentRole.EXHIBIT_CANDIDATE not in roles.values():
            self._report(
                self.warnings, "MISSING_EXHIBITS",
                "the header page lists no exhibit candidates.", self.page,
            )


def _with_documents(result: DiscoveryResult) -> DiscoveryResult:
    """Rebuild documents and their issues from the stored listings and headers.

    Every lookup is by accession, so the work grows with the size of the input and
    not with filings times documents. Rebuilding also makes the result independent
    of the order in which rows, listings, and headers arrived.
    """
    rows: dict[str, list[DiscoveredFiling]] = {}
    for filing in result.filings:
        rows.setdefault(filing.candidate.filing.accession_number, []).append(filing)
    listings: dict[str, list[DiscoveredListing]] = {}
    headers: dict[str, list[DiscoveredHeader]] = {}
    accession_by_request: dict[str, str] = {}
    for listing in result.listings:
        listings.setdefault(listing.accession_number, []).append(listing)
        accession_by_request[listing.request_observation_id] = listing.accession_number
    for page in result.headers:
        accession = page.header.accession_number
        headers.setdefault(accession, []).append(page)
        accession_by_request[page.request_observation_id] = accession

    metadata = {item.observation_id: item for item in result.completed_request_metadata}
    requests_by_accession: dict[str, list[RequestObservation]] = {}
    header_requested: set[str] = set()
    for request in result.requests:
        item = metadata[request.observation_id]
        if item.kind == DiscoveryInputKind.MASTER_INDEX:
            continue
        accession = (
            _canonical_accession(item.accession_number)
            if item.accession_number is not None
            else accession_by_request.get(request.observation_id)
        )
        if accession is None:
            continue
        requests_by_accession.setdefault(accession, []).append(request)
        if item.kind == DiscoveryInputKind.HEADER_PAGE:
            header_requested.add(accession)

    filings: list[DiscoveredFiling] = []
    for accession, filing_rows in rows.items():
        requests = sorted(
            requests_by_accession.get(accession, ()),
            key=lambda request: (
                metadata[request.observation_id].kind,
                request.requested_url,
                request.attempt_number,
                request.observation_id,
            ),
        )
        request_ids = tuple(request.observation_id for request in requests)
        for row in filing_rows:
            # The first ID is always the master-index request that produced the row.
            combined = (row.request_observation_ids[0], *request_ids)
            filings.append(replace(
                row,
                candidate=replace(
                    row.candidate,
                    filing=replace(row.candidate.filing, provenance_ids=combined),
                ),
                request_observation_ids=combined,
            ))

    held = {item.accession_number for item in result.held_filings}
    errors = [item for item in result.errors if item.code not in _COMBINATION_ISSUE_CODES]
    warnings = [
        item for item in result.warnings if item.code not in _COMBINATION_ISSUE_CODES
    ]
    documents: list[DiscoveredDocument] = []
    for accession in sorted(listings.keys() | headers.keys()):
        combiner = _FilingCombiner(
            accession,
            rows.get(accession, []),
            listings.get(accession, []),
            headers.get(accession, []),
            filing_held=accession in held,
            header_requested=accession in header_requested,
            discovered_at=result.discovery_timestamp,
        )
        combiner.combine()
        documents.extend(combiner.documents)
        errors.extend(combiner.errors)
        warnings.extend(combiner.warnings)
    return replace(
        result,
        filings=tuple(filings),
        documents=tuple(documents),
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


def _request_series_issues(
    requests: tuple[RequestObservation, ...],
) -> tuple[DiscoveryIssue, ...]:
    issues: list[DiscoveryIssue] = []
    grouped: dict[str, list[RequestObservation]] = {}
    for request in requests:
        grouped.setdefault(request.request_series_id, []).append(request)
    for attempts in grouped.values():
        reference = attempts[0]
        if any(
            item.requested_url != reference.requested_url
            or item.configuration_id != reference.configuration_id
            for item in attempts
        ):
            issues.append(_issue(
                "INVALID_REQUEST_SERIES",
                "request series must retain one URL and configuration.",
                "$",
                request_observation_id=reference.observation_id,
            ))
        attempt_numbers = [item.attempt_number for item in attempts]
        if len(attempt_numbers) != len(set(attempt_numbers)):
            issues.append(_issue(
                "INVALID_REQUEST_SERIES",
                "request series has duplicate attempt numbers.",
                "$",
                request_observation_id=reference.observation_id,
            ))
        if sorted(attempt_numbers) != list(
            range(1, max(attempt_numbers, default=0) + 1)
        ):
            issues.append(_issue(
                "INVALID_REQUEST_SERIES",
                "request series attempt numbers must be contiguous from 1.",
                "$",
                request_observation_id=reference.observation_id,
            ))
        ordered = sorted(attempts, key=lambda item: item.attempt_number)
        parsed_times = [
            parse_utc_timestamp(item.retrieved_at)
            for item in ordered
        ]
        if any(value is None for value in parsed_times):
            continue
        if any(
            parsed_times[index] > parsed_times[index + 1]
            for index in range(len(parsed_times) - 1)
        ):
            issues.append(_issue(
                "INVALID_REQUEST_SERIES",
                "request series timestamps must not move backward by attempt.",
                "$",
                request_observation_id=reference.observation_id,
            ))
    return tuple(issues)


@dataclass(frozen=True)
class _SourceIdentity:
    sha256: str | None
    source_id: str
    source_path: str | None
    accession_number: str | None


def _sources_by_request(result: DiscoveryResult) -> dict[str, set[_SourceIdentity]]:
    """Index the source identity of stored records by the request that gave them."""
    sources: dict[str, set[_SourceIdentity]] = {}
    for filing in result.filings:
        provenance = filing.candidate.provenance
        for request_id in filing.request_observation_ids[:1]:
            sources.setdefault(request_id, set()).add(_SourceIdentity(
                provenance.source_artifact_sha256,
                provenance.source_id,
                provenance.source_path,
                None,
            ))
    for listing in result.listings:
        sources.setdefault(listing.request_observation_id, set()).add(_SourceIdentity(
            listing.source_artifact_sha256,
            listing.source_id,
            listing.source_path,
            listing.accession_number,
        ))
    for page in result.headers:
        provenance = page.header.provenance
        sources.setdefault(page.request_observation_id, set()).add(_SourceIdentity(
            provenance.source_artifact_sha256,
            provenance.source_id,
            provenance.source_path,
            page.header.accession_number,
        ))
    return sources


def _checkpoint_integrity_issues(
    previous: DiscoveryResult,
    config: DiscoveryConfig,
    *,
    validate_observation_config: bool,
) -> tuple[DiscoveryIssue, ...]:
    issues: list[DiscoveryIssue] = []
    collection_specs = (
        ("requests", previous.requests, RequestObservation),
        ("filings", previous.filings, DiscoveredFiling),
        ("documents", previous.documents, DiscoveredDocument),
        ("completed_request_ids", previous.completed_request_ids, str),
        (
            "completed_request_metadata",
            previous.completed_request_metadata,
            CompletedRequestMetadata,
        ),
        ("warnings", previous.warnings, DiscoveryIssue),
        ("errors", previous.errors, DiscoveryIssue),
        ("out_of_scope_rows", previous.out_of_scope_rows, OutOfScopeRow),
        ("listings", previous.listings, DiscoveredListing),
        ("headers", previous.headers, DiscoveredHeader),
    )
    for collection_name, collection, expected_type in collection_specs:
        if not isinstance(collection, tuple):
            issues.append(_issue(
                "INVALID_CHECKPOINT_COLLECTION",
                f"checkpoint {collection_name} must be a tuple.",
                "$",
            ))
            continue
        for item in collection:
            if not isinstance(item, expected_type) or (
                collection_name == "completed_request_ids"
                and not _valid_checkpoint_id(item)
            ):
                issues.append(_issue(
                    "INVALID_CHECKPOINT_MEMBER",
                    f"checkpoint {collection_name} contains an invalid member.",
                    "$",
                ))
    if any(
        issue.code in {
            "INVALID_CHECKPOINT_COLLECTION",
            "INVALID_CHECKPOINT_MEMBER",
        }
        for issue in issues
    ):
        return tuple(issues)

    if (
        not isinstance(previous.configuration_id, str)
        or not previous.configuration_id.strip()
    ):
        issues.append(_issue(
            "INVALID_CHECKPOINT_STATE",
            "checkpoint configuration_id is malformed.",
            "$",
        ))
    if (
        not isinstance(previous.configuration_fingerprint, str)
        or re.fullmatch(r"[0-9a-f]{64}", previous.configuration_fingerprint)
        is None
    ):
        issues.append(_issue(
            "INVALID_CHECKPOINT_STATE",
            "checkpoint configuration_fingerprint is malformed.",
            "$",
        ))
    if parse_utc_timestamp(previous.discovery_timestamp) is None:
        issues.append(_issue(
            "INVALID_CHECKPOINT_STATE",
            "checkpoint discovery_timestamp is malformed.",
            "$",
        ))

    observation_ids: set[str] = set()
    for observation in previous.requests:
        observation_id = observation.observation_id
        valid_observation_id = _valid_checkpoint_id(observation_id)
        validation_errors = validate_request_observation(observation)
        if validation_errors:
            issues.append(_issue(
                "INVALID_CHECKPOINT_OBSERVATION",
                "; ".join(validation_errors),
                "$",
                request_observation_id=(
                    observation_id if valid_observation_id else None
                ),
            ))
        elif not valid_observation_id:
            issues.append(_issue(
                "INVALID_CHECKPOINT_OBSERVATION",
                "request observation_id must be a non-empty hashable string.",
                "$",
            ))
        if (
            validate_observation_config
            and observation.configuration_id != config.configuration_id
        ):
            issues.append(_issue(
                "INVALID_CHECKPOINT_OBSERVATION",
                "request configuration_id conflicts with the active configuration.",
                "$",
                request_observation_id=(
                    observation_id if valid_observation_id else None
                ),
            ))
        if (
            validate_observation_config
            and observation.schema_version != config.schema_version
        ):
            issues.append(_issue(
                "INVALID_CHECKPOINT_OBSERVATION",
                "request schema_version conflicts with the active configuration.",
                "$",
                request_observation_id=(
                    observation_id if valid_observation_id else None
                ),
            ))
        if (
            validate_observation_config
            and observation.parser_version != DISCOVERY_PARSER_VERSION
        ):
            issues.append(_issue(
                "INVALID_CHECKPOINT_OBSERVATION",
                "request parser_version conflicts with this discovery parser.",
                "$",
                request_observation_id=(
                    observation_id if valid_observation_id else None
                ),
            ))
        if not valid_observation_id:
            continue
        if observation_id in observation_ids:
            issues.append(_issue(
                "DUPLICATE_OBSERVATION_ID",
                "checkpoint contains duplicate request observation IDs.",
                "$",
                request_observation_id=observation_id,
            ))
        observation_ids.add(observation_id)

    completed_ids = set(previous.completed_request_ids)
    if len(previous.completed_request_ids) != len(completed_ids):
        issues.append(_issue(
            "DUPLICATE_COMPLETED_REQUEST_ID",
            "checkpoint contains duplicate completed request IDs.",
            "$",
        ))

    metadata_ids: set[str] = set()
    metadata_by_id: dict[str, CompletedRequestMetadata] = {}
    for metadata in previous.completed_request_metadata:
        metadata_id = metadata.observation_id
        if not _valid_checkpoint_id(metadata_id):
            issues.append(_issue(
                "INVALID_COMPLETED_METADATA",
                "completed metadata has an invalid observation_id.",
                "$",
            ))
            continue
        if metadata_id in metadata_ids:
            issues.append(_issue(
                "DUPLICATE_COMPLETED_METADATA",
                "checkpoint contains duplicate completed metadata identities.",
                "$",
                request_observation_id=metadata_id,
            ))
        metadata_ids.add(metadata_id)
        metadata_by_id[metadata_id] = metadata

    missing_ids = completed_ids - metadata_ids
    orphan_ids = metadata_ids - completed_ids
    if missing_ids:
        issues.append(_issue(
            "MISSING_COMPLETED_METADATA",
            "completed request IDs are missing source metadata.",
            "$",
        ))
    if orphan_ids:
        issues.append(_issue(
            "ORPHAN_COMPLETED_METADATA",
            "completed source metadata has no completed request ID.",
            "$",
        ))

    request_by_id = {
        observation.observation_id: observation
        for observation in previous.requests
        if _valid_checkpoint_id(observation.observation_id)
    }
    metadata_request_ids = set(metadata_by_id)
    if metadata_request_ids - observation_ids:
        issues.append(_issue(
            "ORPHAN_COMPLETED_METADATA",
            "completed metadata has no request observation.",
            "$",
        ))
    sources_by_request = _sources_by_request(previous)
    for observation_id in completed_ids:
        observation = request_by_id.get(observation_id)
        metadata = metadata_by_id.get(observation_id)
        if observation is None:
            issues.append(_issue(
                "MISSING_COMPLETED_OBSERVATION",
                "completed request ID has no request observation.",
                "$",
                request_observation_id=observation_id,
            ))
        if metadata is None:
            continue
        if observation is not None:
            if not isinstance(metadata.kind, DiscoveryInputKind):
                issues.append(_issue(
                    "INVALID_COMPLETED_METADATA",
                    "completed metadata has an invalid request kind.",
                    "$",
                    request_observation_id=observation_id,
                ))
            if (
                metadata.kind == DiscoveryInputKind.MASTER_INDEX
                and metadata.accession_number is not None
            ) or (
                metadata.kind != DiscoveryInputKind.MASTER_INDEX
                and metadata.accession_number is None
            ):
                issues.append(_issue(
                    "INVALID_COMPLETED_METADATA",
                    "completed metadata has inconsistent request kind and accession.",
                    "$",
                    request_observation_id=observation_id,
                ))
            if metadata.source_artifact_sha256 is not None and (
                not isinstance(metadata.source_artifact_sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", metadata.source_artifact_sha256)
                is None
            ):
                issues.append(_issue(
                    "INVALID_COMPLETED_METADATA",
                    "completed metadata has an invalid source hash.",
                    "$",
                    request_observation_id=observation_id,
                ))
            if metadata.source_artifact_sha256 is None and (
                observation.outcome == RequestOutcome.SUCCEEDED
            ):
                issues.append(_issue(
                    "MISSING_SOURCE_HASH",
                    "successful completed requests require source metadata.",
                    "$",
                    request_observation_id=observation_id,
                ))
            if (
                metadata.source_id is not None
                and not isinstance(metadata.source_id, str)
            ) or (
                metadata.source_path is not None
                and not isinstance(metadata.source_path, str)
            ) or (
                metadata.accession_number is not None
                and not isinstance(metadata.accession_number, str)
            ):
                issues.append(_issue(
                    "INVALID_COMPLETED_METADATA",
                    "completed metadata has invalid identity fields.",
                    "$",
                    request_observation_id=observation_id,
                ))
            sources = sources_by_request.get(observation_id, ())
            source_hashes = {item.sha256 for item in sources if item.sha256 is not None}
            source_ids = {item.source_id for item in sources if item.source_id}
            source_paths = {item.source_path for item in sources if item.source_path}
            accession_numbers = {
                item.accession_number for item in sources if item.accession_number
            }
            if (
                metadata.source_artifact_sha256 is not None
                and source_hashes
                and metadata.source_artifact_sha256 not in source_hashes
            ):
                issues.append(_issue(
                    "INCONSISTENT_COMPLETED_METADATA",
                    "completed metadata source hash conflicts with request identity.",
                    "$",
                    request_observation_id=observation_id,
                ))
            if (
                metadata.source_id is not None
                and source_ids
                and metadata.source_id not in source_ids
            ) or (
                metadata.source_path is not None
                and source_paths
                and metadata.source_path not in source_paths
            ) or (
                metadata.kind != DiscoveryInputKind.MASTER_INDEX
                and metadata.accession_number is not None
                and accession_numbers
                and _canonical_accession(metadata.accession_number)
                not in accession_numbers
            ):
                issues.append(_issue(
                    "INCONSISTENT_COMPLETED_METADATA",
                    "completed metadata identity conflicts with request provenance.",
                    "$",
                    request_observation_id=observation_id,
                ))

    for observation_id in observation_ids - completed_ids:
        issues.append(_issue(
            "ORPHAN_REQUEST_OBSERVATION",
            "request observation has no completed request ID.",
            "$",
            request_observation_id=observation_id,
        ))
    return tuple(issues)


def discover_from_inputs(
    inputs: tuple[DiscoveryInput, ...] | list[DiscoveryInput],
    config: DiscoveryConfig,
    *,
    completed_request_ids: tuple[str, ...] = (),
    completed_request_metadata: tuple[CompletedRequestMetadata, ...] = (),
    validate_request_series: bool = True,
) -> DiscoveryResult:
    """Process explicit request outcomes without network access."""
    errors = list(_config_issues(config))
    warnings: list[DiscoveryIssue] = []
    requests: list[RequestObservation] = []
    request_by_input: dict[int, RequestObservation] = {}
    completed = set(completed_request_ids)
    completed_metadata = {
        metadata.observation_id: metadata
        for metadata in completed_request_metadata
    }

    if errors:
        return DiscoveryResult(
            (), (), (), tuple(errors), (), tuple(sorted(completed)),
            config.discovery_timestamp,
            config.configuration_id
            if isinstance(config.configuration_id, str)
            else "",
            "",
            (),
        )

    seen_request_ids: dict[str, DiscoveryInput] = {}
    for input_index, item in enumerate(inputs):
        observation, issue = _request_observation(item, config)
        if issue is not None:
            errors.append(issue)
            continue
        assert observation is not None
        previous = seen_request_ids.get(observation.observation_id)
        if previous is not None:
            errors.append(_issue(
                "DUPLICATE_REQUEST_ATTEMPT",
                "the same request attempt was supplied more than once.",
                "$",
                requested_url=item.requested_url,
                request_observation_id=observation.observation_id,
            ))
            continue
        seen_request_ids[observation.observation_id] = item
        if observation.observation_id in completed:
            continue
        requests.append(observation)
        completed_metadata[observation.observation_id] = (
            _completed_request_metadata(item, observation)
        )
        request_by_input[input_index] = observation
        completed.add(observation.observation_id)

    filings: list[DiscoveredFiling] = []
    out_of_scope_rows: list[OutOfScopeRow] = []
    issuer_ciks = _issuer_ciks(config)
    filing_forms = set(_canonical_filing_forms(config))
    master_inputs = [
        (index, item)
        for index, item in enumerate(inputs)
        if item.kind == DiscoveryInputKind.MASTER_INDEX
        and index in request_by_input
    ]
    for input_index, item in master_inputs:
        observation = request_by_input[input_index]
        source_id = item.source_id or f"sec-discovery:master:{item.requested_url}"
        if observation.outcome == RequestOutcome.FAILED:
            errors.append(_issue(
                "REQUEST_FAILED",
                "master-index request failed.",
                "$",
                requested_url=item.requested_url,
                request_observation_id=observation.observation_id,
                raw_record=item.diagnostic,
            ))
            continue
        assert item.text is not None
        parsed = parse_global_master_index(
            item.text,
            source_id=source_id,
            source_path=item.source_path,
        )
        for parse_error in parsed.errors:
            errors.append(_parser_issue(
                parse_error,
                requested_url=item.requested_url,
                observation_id=observation.observation_id,
            ))
        for parse_warning in parsed.warnings:
            warnings.append(_parser_issue(
                parse_warning,
                requested_url=item.requested_url,
                observation_id=observation.observation_id,
            ))
        for candidate in parsed.records:
            filing_date = date.fromisoformat(candidate.filing.filing_date)
            form = candidate.filing.form_type.casefold()
            scope_row = OutOfScopeRow(
                accession_number=candidate.filing.accession_number,
                cik=candidate.registrant.cik or "",
                company_name=candidate.registrant.name or "",
                form_type=candidate.filing.form_type,
                filing_date=candidate.filing.filing_date,
                path_cik=candidate.path_cik,
                reason=FilingReason.OUT_OF_SCOPE_DATE,
                record_location=candidate.provenance.record_location,
                request_observation_id=observation.observation_id,
            )
            if not config.start_date <= filing_date <= config.end_date:
                out_of_scope_rows.append(scope_row)
                warnings.append(_issue(
                    "OUT_OF_SCOPE_DATE",
                    "filing date is outside the configured discovery range.",
                    candidate.provenance.record_location,
                    requested_url=item.requested_url,
                    request_observation_id=observation.observation_id,
                    raw_record=candidate.raw_row,
                ))
                continue
            if form not in filing_forms:
                out_of_scope_rows.append(
                    replace(scope_row, reason=FilingReason.OUT_OF_SCOPE_FORM)
                )
                warnings.append(_issue(
                    "OUT_OF_SCOPE_FORM",
                    "filing form is outside the configured candidate forms.",
                    candidate.provenance.record_location,
                    requested_url=item.requested_url,
                    request_observation_id=observation.observation_id,
                    raw_record=candidate.raw_row,
                ))
                continue
            accession = candidate.filing.accession_number
            issuer_cik = issuer_ciks.get(accession)
            filing = replace(
                candidate.filing,
                provenance_ids=(observation.observation_id,),
            )
            discovered = DiscoveredFiling(
                candidate=replace(candidate, filing=filing),
                issuer_cik=issuer_cik,
                request_observation_ids=(observation.observation_id,),
                discovered_at=config.discovery_timestamp,
            )
            filings.append(discovered)

    listings: list[DiscoveredListing] = []
    headers: list[DiscoveredHeader] = []
    for input_index, item in enumerate(inputs):
        if input_index not in request_by_input or item.kind not in {
            DiscoveryInputKind.ACCESSION_INDEX,
            DiscoveryInputKind.HEADER_PAGE,
        }:
            continue
        observation = request_by_input[input_index]
        is_listing = item.kind == DiscoveryInputKind.ACCESSION_INDEX
        if observation.outcome == RequestOutcome.FAILED:
            errors.append(_issue(
                "REQUEST_FAILED",
                "accession-index request failed."
                if is_listing
                else "header-page request failed.",
                "$",
                requested_url=item.requested_url,
                request_observation_id=observation.observation_id,
                raw_record=item.diagnostic,
            ))
            continue
        assert item.text is not None
        if is_listing:
            parsed = parse_accession_index_json(
                item.text,
                source_id=item.source_id or f"sec-discovery:accession:{item.requested_url}",
                accession_number=item.accession_number,
                source_path=item.source_path,
                source_index_url=item.requested_url,
            )
            if parsed.accession_number is not None:
                metadata = completed_metadata[observation.observation_id]
                listings.append(DiscoveredListing(
                    accession_number=parsed.accession_number,
                    cik=parsed.directory.cik if parsed.directory is not None else None,
                    requested_url=item.requested_url,
                    request_observation_id=observation.observation_id,
                    source_id=item.source_id
                    or f"sec-discovery:accession:{item.requested_url}",
                    source_path=item.source_path,
                    source_artifact_sha256=metadata.source_artifact_sha256,
                    occurrences=parsed.records,
                ))
        else:
            parsed = parse_filing_header_page(
                item.text,
                source_id=item.source_id or f"sec-discovery:header:{item.requested_url}",
                accession_number=item.accession_number,
                source_path=item.source_path,
            )
            if parsed.header is not None:
                headers.append(DiscoveredHeader(
                    requested_url=item.requested_url,
                    request_observation_id=observation.observation_id,
                    header=parsed.header,
                ))
        for target, parse_issues in ((errors, parsed.errors), (warnings, parsed.warnings)):
            target.extend(
                _parser_issue(
                    parse_issue,
                    requested_url=item.requested_url,
                    observation_id=observation.observation_id,
                )
                for parse_issue in parse_issues
            )

    if validate_request_series:
        errors.extend(_request_series_issues(tuple(requests)))

    result = DiscoveryResult(
        filings=tuple(filings),
        documents=(),
        requests=tuple(requests),
        errors=tuple(errors),
        warnings=tuple(warnings),
        completed_request_ids=tuple(sorted(completed)),
        discovery_timestamp=config.discovery_timestamp,
        configuration_id=config.configuration_id,
        configuration_fingerprint=_config_fingerprint(config),
        completed_request_metadata=tuple(
            completed_metadata[observation_id]
            for observation_id in sorted(completed_metadata)
        ),
        out_of_scope_rows=tuple(out_of_scope_rows),
        listings=tuple(listings),
        headers=tuple(headers),
    )
    return _sort_result(_with_documents(_with_identity_issues(result)))


def resume_discovery(
    previous: DiscoveryResult,
    pending_inputs: tuple[DiscoveryInput, ...] | list[DiscoveryInput],
    config: DiscoveryConfig,
) -> DiscoveryResult:
    """Resume from a prior checkpoint, skipping already completed attempts."""
    config_errors = _config_issues(config)
    if config_errors:
        return replace(
            previous,
            errors=(
                *_preserved_checkpoint_errors(previous),
                *config_errors,
            ),
        )
    checkpoint_errors = _checkpoint_integrity_issues(
        previous,
        config,
        validate_observation_config=False,
    )
    if checkpoint_errors:
        return replace(
            previous,
            errors=(
                *_preserved_checkpoint_errors(previous),
                *checkpoint_errors,
            ),
        )
    configuration_fingerprint = _config_fingerprint(config)
    if previous.configuration_fingerprint != configuration_fingerprint:
        return replace(
            previous,
            errors=(
                *previous.errors,
                _issue(
                    "CONFIGURATION_CHANGED",
                    "resume configuration_id differs from the checkpoint.",
                    "$",
                ),
            ),
        )

    checkpoint_errors = _checkpoint_integrity_issues(
        previous,
        config,
        validate_observation_config=True,
    )
    if checkpoint_errors:
        return replace(
            previous,
            errors=(
                *_preserved_checkpoint_errors(previous),
                *checkpoint_errors,
            ),
        )

    errors: list[DiscoveryIssue] = list(previous.errors)
    previous_requests = {
        request.observation_id: request for request in previous.requests
    }
    previous_completed = set(previous.completed_request_ids)
    previous_metadata = {
        metadata.observation_id: metadata
        for metadata in previous.completed_request_metadata
    }
    for item in pending_inputs:
        observation, issue = _request_observation(item, config)
        if issue is not None:
            errors.append(issue)
            continue
        assert observation is not None
        if observation.observation_id not in previous_completed:
            continue
        prior = previous_requests.get(observation.observation_id)
        if prior is not None and prior != observation:
            errors.append(_issue(
                "CONFLICTING_REQUEST_ATTEMPT",
                "a completed request attempt has conflicting metadata.",
                "$",
                requested_url=item.requested_url,
                request_observation_id=observation.observation_id,
            ))
        prior_metadata = previous_metadata.get(observation.observation_id)
        if (
            prior_metadata is not None
            and not _completed_request_metadata_matches(
                prior_metadata,
                item,
                observation,
            )
        ):
            errors.append(_issue(
                "CONFLICTING_COMPLETED_REQUEST",
                "a completed request attempt has changed source content or metadata.",
                "$",
                requested_url=item.requested_url,
                request_observation_id=observation.observation_id,
            ))

    new_result = discover_from_inputs(
        pending_inputs,
        config,
        completed_request_ids=previous.completed_request_ids,
        completed_request_metadata=previous.completed_request_metadata,
        validate_request_series=False,
    )
    requests_by_id = {
        request.observation_id: request for request in previous.requests
    }
    for request in new_result.requests:
        prior = requests_by_id.get(request.observation_id)
        if prior is not None and prior != request:
            errors.append(_issue(
                "CONFLICTING_REQUEST_ATTEMPT",
                "a resumed request attempt has conflicting metadata.",
                "$",
                requested_url=request.requested_url,
                request_observation_id=request.observation_id,
            ))
        else:
            requests_by_id[request.observation_id] = request
    warnings = [*previous.warnings, *new_result.warnings]
    errors.extend(_request_series_issues(tuple(requests_by_id.values())))
    return _sort_result(_with_documents(_with_identity_issues(DiscoveryResult(
        filings=(*previous.filings, *new_result.filings),
        documents=(),
        requests=tuple(requests_by_id.values()),
        errors=tuple(errors + list(new_result.errors)),
        warnings=tuple(warnings),
        completed_request_ids=tuple(sorted(
            set(previous.completed_request_ids)
            | set(new_result.completed_request_ids)
        )),
        discovery_timestamp=config.discovery_timestamp,
        configuration_id=config.configuration_id,
        configuration_fingerprint=configuration_fingerprint,
        completed_request_metadata=tuple(
            sorted(
                {
                    metadata.observation_id: metadata
                    for metadata in (
                        *previous.completed_request_metadata,
                        *new_result.completed_request_metadata,
                    )
                }.values(),
                key=lambda metadata: metadata.observation_id,
            )
        ),
        out_of_scope_rows=(
            *previous.out_of_scope_rows,
            *new_result.out_of_scope_rows,
        ),
        listings=(*previous.listings, *new_result.listings),
        headers=(*previous.headers, *new_result.headers),
    ))))


def discovery_to_manifest(
    result: DiscoveryResult,
) -> tuple[SecManifest, tuple[DiscoveryIssue, ...]]:
    """Convert valid discovery records to a manifest-compatible subset."""
    issues: list[DiscoveryIssue] = []
    held = {item.accession_number: item.reasons for item in result.held_filings}
    rows_by_accession: dict[str, list[DiscoveredFiling]] = {}
    for row in result.filings:
        accession = row.candidate.filing.accession_number
        if accession not in held:
            rows_by_accession.setdefault(accession, []).append(row)
    for accession, reasons in held.items():
        issues.append(_issue(
            "MANIFEST_CONFLICTING_FILING",
            f"held-back filing is not converted: {', '.join(reasons)}.",
            accession,
        ))

    filings_by_accession: dict[str, Filing] = {}
    registrants: dict[str, FilingRegistrant] = {}
    retrieved_at = _retrieval_times(result.requests)
    for accession, rows in sorted(
        rows_by_accession.items(),
        key=lambda entry: (entry[1][0].candidate.filing.filing_date, entry[0]),
    ):
        rows.sort(key=lambda item: (
            _filing_row_identity(item).cik,
            item.request_observation_ids,
            item.candidate.candidate_id,
        ))
        # Filings are visited oldest first, so the latest filing's name is kept.
        for row in _latest_rows_by_cik(rows, retrieved_at).values():
            registrants[row.candidate.registrant.registrant_id] = row.candidate.registrant
        filings_by_accession[accession] = replace(
            rows[0].candidate.filing,
            registrant_ids=tuple(dict.fromkeys(
                row.candidate.registrant.registrant_id for row in rows
            )),
            provenance_ids=tuple(dict.fromkeys(
                request_id for row in rows for request_id in row.request_observation_ids
            )),
        )

    exhibits: list[ExhibitOccurrence] = []
    for document in result.documents:
        if document.role != DocumentRole.EXHIBIT_CANDIDATE:
            continue
        accession = document.occurrence.accession_number
        if accession in held:
            issues.append(_issue(
                "MANIFEST_EXHIBIT_FILING_HELD",
                "exhibit belongs to a held-back filing.",
                document.occurrence.provenance.record_location,
            ))
            continue
        if accession not in filings_by_accession:
            issues.append(_issue(
                "MANIFEST_ORPHAN_EXHIBIT",
                "exhibit has no matching discovered filing.",
                document.occurrence.provenance.record_location,
            ))
            continue
        if document.reason is not None:
            issues.append(_issue(
                "MANIFEST_DOCUMENT_HELD",
                f"held-back exhibit is not converted: {document.reason}.",
                document.occurrence.provenance.record_location,
            ))
            continue
        sequence = document.occurrence.index_row_sequence
        if sequence is None:
            issues.append(_issue(
                "MANIFEST_MISSING_SEQUENCE",
                "schema exhibit conversion requires a sequence.",
                document.occurrence.provenance.record_location,
            ))
            continue
        if document.source_url is None:
            issues.append(_issue(
                "MANIFEST_INVALID_SOURCE_URL",
                "schema exhibit conversion requires a valid source URL.",
                document.occurrence.provenance.record_location,
            ))
            continue
        exhibits.append(ExhibitOccurrence(
            occurrence_id=document.occurrence.document_occurrence_id,
            accession_number=accession,
            index_row_sequence=sequence,
            filename=document.occurrence.filename,
            description=document.occurrence.description,
            source_url=document.source_url,
            source_index_url=document.occurrence.source_index_url,
            document_type=document.occurrence.document_type,
            retrieval_state=RetrievalState.NOT_REQUESTED,
            provenance_ids=document.request_observation_ids,
        ))

    manifest = SecManifest(
        schema_version=DISCOVERY_SCHEMA_VERSION,
        registrants=tuple(registrants.values()),
        filings=tuple(filings_by_accession.values()),
        exhibits=tuple(exhibits),
        request_observations=result.requests,
    )
    validation_errors = validate_sec_manifest(manifest)
    for message in validation_errors:
        issues.append(_issue(
            "MANIFEST_VALIDATION_FAILED",
            message,
            "$",
        ))
    return manifest, tuple(issues)
