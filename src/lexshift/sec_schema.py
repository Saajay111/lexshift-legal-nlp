"""Typed metadata records and validation for the SEC dataset pipeline."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

# Explicit because Python's own JSON recursion limit differs between versions.
MAX_JSON_NESTING = 64
# A whole string literal (closed or not), or one structural bracket.
_JSON_NESTING_TOKEN = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"?|[\[\]{}]', re.DOTALL)


def json_nesting_exceeds_limit(text: str) -> bool:
    """Check array and object depth without parsing, ignoring brackets in strings."""
    depth = 0
    for match in _JSON_NESTING_TOKEN.finditer(text):
        token = match.group()
        if token in ("[", "{"):
            depth += 1
            if depth > MAX_JSON_NESTING:
                return True
        elif token in ("]", "}"):
            depth -= 1
    return False


class RetrievalState(StrEnum):
    NOT_REQUESTED = "not_requested"
    UNRESOLVED = "unresolved"
    SOURCE_UNAVAILABLE = "source_unavailable"
    RETRIEVAL_FAILED = "retrieval_failed"
    RESPONSE_RECEIVED = "response_received"
    CONTENT_RETRIEVED = "content_retrieved"


class RequestOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class FailureCategory(StrEnum):
    SOURCE_ACCESS_FAILURE = "source_access_failure"
    FILING_METADATA_MISSING = "filing_metadata_missing"
    FILING_INDEX_UNAVAILABLE = "filing_index_unavailable"
    MALFORMED_FILING_INDEX = "malformed_filing_index"
    UNRESOLVED_EXHIBIT_REFERENCE = "unresolved_exhibit_reference"
    EXHIBIT_CONTENT_UNAVAILABLE = "exhibit_content_unavailable"
    EXTRACTION_FAILURE = "extraction_failure"


class StageStatus(StrEnum):
    SOURCE_ACCESS_FAILURE = "source_access_failure"
    SOURCE_UNAVAILABLE = "source_unavailable"
    FILING_METADATA_MISSING = "filing_metadata_missing"
    FILING_INDEX_UNAVAILABLE = "filing_index_unavailable"
    MALFORMED_FILING_INDEX = "malformed_filing_index"
    UNRESOLVED_EXHIBIT_REFERENCE = "unresolved_exhibit_reference"
    EXHIBIT_CONTENT_UNAVAILABLE = "exhibit_content_unavailable"
    EXTRACTION_FAILURE = "extraction_failure"
    HUMAN_SCREENING_UNRESOLVED = "human_screening_unresolved"
    HUMAN_CONFIRMED_INCLUSION = "human_confirmed_inclusion"
    HUMAN_CONFIRMED_EXCLUSION = "human_confirmed_exclusion"


class ScreeningDecision(StrEnum):
    UNRESOLVED = "unresolved"
    INCLUDED = "included"
    EXCLUDED = "excluded"


class DecisionBasis(StrEnum):
    ELIGIBILITY_REVIEW = "eligibility_review"
    TECHNICAL_INABILITY_TO_ASSESS = "technical_inability_to_assess"


class RelationshipStatus(StrEnum):
    CANDIDATE = "candidate"
    UNRESOLVED = "unresolved"
    ADJUDICATED = "adjudicated"
    REJECTED = "rejected"


class ContentEquivalenceKind(StrEnum):
    SOURCE_BYTE_EXACT = "source_byte_exact"
    NORMALIZED_TEXT_EXACT = "normalized_text_exact"


RELATIONSHIP_ENDPOINTS: dict[str, frozenset[tuple[str, str]]] = {
    "occurrence_of_version": frozenset({("exhibit_occurrence", "content_version")}),
    "member_of_family": frozenset(
        {
            ("content_version", "agreement_family"),
            ("exhibit_occurrence", "agreement_family"),
        }
    ),
    "same_family_as": frozenset({("content_version", "content_version")}),
    "amends": frozenset({("content_version", "content_version")}),
    "supersedes": frozenset({("content_version", "content_version")}),
    "related_transaction": frozenset(
        {("agreement_family", "agreement_family")}
    ),
}
SYMMETRIC_RELATIONSHIPS = frozenset({"same_family_as", "related_transaction"})
ACYCLIC_RELATIONSHIPS = frozenset({"amends", "supersedes"})


def parse_utc_timestamp(value: object) -> datetime | None:
    """Parse an ISO timestamp with an explicit UTC offset and return UTC."""
    if not isinstance(value, str):
        return None
    fractional_seconds = re.search(
        r"[Tt ]\d{2}:?\d{2}:?\d{2}[.,](\d+)", value
    )
    if fractional_seconds is not None and len(fractional_seconds.group(1)) > 6:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def canonical_utc_timestamp(value: str) -> str:
    """Normalize a valid offset timestamp to fixed-precision UTC notation."""
    parsed = parse_utc_timestamp(value)
    if parsed is None:
        return value
    return parsed.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _normalize_sha256(value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value):
        return value.lower()
    return None


@dataclass(frozen=True)
class ResearchIssuer:
    issuer_id: str
    issuer_cik: str
    name: str | None = None


@dataclass(frozen=True)
class FilingRegistrant:
    registrant_id: str
    cik: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class SubmittingEntity:
    submitting_entity_id: str
    cik: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class Filing:
    accession_number: str
    filing_date: str
    form_type: str
    issuer_ids: tuple[str, ...] = ()
    registrant_ids: tuple[str, ...] = ()
    submitting_entity_id: str | None = None
    accession_prefix_cik: str | None = None
    provenance_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExhibitOccurrence:
    occurrence_id: str
    accession_number: str
    index_row_sequence: str | None
    filename: str | None
    description: str | None
    source_url: str | None
    source_index_url: str | None
    document_type: str | None
    retrieval_state: RetrievalState
    provenance_ids: tuple[str, ...] = ()
    content_version_id: str | None = None


@dataclass(frozen=True)
class AgreementParty:
    party_id: str
    name: str
    issuer_id: str | None = None


@dataclass(frozen=True)
class AgreementFamily:
    family_id: str
    party_ids: tuple[str, ...] = ()
    description: str | None = None


@dataclass(frozen=True)
class AgreementContentVersion:
    content_version_id: str
    source_byte_sha256: str | None = None
    normalized_text_sha256: str | None = None

    def __post_init__(self) -> None:
        for field_name in ("source_byte_sha256", "normalized_text_sha256"):
            normalized = _normalize_sha256(getattr(self, field_name))
            if normalized is not None:
                object.__setattr__(self, field_name, normalized)


@dataclass(frozen=True)
class EntityRelationship:
    relationship_id: str
    source_type: str
    source_id: str
    target_type: str
    target_id: str
    relationship_type: str
    status: RelationshipStatus
    evidence: str | None = None
    adjudicator_id: str | None = None


@dataclass(frozen=True)
class ContentEquivalence:
    equivalence_id: str
    left_content_version_id: str
    right_content_version_id: str
    kind: ContentEquivalenceKind
    evidence: str | None = None


@dataclass(frozen=True)
class RequestObservation:
    """One immutable request attempt belonging to a stable retry series."""

    observation_id: str
    request_series_id: str
    requested_url: str
    retrieved_at: str
    attempt_number: int
    outcome: RequestOutcome
    http_status: int | None
    failure_category: FailureCategory | None
    parser_version: str
    schema_version: str
    configuration_id: str
    diagnostic: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.retrieved_at, str):
            object.__setattr__(
                self, "retrieved_at", canonical_utc_timestamp(self.retrieved_at)
            )


@dataclass(frozen=True)
class StatusObservation:
    observation_id: str
    entity_type: str
    entity_id: str
    status: StageStatus
    observed_at: str
    provenance_id: str | None = None
    screening_record_id: str | None = None
    evidence_references: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if isinstance(self.observed_at, str):
            object.__setattr__(
                self, "observed_at", canonical_utc_timestamp(self.observed_at)
            )


@dataclass(frozen=True)
class ScreeningRecord:
    screening_record_id: str
    entity_type: str
    entity_id: str
    decision: ScreeningDecision
    decision_basis: DecisionBasis
    reviewed_at: str
    reviewer_id: str | None = None
    rationale: str | None = None
    evidence_references: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if isinstance(self.reviewed_at, str):
            object.__setattr__(
                self, "reviewed_at", canonical_utc_timestamp(self.reviewed_at)
            )


def _nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _string_tuple(value: object, field_name: str, *, allow_empty: bool = True) -> list[str]:
    if not isinstance(value, tuple):
        return [f"{field_name} must be a tuple of strings."]
    if not allow_empty and not value:
        return [f"{field_name} must not be empty."]
    if any(not _nonempty(item) for item in value):
        return [f"{field_name} must contain only non-empty strings."]
    return []


def _valid_cik(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"\d+", value))


def is_valid_http_url(value: object) -> bool:
    if not _nonempty(value) or any(
        unicodedata.category(char) == "Cc" for char in value
    ):
        return False
    if any(char.isspace() for char in value):
        return False
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and (parsed.port is None or 1 <= parsed.port <= 65535)
        )
    except ValueError:
        return False


def _valid_sha256(value: object) -> bool:
    return value is None or _normalize_sha256(value) is not None


def _validate_record_type(record: object, expected: type, label: str) -> list[str]:
    return [] if isinstance(record, expected) else [f"{label} must be {expected.__name__}."]


def validate_issuer(issuer: object) -> list[str]:
    errors = _validate_record_type(issuer, ResearchIssuer, "issuer")
    if errors:
        return errors
    assert isinstance(issuer, ResearchIssuer)
    if not _nonempty(issuer.issuer_id):
        errors.append("issuer_id is required.")
    if not _valid_cik(issuer.issuer_cik):
        errors.append("issuer_cik must be a digit string; preserve leading zeros.")
    if issuer.name is not None and not _nonempty(issuer.name):
        errors.append("issuer name must be non-empty when supplied.")
    return errors


def validate_filing_registrant(registrant: object) -> list[str]:
    errors = _validate_record_type(registrant, FilingRegistrant, "filing registrant")
    if errors:
        return errors
    assert isinstance(registrant, FilingRegistrant)
    if not _nonempty(registrant.registrant_id):
        errors.append("registrant_id is required.")
    if registrant.cik is not None and not _valid_cik(registrant.cik):
        errors.append("registrant cik must be a digit string.")
    if registrant.name is not None and not _nonempty(registrant.name):
        errors.append("registrant name must be non-empty when supplied.")
    return errors


def validate_submitting_entity(entity: object) -> list[str]:
    errors = _validate_record_type(entity, SubmittingEntity, "submitting entity")
    if errors:
        return errors
    assert isinstance(entity, SubmittingEntity)
    if not _nonempty(entity.submitting_entity_id):
        errors.append("submitting_entity_id is required.")
    if entity.cik is not None and not _valid_cik(entity.cik):
        errors.append("submitting entity cik must be a digit string.")
    if entity.name is not None and not _nonempty(entity.name):
        errors.append("submitting entity name must be non-empty when supplied.")
    return errors


def validate_filing(filing: object) -> list[str]:
    errors = _validate_record_type(filing, Filing, "filing")
    if errors:
        return errors
    assert isinstance(filing, Filing)
    if not _nonempty(filing.accession_number):
        errors.append("accession_number is required and must remain a string.")
    if not _nonempty(filing.form_type):
        errors.append("form_type is required.")
    if not isinstance(filing.filing_date, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}", filing.filing_date
    ):
        errors.append("filing_date must use YYYY-MM-DD format.")
    else:
        try:
            datetime.strptime(filing.filing_date, "%Y-%m-%d")
        except ValueError:
            errors.append("filing_date must be a valid calendar date.")
    if filing.accession_prefix_cik is not None and not _valid_cik(
        filing.accession_prefix_cik
    ):
        errors.append("accession_prefix_cik must be a digit string.")
    for field_name, values in (
        ("issuer_ids", filing.issuer_ids),
        ("registrant_ids", filing.registrant_ids),
        ("provenance_ids", filing.provenance_ids),
    ):
        errors.extend(_string_tuple(values, field_name))
        if (
            isinstance(values, tuple)
            and all(_nonempty(value) for value in values)
            and len(values) != len(set(values))
        ):
            errors.append(f"{field_name} must not contain duplicates.")
    if filing.submitting_entity_id is not None and not _nonempty(
        filing.submitting_entity_id
    ):
        errors.append("submitting_entity_id must be non-empty when supplied.")
    return errors


def validate_exhibit_occurrence(occurrence: object) -> list[str]:
    errors = _validate_record_type(occurrence, ExhibitOccurrence, "exhibit occurrence")
    if errors:
        return errors
    assert isinstance(occurrence, ExhibitOccurrence)
    for field_name in ("occurrence_id", "accession_number", "index_row_sequence", "filename"):
        if not _nonempty(getattr(occurrence, field_name)):
            errors.append(f"{field_name} is required.")
    for field_name in ("description", "document_type"):
        value = getattr(occurrence, field_name)
        if value is not None and not _nonempty(value):
            errors.append(f"{field_name} must be non-empty when supplied.")
    if not is_valid_http_url(occurrence.source_url):
        errors.append("source_url must be a valid absolute HTTP(S) URL.")
    if not is_valid_http_url(occurrence.source_index_url):
        errors.append("source_index_url must be a valid absolute HTTP(S) URL.")
    if not isinstance(occurrence.retrieval_state, RetrievalState):
        errors.append("retrieval_state is invalid.")
    errors.extend(_string_tuple(occurrence.provenance_ids, "provenance_ids"))
    if occurrence.content_version_id is not None and not _nonempty(
        occurrence.content_version_id
    ):
        errors.append("content_version_id must be non-empty when supplied.")
    return errors


def validate_agreement_party(party: object) -> list[str]:
    errors = _validate_record_type(party, AgreementParty, "agreement party")
    if errors:
        return errors
    assert isinstance(party, AgreementParty)
    if not _nonempty(party.party_id) or not _nonempty(party.name):
        errors.append("party_id and party name are required.")
    if party.issuer_id is not None and not _nonempty(party.issuer_id):
        errors.append("party issuer_id must be non-empty when supplied.")
    return errors


def validate_agreement_family(family: object) -> list[str]:
    errors = _validate_record_type(family, AgreementFamily, "agreement family")
    if errors:
        return errors
    assert isinstance(family, AgreementFamily)
    if not _nonempty(family.family_id):
        errors.append("family_id is required.")
    errors.extend(_string_tuple(family.party_ids, "party_ids"))
    if (
        isinstance(family.party_ids, tuple)
        and all(_nonempty(value) for value in family.party_ids)
        and len(set(family.party_ids)) != len(family.party_ids)
    ):
        errors.append("party_ids must not contain duplicates.")
    if family.description is not None and not _nonempty(family.description):
        errors.append("family description must be non-empty when supplied.")
    return errors


def validate_content_version(version: object) -> list[str]:
    errors = _validate_record_type(version, AgreementContentVersion, "content version")
    if errors:
        return errors
    assert isinstance(version, AgreementContentVersion)
    if not _nonempty(version.content_version_id):
        errors.append("content_version_id is required.")
    if not _valid_sha256(version.source_byte_sha256):
        errors.append("source_byte_sha256 must be a 64-character hexadecimal SHA-256.")
    if not _valid_sha256(version.normalized_text_sha256):
        errors.append("normalized_text_sha256 must be a 64-character hexadecimal SHA-256.")
    return errors


def validate_relationship(relationship: object) -> list[str]:
    errors = _validate_record_type(relationship, EntityRelationship, "relationship")
    if errors:
        return errors
    assert isinstance(relationship, EntityRelationship)
    fields = (
        "relationship_id",
        "source_type",
        "source_id",
        "target_type",
        "target_id",
        "relationship_type",
    )
    for field_name in fields:
        if not _nonempty(getattr(relationship, field_name)):
            errors.append(f"{field_name} is required.")
    if relationship.source_type == relationship.target_type and (
        relationship.source_id == relationship.target_id
    ):
        errors.append("self-referential relationships are not allowed.")
    if not _nonempty(relationship.relationship_type):
        errors.append("relationship_type must be a non-empty string.")
    elif _nonempty(relationship.source_type) and _nonempty(relationship.target_type):
        endpoints = RELATIONSHIP_ENDPOINTS.get(relationship.relationship_type)
        pair = (relationship.source_type, relationship.target_type)
        if endpoints is None or pair not in endpoints:
            errors.append("relationship type is not allowed for these endpoint types.")
    if not isinstance(relationship.status, RelationshipStatus):
        errors.append("relationship status is invalid.")
    if isinstance(relationship.status, RelationshipStatus) and relationship.status in {
        RelationshipStatus.ADJUDICATED,
        RelationshipStatus.REJECTED,
    }:
        if not _nonempty(relationship.adjudicator_id):
            errors.append("finalized relationships require adjudicator_id.")
        if not _nonempty(relationship.evidence):
            errors.append("finalized relationships require evidence.")
    elif relationship.evidence is not None and not _nonempty(relationship.evidence):
        errors.append("relationship evidence must be non-empty when supplied.")
    return errors


def validate_content_equivalence(equivalence: object) -> list[str]:
    errors = _validate_record_type(equivalence, ContentEquivalence, "content equivalence")
    if errors:
        return errors
    assert isinstance(equivalence, ContentEquivalence)
    if not _nonempty(equivalence.equivalence_id):
        errors.append("equivalence_id is required.")
    if not _nonempty(equivalence.left_content_version_id) or not _nonempty(
        equivalence.right_content_version_id
    ):
        errors.append("both content version IDs are required.")
    if equivalence.left_content_version_id == equivalence.right_content_version_id:
        errors.append("content equivalence must reference two distinct records.")
    if not isinstance(equivalence.kind, ContentEquivalenceKind):
        errors.append("content equivalence kind is invalid.")
    if equivalence.evidence is not None and not _nonempty(equivalence.evidence):
        errors.append("equivalence evidence must be non-empty when supplied.")
    return errors


def validate_request_observation(observation: object) -> list[str]:
    errors = _validate_record_type(observation, RequestObservation, "request observation")
    if errors:
        return errors
    assert isinstance(observation, RequestObservation)
    for field_name in (
        "observation_id",
        "request_series_id",
        "parser_version",
        "schema_version",
        "configuration_id",
    ):
        if not _nonempty(getattr(observation, field_name)):
            errors.append(f"{field_name} is required.")
    if not is_valid_http_url(observation.requested_url):
        errors.append("requested_url must be a valid absolute HTTP(S) URL.")
    if parse_utc_timestamp(observation.retrieved_at) is None:
        errors.append("retrieved_at must include a valid explicit UTC offset.")
    if type(observation.attempt_number) is not int or observation.attempt_number < 1:
        errors.append("attempt_number must be an integer of at least 1.")
    if not isinstance(observation.outcome, RequestOutcome):
        errors.append("outcome is invalid.")
    status_is_integer = type(observation.http_status) is int
    if observation.http_status is not None and (
        not status_is_integer or not 100 <= observation.http_status <= 599
    ):
        errors.append("http_status must be an integer from 100 through 599.")
    if not isinstance(observation.failure_category, (FailureCategory, type(None))):
        errors.append("failure_category is invalid.")
    if observation.outcome == RequestOutcome.SUCCEEDED:
        if (
            not status_is_integer
            or observation.http_status is None
            or not 200 <= observation.http_status < 300
        ):
            errors.append("successful requests require an HTTP 2xx response.")
        if observation.failure_category is not None:
            errors.append("successful requests must not have a failure_category.")
    elif observation.outcome == RequestOutcome.FAILED:
        if (
            status_is_integer
            and observation.http_status is not None
            and 200 <= observation.http_status < 300
        ):
            errors.append("failed requests cannot have an HTTP 2xx response.")
        if observation.failure_category is None:
            errors.append("failed requests require a failure_category.")
    return errors


def validate_status_observation(observation: object) -> list[str]:
    errors = _validate_record_type(observation, StatusObservation, "status observation")
    if errors:
        return errors
    assert isinstance(observation, StatusObservation)
    for field_name in ("observation_id", "entity_type", "entity_id"):
        if not _nonempty(getattr(observation, field_name)):
            errors.append(f"{field_name} is required.")
    if parse_utc_timestamp(observation.observed_at) is None:
        errors.append("observed_at must include a valid explicit UTC offset.")
    if not isinstance(observation.status, StageStatus):
        errors.append("status is invalid.")
    if observation.provenance_id is not None and not _nonempty(observation.provenance_id):
        errors.append("provenance_id must be non-empty when supplied.")
    errors.extend(_string_tuple(observation.evidence_references, "evidence_references"))
    if (
        observation.status == StageStatus.SOURCE_UNAVAILABLE
        and not observation.evidence_references
    ):
        errors.append("source_unavailable status requires evidence_references.")
    if observation.screening_record_id is not None and not _nonempty(
        observation.screening_record_id
    ):
        errors.append("screening_record_id must be non-empty when supplied.")
    if isinstance(observation.status, StageStatus) and observation.status in {
        StageStatus.HUMAN_SCREENING_UNRESOLVED,
        StageStatus.HUMAN_CONFIRMED_INCLUSION,
        StageStatus.HUMAN_CONFIRMED_EXCLUSION,
    } and not _nonempty(observation.screening_record_id):
        errors.append("human screening statuses require screening_record_id.")
    return errors


def validate_screening_record(record: object) -> list[str]:
    errors = _validate_record_type(record, ScreeningRecord, "screening record")
    if errors:
        return errors
    assert isinstance(record, ScreeningRecord)
    for field_name in ("screening_record_id", "entity_type", "entity_id"):
        if not _nonempty(getattr(record, field_name)):
            errors.append(f"{field_name} is required.")
    if not isinstance(record.decision, ScreeningDecision):
        errors.append("screening decision is invalid.")
    if not isinstance(record.decision_basis, DecisionBasis):
        errors.append("screening decision basis is invalid.")
    if parse_utc_timestamp(record.reviewed_at) is None:
        errors.append("reviewed_at must include a valid explicit UTC offset.")
    if not _nonempty(record.reviewer_id):
        errors.append("screening records require reviewer_id.")
    if not _nonempty(record.rationale):
        errors.append("screening records require rationale.")
    errors.extend(_string_tuple(record.evidence_references, "evidence_references"))
    if not record.evidence_references:
        errors.append("screening records require evidence_references.")
    if isinstance(record.decision, ScreeningDecision) and record.decision in {
        ScreeningDecision.INCLUDED,
        ScreeningDecision.EXCLUDED,
    } and (
        record.decision_basis != DecisionBasis.ELIGIBILITY_REVIEW
    ):
        errors.append("technical inability to assess cannot be an eligibility decision.")
    if (
        record.decision == ScreeningDecision.UNRESOLVED
        and record.decision_basis == DecisionBasis.ELIGIBILITY_REVIEW
        and not _nonempty(record.rationale)
    ):
        errors.append("unresolved eligibility review requires rationale.")
    return errors


def to_jsonable(value: Any, *, field_name: str | None = None) -> Any:
    """Convert records to canonical JSON values, sorting unordered ID tuples."""
    unordered_id_fields = {
        "issuer_ids",
        "registrant_ids",
        "provenance_ids",
        "party_ids",
        "evidence_references",
    }
    if hasattr(value, "__dataclass_fields__"):
        return to_jsonable(asdict(value))
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, dict):
        return {
            key: to_jsonable(item, field_name=key)
            for key, item in sorted(value.items())
        }
    if isinstance(value, (tuple, list)):
        items = [to_jsonable(item) for item in value]
        if field_name in unordered_id_fields:
            return sorted(items)
        return items
    if isinstance(value, str) and field_name in {
        "retrieved_at",
        "observed_at",
        "reviewed_at",
    }:
        return canonical_utc_timestamp(value)
    if isinstance(value, str) and field_name in {
        "source_byte_sha256",
        "normalized_text_sha256",
    }:
        normalized = _normalize_sha256(value)
        return normalized if normalized is not None else value
    return value
