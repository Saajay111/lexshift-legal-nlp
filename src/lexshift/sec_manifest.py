"""Cross-record validation and deterministic serialization for SEC metadata."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass

from lexshift.sec_schema import (
    ACYCLIC_RELATIONSHIPS,
    RELATIONSHIP_ENDPOINTS,
    SYMMETRIC_RELATIONSHIPS,
    AgreementContentVersion,
    AgreementFamily,
    AgreementParty,
    ContentEquivalence,
    ContentEquivalenceKind,
    EntityRelationship,
    ExhibitOccurrence,
    Filing,
    FilingRegistrant,
    RelationshipStatus,
    RequestObservation,
    RequestOutcome,
    ResearchIssuer,
    RetrievalState,
    ScreeningDecision,
    ScreeningRecord,
    StageStatus,
    StatusObservation,
    SubmittingEntity,
    is_valid_http_url,
    parse_utc_timestamp,
    to_jsonable,
    validate_agreement_family,
    validate_agreement_party,
    validate_content_equivalence,
    validate_content_version,
    validate_exhibit_occurrence,
    validate_filing,
    validate_filing_registrant,
    validate_issuer,
    validate_relationship,
    validate_request_observation,
    validate_screening_record,
    validate_status_observation,
    validate_submitting_entity,
)


@dataclass(frozen=True)
class SecManifest:
    schema_version: str
    issuers: tuple[ResearchIssuer, ...] = ()
    registrants: tuple[FilingRegistrant, ...] = ()
    submitting_entities: tuple[SubmittingEntity, ...] = ()
    filings: tuple[Filing, ...] = ()
    exhibits: tuple[ExhibitOccurrence, ...] = ()
    parties: tuple[AgreementParty, ...] = ()
    agreement_families: tuple[AgreementFamily, ...] = ()
    content_versions: tuple[AgreementContentVersion, ...] = ()
    relationships: tuple[EntityRelationship, ...] = ()
    content_equivalences: tuple[ContentEquivalence, ...] = ()
    request_observations: tuple[RequestObservation, ...] = ()
    status_observations: tuple[StatusObservation, ...] = ()
    screening_records: tuple[ScreeningRecord, ...] = ()


_RECORD_COLLECTIONS = (
    ("issuers", ResearchIssuer, validate_issuer, "issuer_id", "issuer"),
    ("registrants", FilingRegistrant, validate_filing_registrant, "registrant_id", "registrant"),
    (
        "submitting_entities",
        SubmittingEntity,
        validate_submitting_entity,
        "submitting_entity_id",
        "submitting entity",
    ),
    ("filings", Filing, validate_filing, "accession_number", "filing"),
    ("exhibits", ExhibitOccurrence, validate_exhibit_occurrence, "occurrence_id", "exhibit"),
    ("parties", AgreementParty, validate_agreement_party, "party_id", "agreement party"),
    ("agreement_families", AgreementFamily, validate_agreement_family, "family_id", "family"),
    (
        "content_versions",
        AgreementContentVersion,
        validate_content_version,
        "content_version_id",
        "content version",
    ),
    (
        "relationships",
        EntityRelationship,
        validate_relationship,
        "relationship_id",
        "relationship",
    ),
    (
        "content_equivalences",
        ContentEquivalence,
        validate_content_equivalence,
        "equivalence_id",
        "content equivalence",
    ),
    (
        "request_observations",
        RequestObservation,
        validate_request_observation,
        "observation_id",
        "request observation",
    ),
    (
        "status_observations",
        StatusObservation,
        validate_status_observation,
        "observation_id",
        "status observation",
    ),
    (
        "screening_records",
        ScreeningRecord,
        validate_screening_record,
        "screening_record_id",
        "screening record",
    ),
)

_ENTITY_COLLECTIONS = {
    "research_issuer": "issuers",
    "filing_registrant": "registrants",
    "submitting_entity": "submitting_entities",
    "filing": "filings",
    "exhibit_occurrence": "exhibits",
    "agreement_party": "parties",
    "agreement_family": "agreement_families",
    "content_version": "content_versions",
}

_SCREENING_EVIDENCE_TYPES = {
    "research_issuer": frozenset({"research_issuer"}),
    "filing_registrant": frozenset({"filing_registrant"}),
    "submitting_entity": frozenset({"submitting_entity"}),
    "filing": frozenset({"filing"}),
    "exhibit_occurrence": frozenset(
        {"exhibit_occurrence", "content_version"}
    ),
    "agreement_party": frozenset({"agreement_party"}),
    "agreement_family": frozenset({"agreement_family"}),
    "content_version": frozenset({"content_version"}),
}


def _records(
    manifest: SecManifest, name: str, expected_type: type, errors: list[str]
) -> tuple[object, ...]:
    value = getattr(manifest, name)
    if not isinstance(value, tuple):
        errors.append(f"{name} must be a tuple.")
        return ()
    valid_records = []
    for index, record in enumerate(value):
        if not isinstance(record, expected_type):
            errors.append(f"{name}[{index}] must be {expected_type.__name__}.")
        else:
            valid_records.append(record)
    return tuple(valid_records)


def _unique_ids(
    records: tuple[object, ...], field: str, label: str
) -> list[str]:
    values = [
        getattr(record, field)
        for record in records
        if isinstance(getattr(record, field, None), str)
        and getattr(record, field).strip()
    ]
    return [
        f"Duplicate {label} ID: {value}."
        for value, count in sorted(Counter(values).items())
        if count > 1
    ]


def _check_references(
    ids: object, available: set[str], label: str, owner: str
) -> list[str]:
    if not isinstance(ids, tuple):
        return [f"{owner} references must be a tuple of {label} IDs."]
    errors = []
    for value in ids:
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{owner} contains an invalid {label} ID.")
        elif value not in available:
            errors.append(f"{owner} references unknown {label} ID: {value}.")
    return errors


def _entity_ids(records_by_name: dict[str, tuple[object, ...]]) -> dict[str, set[str]]:
    id_fields = {
        "research_issuer": ("issuers", "issuer_id"),
        "filing_registrant": ("registrants", "registrant_id"),
        "submitting_entity": ("submitting_entities", "submitting_entity_id"),
        "filing": ("filings", "accession_number"),
        "exhibit_occurrence": ("exhibits", "occurrence_id"),
        "agreement_party": ("parties", "party_id"),
        "agreement_family": ("agreement_families", "family_id"),
        "content_version": ("content_versions", "content_version_id"),
    }
    return {
        entity_type: {
            getattr(record, field)
            for record in records_by_name[collection]
            if isinstance(getattr(record, field), str)
        }
        for entity_type, (collection, field) in id_fields.items()
    }


def _relationship_key(
    relationship: EntityRelationship,
) -> tuple[str, str, str, str, str, str]:
    source = (relationship.source_type, relationship.source_id)
    target = (relationship.target_type, relationship.target_id)
    if relationship.relationship_type in SYMMETRIC_RELATIONSHIPS:
        source, target = sorted((source, target))
    return (
        relationship.relationship_type,
        source[0],
        source[1],
        target[0],
        target[1],
        relationship.status.value
        if isinstance(relationship.status, RelationshipStatus)
        else str(relationship.status),
    )


def _has_cycle(edges: dict[str, set[str]]) -> bool:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> bool:
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        if any(visit(target) for target in edges.get(node, set())):
            return True
        visiting.remove(node)
        visited.add(node)
        return False

    return any(visit(node) for node in edges)


def _validate_relationship_consistency(
    relationships: tuple[EntityRelationship, ...],
) -> list[str]:
    errors: list[str] = []
    seen: set[tuple[str, str, str, str, str, str]] = set()
    adjudication_states: dict[tuple[str, str, str, str, str], set[RelationshipStatus]] = {}
    adjudicated_family_by_entity: dict[tuple[str, str], set[str]] = {}
    adjudicated_version_by_occurrence: dict[str, set[str]] = {}
    adjudicated_occurrence_pairs: set[tuple[str, str]] = set()
    rejected_relationships: list[EntityRelationship] = []
    adjudicated_version_edges: dict[str, dict[str, set[str]]] = {
        relation_type: {} for relation_type in ACYCLIC_RELATIONSHIPS
    }
    family_components: dict[tuple[str, str], tuple[str, str]] = {}

    def find(node: tuple[str, str]) -> tuple[str, str]:
        parent = family_components.setdefault(node, node)
        if parent != node:
            family_components[node] = find(parent)
        return family_components[node]

    def union(left: tuple[str, str], right: tuple[str, str]) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            first, second = sorted((left_root, right_root))
            family_components[second] = first

    for relationship in relationships:
        if (
            not isinstance(relationship, EntityRelationship)
            or not isinstance(relationship.status, RelationshipStatus)
            or not all(
                isinstance(value, str)
                for value in (
                    relationship.source_type,
                    relationship.source_id,
                    relationship.target_type,
                    relationship.target_id,
                    relationship.relationship_type,
                )
            )
        ):
            continue
        key = _relationship_key(relationship)
        if key in seen:
            errors.append(f"Duplicate relationship record: {key[:5]}.")
        seen.add(key)
        adjudication_states.setdefault(key[:5], set()).add(relationship.status)

        if relationship.status != RelationshipStatus.ADJUDICATED:
            if relationship.status == RelationshipStatus.REJECTED:
                rejected_relationships.append(relationship)
            continue

        relation_type = relationship.relationship_type
        if relation_type == "member_of_family":
            entity = (relationship.source_type, relationship.source_id)
            adjudicated_family_by_entity.setdefault(entity, set()).add(
                relationship.target_id
            )
            find(entity)
        elif relation_type == "occurrence_of_version":
            adjudicated_version_by_occurrence.setdefault(
                relationship.source_id, set()
            ).add(relationship.target_id)
            adjudicated_occurrence_pairs.add(
                (relationship.source_id, relationship.target_id)
            )
            union(
                ("exhibit_occurrence", relationship.source_id),
                ("content_version", relationship.target_id),
            )
        elif relation_type in ACYCLIC_RELATIONSHIPS:
            adjudicated_version_edges[relation_type].setdefault(
                relationship.source_id, set()
            ).add(relationship.target_id)
        elif relation_type == "same_family_as":
            union(
                ("content_version", relationship.source_id),
                ("content_version", relationship.target_id),
            )

    family_targets_by_component: dict[tuple[str, str], set[str]] = {}
    for entity, targets in adjudicated_family_by_entity.items():
        family_targets_by_component.setdefault(find(entity), set()).update(targets)
        if len(targets) > 1:
            errors.append(
                f"{entity[0]} {entity[1]} has conflicting adjudicated family links."
            )
    for occurrence_id, targets in adjudicated_version_by_occurrence.items():
        if len(targets) > 1:
            errors.append(
                f"exhibit_occurrence {occurrence_id} has conflicting adjudicated "
                "content-version links."
            )
    for relation_type, edges in adjudicated_version_edges.items():
        if _has_cycle(edges):
            errors.append(f"Adjudicated {relation_type} relationships contain a cycle.")

    for relation, statuses in adjudication_states.items():
        if (
            RelationshipStatus.ADJUDICATED in statuses
            and RelationshipStatus.REJECTED in statuses
        ):
            errors.append(f"Contradictory adjudications for relationship {relation}.")

    for component, family_targets in family_targets_by_component.items():
        if len(family_targets) > 1:
            errors.append(
                f"Adjudicated relationship component containing {component} has "
                "conflicting family assignments."
            )
            break

    for relationship in rejected_relationships:
        relation_type = relationship.relationship_type
        source = (relationship.source_type, relationship.source_id)
        target = (relationship.target_type, relationship.target_id)
        contradicted = False
        if relation_type == "same_family_as":
            source_component = find(source)
            target_component = find(target)
            contradicted = (
                source_component == target_component
                or bool(
                    family_targets_by_component.get(source_component, set())
                    & family_targets_by_component.get(target_component, set())
                )
            )
        elif relation_type == "occurrence_of_version":
            contradicted = (relationship.source_id, relationship.target_id) in (
                adjudicated_occurrence_pairs
            )
        elif relation_type == "member_of_family":
            contradicted = relationship.target_id in family_targets_by_component.get(
                find(source), set()
            )
        if contradicted:
            errors.append(
                f"Rejected {relation_type} relationship contradicts adjudicated "
                f"identity: {source} -> {target}."
            )
    return errors


def _validate_status_histories(
    records_by_name: dict[str, tuple[object, ...]],
    errors: list[str],
) -> None:
    histories: dict[tuple[str, str], list[StatusObservation]] = {}
    for observation in records_by_name["status_observations"]:
        if (
            not isinstance(observation.entity_type, str)
            or not isinstance(observation.entity_id, str)
            or not isinstance(observation.status, StageStatus)
        ):
            continue
        histories.setdefault((observation.entity_type, observation.entity_id), []).append(
            observation
        )
    screens = {
        record.screening_record_id: record
        for record in records_by_name["screening_records"]
        if isinstance(record.screening_record_id, str)
    }

    terminal = {
        StageStatus.HUMAN_CONFIRMED_INCLUSION,
        StageStatus.HUMAN_CONFIRMED_EXCLUSION,
    }
    for key, history in histories.items():
        parsed = []
        for item in history:
            instant = parse_utc_timestamp(item.observed_at)
            if instant is not None:
                parsed.append((instant, item))
        parsed.sort(key=lambda pair: (pair[0], str(pair[1].observation_id)))
        instants = [instant for instant, _ in parsed]
        if len(instants) != len(set(instants)):
            errors.append(f"Duplicate status timestamp instant for entity {key}.")
        previous: StageStatus | None = None
        for instant, current in parsed:
            if previous in terminal:
                errors.append(f"Confirmed screening status is terminal for {key}.")
            if current.status in terminal | {StageStatus.HUMAN_SCREENING_UNRESOLVED}:
                screen = (
                    screens.get(current.screening_record_id)
                    if isinstance(current.screening_record_id, str)
                    else None
                )
                expected_decision = {
                    StageStatus.HUMAN_SCREENING_UNRESOLVED: ScreeningDecision.UNRESOLVED,
                    StageStatus.HUMAN_CONFIRMED_INCLUSION: ScreeningDecision.INCLUDED,
                    StageStatus.HUMAN_CONFIRMED_EXCLUSION: ScreeningDecision.EXCLUDED,
                }[current.status]
                if screen is None:
                    errors.append(
                        f"Human screening status for {key} requires a screening record."
                    )
                elif (
                    (screen.entity_type, screen.entity_id) != key
                    or screen.decision != expected_decision
                ):
                    errors.append(
                        f"Human screening status for {key} does not match its screening record."
                    )
                elif parse_utc_timestamp(screen.reviewed_at) != instant:
                    errors.append(
                        f"Screening record time does not match status time for {key}."
                    )
            if current.status in terminal and previous != StageStatus.HUMAN_SCREENING_UNRESOLVED:
                errors.append(
                    f"Confirmed screening status for {key} must follow "
                    "human_screening_unresolved."
                )
            previous = current.status


def _validate_retrieval_states(
    records_by_name: dict[str, tuple[object, ...]],
    errors: list[str],
) -> None:
    requests = {
        record.observation_id: record
        for record in records_by_name["request_observations"]
        if isinstance(record.observation_id, str)
    }
    versions = {
        record.content_version_id: record
        for record in records_by_name["content_versions"]
        if isinstance(record.content_version_id, str)
    }
    statuses_by_entity: dict[tuple[str, str], list[StatusObservation]] = {}
    for status in records_by_name["status_observations"]:
        if not isinstance(status.entity_type, str) or not isinstance(status.entity_id, str):
            continue
        statuses_by_entity.setdefault((status.entity_type, status.entity_id), []).append(
            status
        )
    adjudicated_occurrence_relationships: dict[str, set[str]] = {}
    rejected_occurrence_relationships: dict[str, set[str]] = {}
    for relationship in records_by_name["relationships"]:
        if (
            isinstance(relationship, EntityRelationship)
            and relationship.relationship_type == "occurrence_of_version"
            and relationship.source_type == "exhibit_occurrence"
            and isinstance(relationship.source_id, str)
            and isinstance(relationship.target_id, str)
        ):
            if relationship.status == RelationshipStatus.ADJUDICATED:
                adjudicated_occurrence_relationships.setdefault(
                    relationship.source_id, set()
                ).add(relationship.target_id)
            elif relationship.status == RelationshipStatus.REJECTED:
                rejected_occurrence_relationships.setdefault(
                    relationship.source_id, set()
                ).add(relationship.target_id)

    for exhibit in records_by_name["exhibits"]:
        if not isinstance(exhibit, ExhibitOccurrence):
            continue
        if not isinstance(exhibit.occurrence_id, str):
            continue
        adjudicated_targets = adjudicated_occurrence_relationships.get(
            exhibit.occurrence_id, set()
        )
        if (
            isinstance(exhibit.content_version_id, str)
            and adjudicated_targets
            and exhibit.content_version_id not in adjudicated_targets
        ):
            errors.append(
                f"Exhibit {exhibit.occurrence_id} content_version_id conflicts with "
                "its adjudicated occurrence_of_version relationship."
            )
        if (
            isinstance(exhibit.content_version_id, str)
            and exhibit.content_version_id
            in rejected_occurrence_relationships.get(exhibit.occurrence_id, set())
        ):
            errors.append(
                f"Exhibit {exhibit.occurrence_id} content_version_id conflicts with "
                "its rejected occurrence_of_version relationship."
            )
        if not isinstance(exhibit.provenance_ids, tuple):
            continue
        referenced = [
            requests[item]
            for item in exhibit.provenance_ids
            if isinstance(item, str) and item in requests
        ]
        source_requests = [
            item for item in referenced if item.requested_url == exhibit.source_url
        ]
        successes = [
            item for item in source_requests if item.outcome == RequestOutcome.SUCCEEDED
        ]
        failures = [
            item for item in source_requests if item.outcome == RequestOutcome.FAILED
        ]
        state = exhibit.retrieval_state
        version = (
            versions.get(exhibit.content_version_id)
            if isinstance(exhibit.content_version_id, str)
            else None
        )

        if state == RetrievalState.NOT_REQUESTED:
            if source_requests or exhibit.content_version_id is not None:
                errors.append(
                    f"{exhibit.occurrence_id} is not_requested but has source request "
                    "or content-version evidence."
                )
        elif state == RetrievalState.SOURCE_UNAVAILABLE:
            explicit = any(
                status.status == StageStatus.SOURCE_UNAVAILABLE
                for status in statuses_by_entity.get(
                    ("exhibit_occurrence", exhibit.occurrence_id), []
                )
            )
            if not explicit or successes or exhibit.content_version_id is not None:
                errors.append(
                    f"{exhibit.occurrence_id} source_unavailable requires an explicit "
                    "evidence-backed status and no successful retrieval."
                )
        elif state == RetrievalState.RETRIEVAL_FAILED:
            if not failures or successes or exhibit.content_version_id is not None:
                errors.append(
                    f"{exhibit.occurrence_id} retrieval_failed requires failed-only "
                    "source request observations and no content version."
                )
        elif state == RetrievalState.RESPONSE_RECEIVED:
            if not successes or exhibit.content_version_id is not None:
                errors.append(
                    f"{exhibit.occurrence_id} response_received requires a matching "
                    "successful request and no content version."
                )
        elif state == RetrievalState.CONTENT_RETRIEVED:
            if (
                not successes
                or version is None
                or not isinstance(version.source_byte_sha256, str)
            ):
                errors.append(
                    f"{exhibit.occurrence_id} content_retrieved requires a matching "
                    "successful request and source-byte hash."
                )
        elif state == RetrievalState.UNRESOLVED and successes:
            errors.append(
                f"{exhibit.occurrence_id} has a successful source response; use "
                "response_received or content_retrieved."
            )
        elif state == RetrievalState.UNRESOLVED and failures:
            errors.append(
                f"{exhibit.occurrence_id} has a failed source retrieval; use "
                "retrieval_failed or record explicit source-unavailable evidence."
            )


def validate_sec_manifest(manifest: object) -> list[str]:
    """Return record, identity, foreign-key, provenance, and state errors."""
    if not isinstance(manifest, SecManifest):
        return ["manifest must be a SecManifest."]
    errors: list[str] = []
    if not isinstance(manifest.schema_version, str) or not manifest.schema_version.strip():
        errors.append("schema_version is required.")

    records_by_name: dict[str, tuple[object, ...]] = {}
    for name, expected, validator, id_field, label in _RECORD_COLLECTIONS:
        records = _records(manifest, name, expected, errors)
        records_by_name[name] = records
        for record in records:
            errors.extend(validator(record))
        errors.extend(_unique_ids(records, id_field, label))

    entity_ids = _entity_ids(records_by_name)
    request_ids = {
        record.observation_id
        for record in records_by_name["request_observations"]
        if isinstance(record.observation_id, str)
    }
    screening_ids = {
        record.screening_record_id
        for record in records_by_name["screening_records"]
        if isinstance(record.screening_record_id, str)
    }
    successful_request_ids = {
        record.observation_id
        for record in records_by_name["request_observations"]
        if isinstance(record.observation_id, str)
        and record.outcome == RequestOutcome.SUCCEEDED
    }
    request_by_id = {
        record.observation_id: record
        for record in records_by_name["request_observations"]
        if isinstance(record.observation_id, str)
    }
    errors.extend(_validate_request_series(records_by_name["request_observations"]))
    errors.extend(_validate_relationship_consistency(records_by_name["relationships"]))

    for filing in records_by_name["filings"]:
        if not filing.provenance_ids:
            errors.append(f"Filing {filing.accession_number} requires provenance_ids.")
        errors.extend(
            _check_references(
                filing.issuer_ids,
                entity_ids["research_issuer"],
                "issuer",
                filing.accession_number,
            )
        )
        errors.extend(
            _check_references(
                filing.registrant_ids,
                entity_ids["filing_registrant"],
                "registrant",
                filing.accession_number,
            )
        )
        if filing.submitting_entity_id is not None:
            errors.extend(
                _check_references(
                    (filing.submitting_entity_id,),
                    entity_ids["submitting_entity"],
                    "submitting entity",
                    filing.accession_number,
                )
            )
        errors.extend(
            _check_references(
                filing.provenance_ids,
                request_ids,
                "provenance",
                filing.accession_number,
            )
        )

    for party in records_by_name["parties"]:
        if party.issuer_id is not None:
            errors.extend(
                _check_references(
                    (party.issuer_id,),
                    entity_ids["research_issuer"],
                    "issuer",
                    party.party_id,
                )
            )
    for family in records_by_name["agreement_families"]:
        errors.extend(
            _check_references(
                family.party_ids,
                entity_ids["agreement_party"],
                "party",
                family.family_id,
            )
        )

    for exhibit in records_by_name["exhibits"]:
        if not exhibit.provenance_ids:
            errors.append(f"Exhibit occurrence {exhibit.occurrence_id} requires provenance_ids.")
        errors.extend(
            _check_references(
                (exhibit.accession_number,),
                entity_ids["filing"],
                "filing",
                exhibit.occurrence_id,
            )
        )
        errors.extend(
            _check_references(
                exhibit.provenance_ids,
                request_ids,
                "provenance",
                exhibit.occurrence_id,
            )
        )
        if exhibit.content_version_id is not None:
            errors.extend(
                _check_references(
                    (exhibit.content_version_id,),
                    entity_ids["content_version"],
                    "content version",
                    exhibit.occurrence_id,
                )
            )

    for relationship in records_by_name["relationships"]:
        if not isinstance(relationship, EntityRelationship):
            continue
        if not all(
            isinstance(value, str)
            for value in (
                relationship.relationship_type,
                relationship.relationship_id,
                relationship.source_type,
                relationship.source_id,
                relationship.target_type,
                relationship.target_id,
            )
        ):
            continue
        endpoints = RELATIONSHIP_ENDPOINTS.get(relationship.relationship_type)
        valid_endpoint = (
            endpoints is not None
            and (relationship.source_type, relationship.target_type) in endpoints
        )
        for entity_type, entity_id in (
            (relationship.source_type, relationship.source_id),
            (relationship.target_type, relationship.target_id),
        ):
            if entity_type not in entity_ids:
                errors.append(f"Unsupported relationship endpoint type: {entity_type}.")
            else:
                errors.extend(
                    _check_references(
                        (entity_id,),
                        entity_ids[entity_type],
                        entity_type,
                        relationship.relationship_id,
                    )
                )
        if not valid_endpoint:
            errors.append(
                f"Relationship {relationship.relationship_id} has invalid endpoint types."
            )

    for equivalence in records_by_name["content_equivalences"]:
        if not isinstance(equivalence, ContentEquivalence):
            continue
        errors.extend(
            _check_references(
                (equivalence.left_content_version_id, equivalence.right_content_version_id),
                entity_ids["content_version"],
                "content version",
                equivalence.equivalence_id,
            )
        )
        versions = {
            item.content_version_id: item
            for item in records_by_name["content_versions"]
            if isinstance(item.content_version_id, str)
        }
        left = (
            versions.get(equivalence.left_content_version_id)
            if isinstance(equivalence.left_content_version_id, str)
            else None
        )
        right = (
            versions.get(equivalence.right_content_version_id)
            if isinstance(equivalence.right_content_version_id, str)
            else None
        )
        if (
            left is not None
            and right is not None
            and isinstance(equivalence.kind, ContentEquivalenceKind)
        ):
            if (
                equivalence.kind == ContentEquivalenceKind.SOURCE_BYTE_EXACT
                and (
                    left.source_byte_sha256 is None
                    or left.source_byte_sha256 != right.source_byte_sha256
                )
            ):
                errors.append(
                    f"{equivalence.equivalence_id} source-byte hashes do not establish equality."
                )
            if (
                equivalence.kind == ContentEquivalenceKind.NORMALIZED_TEXT_EXACT
                and (
                    left.normalized_text_sha256 is None
                    or left.normalized_text_sha256 != right.normalized_text_sha256
                )
            ):
                errors.append(
                    f"{equivalence.equivalence_id} normalized-text hashes do not "
                    "establish equality."
                )
    errors.extend(
        _duplicate_equivalences(records_by_name["content_equivalences"])
    )

    for status in records_by_name["status_observations"]:
        if not isinstance(status, StatusObservation):
            continue
        if not isinstance(status.entity_type, str):
            continue
        if status.entity_type not in entity_ids:
            errors.append(f"Unsupported status entity type: {status.entity_type}.")
        else:
            errors.extend(
                _check_references(
                    (status.entity_id,),
                    entity_ids[status.entity_type],
                    status.entity_type,
                    status.observation_id,
                )
            )
        if status.provenance_id is not None:
            errors.extend(
                _check_references(
                    (status.provenance_id,),
                    request_ids,
                    "provenance",
                    status.observation_id,
                )
            )
        if status.screening_record_id is not None:
            errors.extend(
                _check_references(
                    (status.screening_record_id,),
                    screening_ids,
                    "screening record",
                    status.observation_id,
                )
            )
        for evidence in (
            status.evidence_references
            if isinstance(status.evidence_references, tuple)
            else ()
        ):
            if not _valid_evidence_reference(evidence, entity_ids, request_ids):
                errors.append(
                    f"Status {status.observation_id} has unresolved evidence reference: "
                    f"{evidence}."
                )

    for record in records_by_name["screening_records"]:
        if not isinstance(record, ScreeningRecord):
            continue
        if not isinstance(record.entity_type, str):
            continue
        if record.entity_type not in entity_ids:
            errors.append(f"Unsupported screening entity type: {record.entity_type}.")
        else:
            errors.extend(
                _check_references(
                    (record.entity_id,),
                    entity_ids[record.entity_type],
                    record.entity_type,
                    record.screening_record_id,
                )
            )
        for evidence in (
            record.evidence_references
            if isinstance(record.evidence_references, tuple)
            else ()
        ):
            reference_kind, reference_value, reference_error = (
                _parse_screening_evidence_reference(evidence, entity_ids)
            )
            if reference_error is not None:
                errors.append(
                    f"Screening record {record.screening_record_id} has invalid "
                    f"evidence reference {evidence!r}: {reference_error}"
                )
                continue
            if reference_kind == "request":
                request = request_by_id.get(reference_value)
                if request is None:
                    errors.append(
                        f"Screening record {record.screening_record_id} references "
                        f"unknown request observation: {reference_value}."
                    )
                elif not _request_is_bound_to_entity(
                    request,
                    record.entity_type,
                    record.entity_id,
                    records_by_name,
                ):
                    errors.append(
                        f"Screening record {record.screening_record_id} request "
                        f"evidence is not linked to its screened entity."
                    )
            elif reference_kind == "record":
                source_node = reference_value
                source_type, source_id = source_node
                if source_id not in entity_ids[source_type]:
                    errors.append(
                        f"Screening record {record.screening_record_id} references "
                        f"unknown internal record: {source_node}."
                    )
                elif not _internal_screening_evidence_is_bound(
                    source_node, record, records_by_name
                ):
                    errors.append(
                        f"Screening record {record.screening_record_id} internal "
                        f"evidence type or target link is not allowed."
                    )
        if (
            isinstance(record.decision, ScreeningDecision)
            and record.decision
            in {ScreeningDecision.INCLUDED, ScreeningDecision.EXCLUDED}
            and isinstance(record.evidence_references, tuple)
            and not any(
                _is_final_screening_evidence(
                    item,
                    record,
                    entity_ids,
                    request_by_id,
                    successful_request_ids,
                    records_by_name,
                )
                for item in record.evidence_references
            )
        ):
            errors.append(
                f"Final screening record {record.screening_record_id} requires a "
                "declared external URL or linked internal source reference."
            )

    _validate_status_histories(records_by_name, errors)
    _validate_retrieval_states(records_by_name, errors)
    return errors


def _validate_request_series(observations: tuple[object, ...]) -> list[str]:
    errors: list[str] = []
    grouped: dict[str, list[RequestObservation]] = {}
    for observation in observations:
        if (
            isinstance(observation, RequestObservation)
            and isinstance(observation.request_series_id, str)
        ):
            grouped.setdefault(observation.request_series_id, []).append(observation)
    for series_id, attempts in grouped.items():
        reference = attempts[0]
        if any(
            item.requested_url != reference.requested_url
            or item.configuration_id != reference.configuration_id
            for item in attempts
        ):
            errors.append(
                f"Request series {series_id} must retain one URL and configuration."
            )
        valid_attempts = [
            item for item in attempts if type(item.attempt_number) is int
        ]
        numbers = [item.attempt_number for item in valid_attempts]
        if len(numbers) != len(set(numbers)):
            errors.append(f"Request series {series_id} has duplicate attempt numbers.")
        if sorted(numbers) != list(range(1, max(numbers, default=0) + 1)):
            errors.append(
                f"Request series {series_id} attempt numbers must be contiguous from 1."
            )
        ordered = sorted(valid_attempts, key=lambda item: item.attempt_number)
        parsed_times = [parse_utc_timestamp(item.retrieved_at) for item in ordered]
        if any(value is None for value in parsed_times):
            continue
        if any(
            parsed_times[index] > parsed_times[index + 1]
            for index in range(len(parsed_times) - 1)
        ):
            errors.append(
                f"Request series {series_id} timestamps must not move backward by attempt."
            )
    return errors


def _duplicate_equivalences(equivalences: tuple[object, ...]) -> list[str]:
    errors: list[str] = []
    seen: set[tuple[str, str, ContentEquivalenceKind]] = set()
    for equivalence in equivalences:
        if not isinstance(equivalence, ContentEquivalence) or not isinstance(
            equivalence.kind, ContentEquivalenceKind
        ):
            continue
        if not isinstance(equivalence.left_content_version_id, str) or not isinstance(
            equivalence.right_content_version_id, str
        ):
            continue
        pair = tuple(
            sorted(
                (
                    equivalence.left_content_version_id,
                    equivalence.right_content_version_id,
                )
            )
        )
        key = (pair[0], pair[1], equivalence.kind)
        if key in seen:
            errors.append(f"Duplicate content-equivalence record: {key}.")
        seen.add(key)
    return errors


def _valid_evidence_reference(
    value: str, entity_ids: dict[str, set[str]], request_ids: set[str]
) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    if value in request_ids or any(value in values for values in entity_ids.values()):
        return True
    return is_valid_http_url(value)


def _parse_screening_evidence_reference(
    value: object, entity_ids: dict[str, set[str]]
) -> tuple[str | None, object, str | None]:
    if not isinstance(value, str) or not value.strip():
        return None, None, "reference must be a non-empty string."
    kind, separator, identifier = value.partition(":")
    if not separator:
        return None, None, "use url:<URL>, request:<ID>, or record:<type>:<ID>."
    if kind == "url":
        if is_valid_http_url(identifier):
            return "url", identifier, None
        return None, None, "url reference must contain an absolute HTTP(S) URL."
    if kind == "request":
        if identifier.strip():
            return "request", identifier, None
        return None, None, "request reference requires an observation ID."
    if kind == "record":
        entity_type, separator, entity_id = identifier.partition(":")
        if not separator or entity_type not in entity_ids or not entity_id.strip():
            return None, None, "record reference must identify a supported entity and ID."
        return "record", (entity_type, entity_id), None
    return None, None, "unknown evidence reference type."


def _internal_screening_evidence_is_bound(
    source: tuple[str, str],
    screening_record: ScreeningRecord,
    records_by_name: dict[str, tuple[object, ...]],
) -> bool:
    source_type, source_id = source
    target_type = screening_record.entity_type
    target_id = screening_record.entity_id
    if source_type not in _SCREENING_EVIDENCE_TYPES.get(target_type, frozenset()):
        return False
    if source == (target_type, target_id):
        return True
    if target_type != "exhibit_occurrence" or source_type != "content_version":
        return False
    exhibit = next(
        (
            item
            for item in records_by_name["exhibits"]
            if isinstance(item, ExhibitOccurrence)
            and item.occurrence_id == target_id
        ),
        None,
    )
    if exhibit is None:
        return False
    if exhibit.content_version_id == source_id:
        return True
    return any(
        isinstance(relationship, EntityRelationship)
        and relationship.status == RelationshipStatus.ADJUDICATED
        and relationship.relationship_type == "occurrence_of_version"
        and relationship.source_type == "exhibit_occurrence"
        and relationship.source_id == target_id
        and relationship.target_type == "content_version"
        and relationship.target_id == source_id
        for relationship in records_by_name["relationships"]
    )


def _request_is_bound_to_entity(
    request: RequestObservation,
    entity_type: str,
    entity_id: str,
    records_by_name: dict[str, tuple[object, ...]],
) -> bool:
    collection_name = _ENTITY_COLLECTIONS.get(entity_type)
    if collection_name is None:
        return False
    id_field = {
        "research_issuer": "issuer_id",
        "filing_registrant": "registrant_id",
        "submitting_entity": "submitting_entity_id",
        "filing": "accession_number",
        "exhibit_occurrence": "occurrence_id",
        "agreement_party": "party_id",
        "agreement_family": "family_id",
        "content_version": "content_version_id",
    }[entity_type]
    for record in records_by_name[collection_name]:
        if getattr(record, id_field, None) != entity_id:
            continue
        provenance_ids = getattr(record, "provenance_ids", ())
        if isinstance(provenance_ids, tuple) and request.observation_id in provenance_ids:
            return True
        if (
            isinstance(record, ExhibitOccurrence)
            and isinstance(request.requested_url, str)
            and request.requested_url
            in (record.source_url, record.source_index_url)
        ):
            return True
    return False


def _is_final_screening_evidence(
    value: object,
    record: ScreeningRecord,
    entity_ids: dict[str, set[str]],
    request_by_id: dict[str, RequestObservation],
    successful_request_ids: set[str],
    records_by_name: dict[str, tuple[object, ...]],
) -> bool:
    kind, value_data, error = _parse_screening_evidence_reference(value, entity_ids)
    if error is not None:
        return False
    if kind == "url":
        return True
    if kind == "request" and isinstance(value_data, str):
        return (
            value_data in successful_request_ids
            and value_data in request_by_id
            and _request_is_bound_to_entity(
                request_by_id[value_data],
                record.entity_type,
                record.entity_id,
                records_by_name,
            )
        )
    if kind == "record" and isinstance(value_data, tuple):
        return (
            value_data[1] in entity_ids[value_data[0]]
            and _internal_screening_evidence_is_bound(
                value_data, record, records_by_name
            )
        )
    return False


def manifest_to_json(manifest: SecManifest) -> str:
    """Serialize a manifest canonically while preserving request attempt order."""
    payload = to_jsonable(manifest)
    collection_sort_fields = {
        "issuers": ("issuer_id",),
        "registrants": ("registrant_id",),
        "submitting_entities": ("submitting_entity_id",),
        "filings": ("accession_number",),
        "exhibits": ("occurrence_id",),
        "parties": ("party_id",),
        "agreement_families": ("family_id",),
        "content_versions": ("content_version_id",),
        "relationships": ("relationship_id",),
        "content_equivalences": ("equivalence_id",),
        "request_observations": ("request_series_id", "attempt_number"),
        "status_observations": ("entity_type", "entity_id", "observed_at", "observation_id"),
        "screening_records": ("entity_type", "entity_id", "reviewed_at", "screening_record_id"),
    }
    for collection, fields in collection_sort_fields.items():
        payload[collection] = sorted(
            payload[collection],
            key=lambda record: tuple(str(record[field]) for field in fields),
        )
    for equivalence in payload["content_equivalences"]:
        pair = sorted(
            (
                equivalence["left_content_version_id"],
                equivalence["right_content_version_id"],
            )
        )
        equivalence["left_content_version_id"], equivalence[
            "right_content_version_id"
        ] = pair
    for relationship in payload["relationships"]:
        if relationship["relationship_type"] not in SYMMETRIC_RELATIONSHIPS:
            continue
        source = (relationship["source_type"], relationship["source_id"])
        target = (relationship["target_type"], relationship["target_id"])
        if target < source:
            relationship["source_type"], relationship["target_type"] = (
                relationship["target_type"],
                relationship["source_type"],
            )
            relationship["source_id"], relationship["target_id"] = (
                relationship["target_id"],
                relationship["source_id"],
            )
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
