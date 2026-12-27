from dataclasses import replace

import pytest

from lexshift.sec_manifest import SecManifest, manifest_to_json, validate_sec_manifest
from lexshift.sec_schema import (
    MAX_JSON_NESTING,
    AgreementContentVersion,
    AgreementFamily,
    AgreementParty,
    ContentEquivalence,
    ContentEquivalenceKind,
    DecisionBasis,
    EntityRelationship,
    ExhibitOccurrence,
    FailureCategory,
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
    canonical_utc_timestamp,
    json_nesting_exceeds_limit,
    parse_utc_timestamp,
    validate_content_version,
    validate_exhibit_occurrence,
    validate_relationship,
    validate_request_observation,
    validate_screening_record,
)

SOURCE_URL = "https://example.test/exhibit"


def valid_request(
    observation_id: str = "req-1",
    request_series_id: str = "series-1",
    attempt_number: int = 1,
    outcome: RequestOutcome = RequestOutcome.SUCCEEDED,
    failure_category: FailureCategory | None = None,
    retrieved_at: str = "2025-01-02T03:04:05Z",
    requested_url: str = SOURCE_URL,
    http_status: int | None = None,
) -> RequestObservation:
    if http_status is None and outcome == RequestOutcome.SUCCEEDED:
        http_status = 200
    return RequestObservation(
        observation_id=observation_id,
        request_series_id=request_series_id,
        requested_url=requested_url,
        retrieved_at=retrieved_at,
        attempt_number=attempt_number,
        outcome=outcome,
        http_status=http_status,
        failure_category=failure_category,
        parser_version="parser-1",
        schema_version="sec-schema-1",
        configuration_id="test-config",
    )


def valid_manifest() -> SecManifest:
    return SecManifest(
        schema_version="sec-manifest-1",
        issuers=(ResearchIssuer("issuer-A", "0000123456", "Synthetic Corp"),),
        registrants=(
            FilingRegistrant("registrant-A", "0000123456"),
            FilingRegistrant("registrant-B", "0000654321"),
        ),
        submitting_entities=(SubmittingEntity("agent-A", "0000999999"),),
        filings=(
            Filing(
                accession_number="0000999999-25-000001",
                filing_date="2025-01-02",
                form_type="8-K",
                issuer_ids=("issuer-A",),
                registrant_ids=("registrant-A", "registrant-B"),
                submitting_entity_id="agent-A",
                accession_prefix_cik="0000999999",
                provenance_ids=("req-1",),
            ),
        ),
        exhibits=(
            ExhibitOccurrence(
                "exhibit-1",
                "0000999999-25-000001",
                "3",
                "contract.html",
                "Synthetic services agreement",
                SOURCE_URL,
                "https://example.test/index",
                "EX-10.1",
                RetrievalState.CONTENT_RETRIEVED,
                ("req-1",),
                "version-A",
            ),
        ),
        parties=(
            AgreementParty("party-A", "Issuer A", "issuer-A"),
            AgreementParty("party-B", "Counterparty B"),
        ),
        agreement_families=(AgreementFamily("family-A", ("party-A", "party-B")),),
        content_versions=(
            AgreementContentVersion("version-A", "a" * 64, "b" * 64),
            AgreementContentVersion("version-B", "a" * 64, "b" * 64),
        ),
        request_observations=(valid_request(),),
    )


def screening_record(
    record_id: str,
    decision: ScreeningDecision,
    reviewed_at: str,
    *,
    evidence: tuple[str, ...] = (SOURCE_URL,),
) -> ScreeningRecord:
    return ScreeningRecord(
        record_id,
        "exhibit_occurrence",
        "exhibit-1",
        decision,
        DecisionBasis.ELIGIBILITY_REVIEW,
        reviewed_at,
        "reviewer-1",
        "Synthetic review rationale",
        tuple(
            item if item.startswith(("url:", "request:", "record:")) else f"url:{item}"
            for item in evidence
        ),
    )


def test_leading_zero_ciks_accessions_and_entity_roles_are_preserved() -> None:
    manifest = valid_manifest()
    assert manifest.issuers[0].issuer_cik == "0000123456"
    assert manifest.filings[0].accession_number == "0000999999-25-000001"
    assert manifest.filings[0].accession_prefix_cik != manifest.issuers[0].issuer_cik
    assert manifest.filings[0].submitting_entity_id == "agent-A"
    assert manifest.filings[0].issuer_ids == ("issuer-A",)
    assert len(manifest.filings[0].registrant_ids) == 2
    assert len(manifest.agreement_families[0].party_ids) == 2
    assert validate_sec_manifest(manifest) == []


def test_ciks_must_be_strings_not_integers() -> None:
    errors = validate_sec_manifest(
        replace(
            valid_manifest(),
            issuers=(ResearchIssuer("issuer-A", 123),),  # type: ignore[arg-type]
        )
    )
    assert any("issuer_cik must be a digit string" in error for error in errors)


def test_repeated_exhibit_rows_are_preserved_as_distinct_occurrences() -> None:
    manifest = valid_manifest()
    duplicate = replace(manifest.exhibits[0], occurrence_id="exhibit-2")
    updated = replace(manifest, exhibits=(manifest.exhibits[0], duplicate))
    assert validate_sec_manifest(updated) == []


def test_duplicate_occurrence_ids_are_rejected() -> None:
    manifest = valid_manifest()
    updated = replace(manifest, exhibits=(manifest.exhibits[0], manifest.exhibits[0]))
    assert any("Duplicate exhibit ID" in error for error in validate_sec_manifest(updated))


def test_missing_exhibit_metadata_is_reported() -> None:
    occurrence = ExhibitOccurrence(
        "exhibit-1",
        "0000999999-25-000001",
        None,
        None,
        None,
        None,
        None,
        None,
        RetrievalState.NOT_REQUESTED,
    )
    errors = validate_exhibit_occurrence(occurrence)
    for field in ("index_row_sequence", "filename", "source_url", "source_index_url"):
        assert any(field in error for error in errors)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com\x00bad",
        "https://example.com/path\nbad",
        "https://example.com/path\rbad",
        "https://example.com/\x7f",
        "https://example.com/\x85",
        "https://example.com/\x9f",
        "ftp://example.com/index.json",
        "https://",
        "not a URL",
    ],
)
@pytest.mark.parametrize("field_name", ["source_url", "source_index_url"])
def test_exhibit_validator_rejects_control_or_invalid_http_urls(
    url: str,
    field_name: str,
) -> None:
    occurrence = replace(valid_manifest().exhibits[0], **{field_name: url})

    errors = validate_exhibit_occurrence(occurrence)

    assert any(field_name in error for error in errors)


@pytest.mark.parametrize(
    "url",
    ["http://example.com/exhibit", "https://example.com/exhibit"],
)
def test_exhibit_validator_accepts_valid_http_and_https_urls(url: str) -> None:
    occurrence = replace(
        valid_manifest().exhibits[0],
        source_url=url,
        source_index_url=url,
    )

    assert validate_exhibit_occurrence(occurrence) == []


def test_missing_manifest_provenance_and_invalid_calendar_date_are_reported() -> None:
    filing = Filing(
        "0000999999-25-000001",
        "2025-02-30",
        "8-K",
        issuer_ids=("issuer-A",),
        registrant_ids=("registrant-A",),
    )
    manifest = replace(valid_manifest(), filings=(filing,), exhibits=(
        replace(valid_manifest().exhibits[0], provenance_ids=()),
    ))
    errors = validate_sec_manifest(manifest)
    assert any("valid calendar date" in error for error in errors)
    assert any("Filing 0000999999-25-000001 requires provenance_ids" in error
               for error in errors)
    assert any("Exhibit occurrence exhibit-1 requires provenance_ids" in error
               for error in errors)


def test_hash_equality_does_not_establish_family_identity() -> None:
    manifest = valid_manifest()
    assert manifest.content_versions[0].source_byte_sha256 == (
        manifest.content_versions[1].source_byte_sha256
    )
    assert not manifest.relationships
    assert validate_sec_manifest(manifest) == []


def test_hash_case_is_normalized_and_malformed_types_are_safe() -> None:
    uppercase = AgreementContentVersion("version-X", "A" * 64, "B" * 64)
    lowercase = AgreementContentVersion("version-Y", "a" * 64, "b" * 64)
    assert uppercase.source_byte_sha256 == lowercase.source_byte_sha256
    assert uppercase.normalized_text_sha256 == lowercase.normalized_text_sha256
    assert validate_content_version(
        AgreementContentVersion("version-Z", [], object())  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    "digest",
    ["g" * 64, "f" * 63, "a" * 65, 123],
)
def test_invalid_hashes_are_rejected(digest: object) -> None:
    version = AgreementContentVersion("version-X", digest)  # type: ignore[arg-type]
    assert any("source_byte_sha256" in error for error in validate_content_version(version))


def test_content_equivalence_is_not_a_family_relationship() -> None:
    manifest = valid_manifest()
    equivalence = ContentEquivalence(
        "equiv-1",
        "version-A",
        "version-B",
        ContentEquivalenceKind.SOURCE_BYTE_EXACT,
    )
    updated = replace(manifest, content_equivalences=(equivalence,))
    assert validate_sec_manifest(updated) == []
    assert not updated.relationships


def relationship(
    relationship_id: str,
    source_type: str,
    source_id: str,
    target_type: str,
    target_id: str,
    relationship_type: str = "member_of_family",
    status: RelationshipStatus = RelationshipStatus.CANDIDATE,
) -> EntityRelationship:
    final = status in {
        RelationshipStatus.ADJUDICATED,
        RelationshipStatus.REJECTED,
    }
    return EntityRelationship(
        relationship_id,
        source_type,
        source_id,
        target_type,
        target_id,
        relationship_type,
        status,
        "synthetic adjudication evidence" if final else None,
        "reviewer-1" if final else None,
    )


def test_relationship_self_links_are_rejected() -> None:
    item = relationship(
        "rel-1",
        "content_version",
        "version-A",
        "content_version",
        "version-A",
        "same_family_as",
    )
    assert any("self-referential" in error for error in validate_relationship(item))


def test_relationship_allowlist_checks_endpoint_types() -> None:
    item = relationship(
        "rel-1", "research_issuer", "issuer-A", "agreement_family", "family-A"
    )
    assert any("not allowed" in error for error in validate_relationship(item))


def test_allowed_relationship_endpoint_pairs_validate() -> None:
    manifest = valid_manifest()
    second_family = AgreementFamily("family-B", ("party-A",))
    manifest = replace(manifest, agreement_families=(*manifest.agreement_families, second_family))
    links = (
        relationship(
            "r1", "exhibit_occurrence", "exhibit-1", "content_version", "version-A",
            "occurrence_of_version",
        ),
        relationship(
            "r2", "content_version", "version-A", "agreement_family", "family-A",
        ),
        relationship(
            "r3", "exhibit_occurrence", "exhibit-1", "agreement_family", "family-A",
        ),
        relationship(
            "r4", "content_version", "version-A", "content_version", "version-B",
            "same_family_as",
        ),
        relationship(
            "r5", "content_version", "version-A", "content_version", "version-B",
            "amends",
        ),
        relationship(
            "r6", "content_version", "version-A", "content_version", "version-B",
            "supersedes",
        ),
        relationship(
            "r7", "agreement_family", "family-A", "agreement_family", "family-B",
            "related_transaction",
        ),
    )
    assert validate_sec_manifest(replace(manifest, relationships=links)) == []


@pytest.mark.parametrize(
    ("source_type", "source_id", "target_type", "target_id", "relation_type"),
    [
        ("exhibit_occurrence", "exhibit-1", "content_version", "version-A",
         "occurrence_of_version"),
        ("content_version", "version-A", "agreement_family", "family-A",
         "member_of_family"),
        ("exhibit_occurrence", "exhibit-1", "agreement_family", "family-A",
         "member_of_family"),
        ("content_version", "version-A", "content_version", "version-B",
         "same_family_as"),
        ("content_version", "version-A", "content_version", "version-B", "amends"),
        ("content_version", "version-A", "content_version", "version-B", "supersedes"),
        ("agreement_family", "family-A", "agreement_family", "family-B",
         "related_transaction"),
    ],
)
def test_relationship_foreign_keys_for_each_relationship_type(
    source_type: str,
    source_id: str,
    target_type: str,
    target_id: str,
    relation_type: str,
) -> None:
    manifest = valid_manifest()
    if "family-B" in {source_id, target_id}:
        manifest = replace(
            manifest,
            agreement_families=(
                *manifest.agreement_families,
                AgreementFamily("family-B", ("party-A",)),
            ),
        )
    bad_source = relationship(
        "rel-source-fk", source_type, "dangling-source", target_type, target_id,
        relation_type,
    )
    bad_target = relationship(
        "rel-target-fk", source_type, source_id, target_type, "dangling-target",
        relation_type,
    )
    errors = validate_sec_manifest(
        replace(manifest, relationships=(bad_source, bad_target))
    )
    assert any("dangling-source" in error for error in errors)
    assert any("dangling-target" in error for error in errors)


def test_relationship_duplicate_and_reversed_symmetric_links_are_rejected() -> None:
    forward = relationship(
        "rel-1", "content_version", "version-A", "content_version", "version-B",
        "same_family_as",
    )
    reverse = replace(
        forward,
        relationship_id="rel-2",
        source_id="version-B",
        target_id="version-A",
    )
    errors = validate_sec_manifest(
        replace(valid_manifest(), relationships=(forward, reverse))
    )
    assert any("Duplicate relationship record" in error for error in errors)


def test_candidate_and_adjudicated_relationships_remain_distinct() -> None:
    candidate = relationship(
        "rel-candidate",
        "content_version",
        "version-A",
        "agreement_family",
        "family-A",
    )
    adjudicated = relationship(
        "rel-adjudicated",
        "content_version",
        "version-A",
        "agreement_family",
        "family-A",
        status=RelationshipStatus.ADJUDICATED,
    )
    assert validate_sec_manifest(
        replace(valid_manifest(), relationships=(candidate, adjudicated))
    ) == []


def test_contradictory_adjudicated_and_rejected_relationships_are_rejected() -> None:
    adjudicated = relationship(
        "rel-yes",
        "content_version",
        "version-A",
        "agreement_family",
        "family-A",
        status=RelationshipStatus.ADJUDICATED,
    )
    rejected = relationship(
        "rel-no",
        "content_version",
        "version-A",
        "agreement_family",
        "family-A",
        status=RelationshipStatus.REJECTED,
    )
    errors = validate_sec_manifest(
        replace(valid_manifest(), relationships=(adjudicated, rejected))
    )
    assert any("Contradictory adjudications" in error for error in errors)


def test_conflicting_family_assignments_and_amendment_cycles_are_rejected() -> None:
    manifest = valid_manifest()
    second_family = AgreementFamily("family-B", ("party-A",))
    first = relationship(
        "r1", "content_version", "version-A", "agreement_family", "family-A",
        status=RelationshipStatus.ADJUDICATED,
    )
    second = relationship(
        "r2", "content_version", "version-A", "agreement_family", "family-B",
        status=RelationshipStatus.ADJUDICATED,
    )
    cycle = (
        relationship(
            "r3", "content_version", "version-A", "content_version", "version-B",
            "amends", RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "r4", "content_version", "version-B", "content_version", "version-A",
            "amends", RelationshipStatus.ADJUDICATED,
        ),
    )
    updated = replace(
        manifest,
        agreement_families=(*manifest.agreement_families, second_family),
        relationships=(first, second, *cycle),
    )
    errors = validate_sec_manifest(updated)
    assert any("conflicting adjudicated family links" in error for error in errors)
    assert any("contain a cycle" in error for error in errors)

    supersedes_cycle = (
        relationship(
            "s1", "content_version", "version-A", "content_version",
            "version-B", "supersedes", RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "s2", "content_version", "version-B", "content_version",
            "version-A", "supersedes", RelationshipStatus.ADJUDICATED,
        ),
    )
    errors = validate_sec_manifest(
        replace(manifest, relationships=supersedes_cycle)
    )
    assert any("Adjudicated supersedes relationships contain a cycle" in error
               for error in errors)


def test_cycles_in_family_relations_are_not_mistaken_for_legal_order_cycles() -> None:
    manifest = valid_manifest()
    family_c = AgreementFamily("family-C", ("party-B",))
    version_c = AgreementContentVersion("version-C", "c" * 64, "d" * 64)
    families = (*manifest.agreement_families, AgreementFamily("family-B"), family_c)
    versions = (*manifest.content_versions, version_c)
    relations = (
        relationship(
            "same-ab", "content_version", "version-A", "content_version",
            "version-B", "same_family_as", RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "same-bc", "content_version", "version-B", "content_version",
            "version-C", "same_family_as", RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "same-ca", "content_version", "version-C", "content_version",
            "version-A", "same_family_as", RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "txn-ab", "agreement_family", "family-A", "agreement_family",
            "family-B", "related_transaction", RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "txn-bc", "agreement_family", "family-B", "agreement_family",
            "family-C", "related_transaction", RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "txn-ca", "agreement_family", "family-C", "agreement_family",
            "family-A", "related_transaction", RelationshipStatus.ADJUDICATED,
        ),
    )
    assert validate_sec_manifest(
        replace(
            manifest,
            agreement_families=families,
            content_versions=versions,
            relationships=relations,
        )
    ) == []

def test_adjudicated_family_assignments_propagate_across_occurrence_version_links() -> None:
    manifest = valid_manifest()
    family_b = AgreementFamily("family-B", ("party-A",))
    occurrence_family = relationship(
        "occ-family", "exhibit_occurrence", "exhibit-1", "agreement_family",
        "family-A", status=RelationshipStatus.ADJUDICATED,
    )
    occurrence_version = relationship(
        "occ-version", "exhibit_occurrence", "exhibit-1", "content_version",
        "version-A", "occurrence_of_version", RelationshipStatus.ADJUDICATED,
    )
    version_family_b = relationship(
        "version-family", "content_version", "version-A", "agreement_family",
        "family-B", status=RelationshipStatus.ADJUDICATED,
    )
    contradictory = replace(
        manifest,
        agreement_families=(*manifest.agreement_families, family_b),
        relationships=(occurrence_family, occurrence_version, version_family_b),
    )
    assert any(
        "conflicting family assignments" in error
        for error in validate_sec_manifest(contradictory)
    )


def test_family_consistency_traverses_same_family_paths_but_ignores_candidates() -> None:
    manifest = valid_manifest()
    family_b = AgreementFamily("family-B", ("party-A",))
    same_family = relationship(
        "same", "content_version", "version-A", "content_version",
        "version-B", "same_family_as", RelationshipStatus.ADJUDICATED,
    )
    occurrence_version = relationship(
        "occ-version", "exhibit_occurrence", "exhibit-1", "content_version",
        "version-B", "occurrence_of_version", RelationshipStatus.ADJUDICATED,
    )
    occurrence_family = relationship(
        "occ-family", "exhibit_occurrence", "exhibit-1", "agreement_family",
        "family-A", status=RelationshipStatus.ADJUDICATED,
    )
    version_family = relationship(
        "version-family", "content_version", "version-A", "agreement_family",
        "family-B", status=RelationshipStatus.ADJUDICATED,
    )
    errors = validate_sec_manifest(
        replace(
            manifest,
            agreement_families=(*manifest.agreement_families, family_b),
            relationships=(same_family, occurrence_version, occurrence_family, version_family),
        )
    )
    assert any("conflicting family assignments" in error for error in errors)

    candidate_link = replace(
        occurrence_version,
        status=RelationshipStatus.CANDIDATE,
        adjudicator_id=None,
        evidence=None,
    )
    assert validate_sec_manifest(
        replace(
            manifest,
            agreement_families=(*manifest.agreement_families, family_b),
            relationships=(occurrence_family, candidate_link, version_family),
        )
    ) == []


def test_transitive_same_family_implication_conflicts_with_rejected_pair() -> None:
    manifest = valid_manifest()
    versions = (
        *manifest.content_versions,
        AgreementContentVersion("version-C", "c" * 64, "d" * 64),
    )
    chain = (
        relationship(
            "a-b", "content_version", "version-A", "content_version",
            "version-B", "same_family_as", RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "b-c", "content_version", "version-B", "content_version",
            "version-C", "same_family_as", RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "a-c-rejected", "content_version", "version-A", "content_version",
            "version-C", "same_family_as", RelationshipStatus.REJECTED,
        ),
    )
    errors = validate_sec_manifest(
        replace(manifest, content_versions=versions, relationships=chain)
    )
    assert any("Rejected same_family_as relationship contradicts" in error
               for error in errors)


def test_rejected_occurrence_family_link_conflicts_with_version_family_implication() -> None:
    occurrence_version = relationship(
        "occ-version", "exhibit_occurrence", "exhibit-1", "content_version",
        "version-A", "occurrence_of_version", RelationshipStatus.ADJUDICATED,
    )
    version_family = relationship(
        "version-family", "content_version", "version-A", "agreement_family",
        "family-A", status=RelationshipStatus.ADJUDICATED,
    )
    rejected_occurrence_family = relationship(
        "occ-family-no", "exhibit_occurrence", "exhibit-1",
        "agreement_family", "family-A", status=RelationshipStatus.REJECTED,
    )
    errors = validate_sec_manifest(
        replace(
            valid_manifest(),
            relationships=(
                occurrence_version,
                version_family,
                rejected_occurrence_family,
            ),
        )
    )
    assert any("Rejected member_of_family relationship contradicts" in error
               for error in errors)


def test_unresolved_identity_chain_does_not_conflict_with_rejected_pair() -> None:
    manifest = valid_manifest()
    versions = (
        *manifest.content_versions,
        AgreementContentVersion("version-C", "c" * 64, "d" * 64),
    )
    unresolved_chain = (
        relationship(
            "a-b", "content_version", "version-A", "content_version",
            "version-B", "same_family_as",
        ),
        relationship(
            "b-c", "content_version", "version-B", "content_version",
            "version-C", "same_family_as", RelationshipStatus.UNRESOLVED,
        ),
        relationship(
            "a-c-no", "content_version", "version-A", "content_version",
            "version-C", "same_family_as", RelationshipStatus.REJECTED,
        ),
    )
    assert validate_sec_manifest(
        replace(manifest, content_versions=versions, relationships=unresolved_chain)
    ) == []


def test_multiple_occurrences_can_share_one_adjudicated_content_version_and_family() -> None:
    manifest = valid_manifest()
    second_occurrence = replace(manifest.exhibits[0], occurrence_id="exhibit-2")
    relations = (
        relationship(
            "o1-v", "exhibit_occurrence", "exhibit-1", "content_version",
            "version-A", "occurrence_of_version", RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "o2-v", "exhibit_occurrence", "exhibit-2", "content_version",
            "version-A", "occurrence_of_version", RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "o1-f", "exhibit_occurrence", "exhibit-1", "agreement_family",
            "family-A", status=RelationshipStatus.ADJUDICATED,
        ),
        relationship(
            "version-f", "content_version", "version-A", "agreement_family",
            "family-A", status=RelationshipStatus.ADJUDICATED,
        ),
    )
    errors = validate_sec_manifest(
        replace(
            manifest,
            exhibits=(*manifest.exhibits, second_occurrence),
            relationships=relations,
        )
    )
    assert not any("conflicting family assignments" in error for error in errors)


@pytest.mark.parametrize(
    "status",
    [RelationshipStatus.ADJUDICATED, RelationshipStatus.REJECTED],
)
def test_direct_occurrence_version_field_cannot_contradict_final_link(
    status: RelationshipStatus,
) -> None:
    target_version = (
        "version-A" if status == RelationshipStatus.REJECTED else "version-B"
    )
    link = relationship(
        "rel-version",
        "exhibit_occurrence",
        "exhibit-1",
        "content_version",
        target_version,
        "occurrence_of_version",
        status,
    )
    errors = validate_sec_manifest(
        replace(valid_manifest(), relationships=(link,))
    )
    assert any("conflicts with its" in error for error in errors)


def test_content_equivalence_rejects_self_and_duplicate_reversed_pairs() -> None:
    self_link = ContentEquivalence(
        "self", "version-A", "version-A", ContentEquivalenceKind.SOURCE_BYTE_EXACT
    )
    assert any("distinct records" in error for error in validate_sec_manifest(
        replace(valid_manifest(), content_equivalences=(self_link,))
    ))
    first = ContentEquivalence(
        "eq-1", "version-A", "version-B", ContentEquivalenceKind.SOURCE_BYTE_EXACT
    )
    reverse = replace(first, equivalence_id="eq-2", left_content_version_id="version-B",
                      right_content_version_id="version-A")
    assert any("Duplicate content-equivalence" in error for error in validate_sec_manifest(
        replace(valid_manifest(), content_equivalences=(first, reverse))
    ))


def test_timestamp_parsing_normalizes_fractional_seconds_and_offsets() -> None:
    offset = "2025-01-02T05:04:05.123456+02:00"
    canonical = "2025-01-02T03:04:05.123456Z"
    assert canonical_utc_timestamp(offset) == canonical
    assert parse_utc_timestamp(offset) == parse_utc_timestamp(canonical)
    assert parse_utc_timestamp("2025-01-02T03:04:05") is None


def test_timestamp_precision_is_limited_to_six_fractional_digits() -> None:
    six_digits = "2025-01-02T03:04:05.123456Z"
    seven_digits = "2025-01-02T03:04:05.1234567Z"
    seven_digits_with_offset = "2025-01-02T05:04:05.1234567+02:00"
    assert parse_utc_timestamp(six_digits) is not None
    assert canonical_utc_timestamp(six_digits) == six_digits
    assert parse_utc_timestamp(seven_digits) is None
    assert canonical_utc_timestamp(seven_digits) == seven_digits
    assert parse_utc_timestamp(seven_digits_with_offset) is None


def test_timestamps_differing_only_beyond_microseconds_are_not_collapsed() -> None:
    first = "2025-01-02T03:04:05.1234561Z"
    second = "2025-01-02T03:04:05.1234569Z"
    assert parse_utc_timestamp(first) is None
    assert parse_utc_timestamp(second) is None
    assert canonical_utc_timestamp(first) != canonical_utc_timestamp(second)


def test_request_observations_normalize_timestamp_for_serialization() -> None:
    left = valid_request(retrieved_at="2025-01-02T05:04:05.5+02:00")
    right = valid_request(retrieved_at="2025-01-02T03:04:05.500000Z")
    assert left.retrieved_at == right.retrieved_at
    assert manifest_to_json(replace(valid_manifest(), request_observations=(left,))) == (
        manifest_to_json(replace(valid_manifest(), request_observations=(right,)))
    )


def test_duplicate_status_instants_and_invalid_transition_are_rejected() -> None:
    unresolved_time = "2025-01-02T00:00:00Z"
    final_time = "2025-01-01T22:30:00-01:00"
    unresolved = screening_record(
        "review-unresolved", ScreeningDecision.UNRESOLVED, unresolved_time
    )
    included = screening_record("review-included", ScreeningDecision.INCLUDED, final_time)
    statuses = (
        StatusObservation(
            "status-unresolved", "exhibit_occurrence", "exhibit-1",
            StageStatus.HUMAN_SCREENING_UNRESOLVED, unresolved_time,
            screening_record_id=unresolved.screening_record_id,
        ),
        StatusObservation(
            "status-included", "exhibit_occurrence", "exhibit-1",
            StageStatus.HUMAN_CONFIRMED_INCLUSION, final_time,
            screening_record_id=included.screening_record_id,
        ),
    )
    errors = validate_sec_manifest(
        replace(valid_manifest(), status_observations=statuses,
                screening_records=(unresolved, included))
    )
    assert any("must follow human_screening_unresolved" in error for error in errors)

    same_instant = (
        replace(statuses[0], observed_at="2025-01-02T02:00:00+02:00"),
        replace(statuses[0], observation_id="status-duplicate",
                observed_at="2025-01-02T00:00:00Z"),
    )
    errors = validate_sec_manifest(
        replace(valid_manifest(), status_observations=same_instant,
                screening_records=(unresolved,))
    )
    assert any("Duplicate status timestamp instant" in error for error in errors)


def test_retry_series_allow_independent_runs_and_identical_attempt_times() -> None:
    attempts = (
        valid_request("a1", "series-A", 1),
        valid_request("a2", "series-A", 2),
        valid_request("b1", "series-B", 1),
    )
    assert validate_sec_manifest(
        SecManifest(schema_version="sec-manifest-1", request_observations=attempts)
    ) == []


def test_retry_attempt_numbers_and_chronology_are_validated() -> None:
    duplicate_number = (
        valid_request("r1", "series-A", 1),
        valid_request("r2", "series-A", 1),
    )
    errors = validate_sec_manifest(
        SecManifest(schema_version="v1", request_observations=duplicate_number)
    )
    assert any("duplicate attempt numbers" in error for error in errors)

    backwards = (
        valid_request("r1", "series-A", 1, retrieved_at="2025-01-03T00:00:00Z"),
        valid_request("r2", "series-A", 2, retrieved_at="2025-01-02T00:00:00Z"),
    )
    errors = validate_sec_manifest(
        SecManifest(schema_version="v1", request_observations=backwards)
    )
    assert any("must not move backward" in error for error in errors)


def test_retry_series_rejects_gaps_and_configuration_changes() -> None:
    gap = (
        valid_request("r1", "series-A", 1),
        valid_request("r3", "series-A", 3),
    )
    errors = validate_sec_manifest(
        SecManifest(schema_version="v1", request_observations=gap)
    )
    assert any("contiguous from 1" in error for error in errors)

    changed = (
        valid_request("r1", "series-A", 1),
        replace(
            valid_request("r2", "series-A", 2),
            configuration_id="different-config",
        ),
    )
    errors = validate_sec_manifest(
        SecManifest(schema_version="v1", request_observations=changed)
    )
    assert any("one URL and configuration" in error for error in errors)


@pytest.mark.parametrize(
    ("outcome", "http_status", "failure_category", "valid"),
    [
        (RequestOutcome.SUCCEEDED, 200, None, True),
        (RequestOutcome.SUCCEEDED, 302, None, False),
        (RequestOutcome.FAILED, None, FailureCategory.SOURCE_ACCESS_FAILURE, True),
        (RequestOutcome.FAILED, 404, FailureCategory.SOURCE_ACCESS_FAILURE, True),
        (RequestOutcome.FAILED, 200, FailureCategory.SOURCE_ACCESS_FAILURE, False),
        (RequestOutcome.FAILED, 404, None, False),
    ],
)
def test_request_outcome_http_status_combinations(
    outcome: RequestOutcome,
    http_status: int | None,
    failure_category: FailureCategory | None,
    valid: bool,
) -> None:
    observation = valid_request(
        outcome=outcome,
        http_status=http_status,
        failure_category=failure_category,
    )
    assert (validate_request_observation(observation) == []) is valid


def test_failed_request_retry_is_grouped_by_series_not_url() -> None:
    failed = valid_request(
        "req-failed",
        "retrieval-run-1",
        1,
        RequestOutcome.FAILED,
        FailureCategory.SOURCE_ACCESS_FAILURE,
        http_status=None,
    )
    success = valid_request(
        "req-success",
        "retrieval-run-1",
        2,
        retrieved_at="2025-01-02T03:04:05Z",
    )
    independent = valid_request("req-independent", "retrieval-run-2", 1)
    manifest = SecManifest(
        schema_version="v1",
        request_observations=(failed, success, independent),
    )
    assert validate_sec_manifest(manifest) == []


@pytest.mark.parametrize(
    ("state", "request_observation", "content_version_id", "expected_error"),
    [
        (RetrievalState.NOT_REQUESTED, valid_request(), None, "not_requested"),
        (RetrievalState.RETRIEVAL_FAILED,
         valid_request(outcome=RequestOutcome.FAILED,
                       failure_category=FailureCategory.SOURCE_ACCESS_FAILURE),
         None, None),
        (RetrievalState.RESPONSE_RECEIVED, valid_request(), None, None),
        (RetrievalState.CONTENT_RETRIEVED, valid_request(), "version-A", None),
        (RetrievalState.UNRESOLVED, valid_request(), None, "successful source response"),
        (RetrievalState.UNRESOLVED,
         valid_request(outcome=RequestOutcome.FAILED,
                       failure_category=FailureCategory.SOURCE_ACCESS_FAILURE),
         None, "failed source retrieval"),
    ],
)
def test_retrieval_state_consistency(
    state: RetrievalState,
    request_observation: RequestObservation,
    content_version_id: str | None,
    expected_error: str | None,
) -> None:
    manifest = valid_manifest()
    exhibit = replace(
        manifest.exhibits[0],
        retrieval_state=state,
        provenance_ids=(request_observation.observation_id,),
        content_version_id=content_version_id,
    )
    updated = replace(
        manifest, exhibits=(exhibit,), request_observations=(request_observation,)
    )
    errors = validate_sec_manifest(updated)
    if expected_error is None:
        assert not any("not_requested" in error or "requires" in error for error in errors)
    else:
        assert any(expected_error in error for error in errors)


def test_source_unavailable_requires_explicit_evidence_not_only_failure() -> None:
    manifest = valid_manifest()
    failed = valid_request(
        outcome=RequestOutcome.FAILED,
        failure_category=FailureCategory.SOURCE_ACCESS_FAILURE,
        http_status=None,
    )
    exhibit = replace(
        manifest.exhibits[0],
        retrieval_state=RetrievalState.SOURCE_UNAVAILABLE,
        provenance_ids=("req-1",),
        content_version_id=None,
    )
    status = StatusObservation(
        "unavailable",
        "exhibit_occurrence",
        "exhibit-1",
        StageStatus.SOURCE_UNAVAILABLE,
        "2025-01-03T00:00:00Z",
        evidence_references=("req-1",),
    )
    invalid = replace(
        manifest,
        exhibits=(exhibit,),
        request_observations=(failed,),
    )
    assert any("explicit evidence-backed status" in error
               for error in validate_sec_manifest(invalid))
    valid = replace(invalid, status_observations=(status,))
    assert not any("source_unavailable requires" in error
                   for error in validate_sec_manifest(valid))


def test_technical_inability_is_not_an_exclusion_and_final_review_needs_source() -> None:
    record = screening_record(
        "review",
        ScreeningDecision.EXCLUDED,
        "2025-01-03T00:00:00Z",
    )
    technical = replace(
        record,
        decision_basis=DecisionBasis.TECHNICAL_INABILITY_TO_ASSESS,
    )
    assert any("technical inability" in error for error in validate_screening_record(technical))

    no_evidence = replace(record, evidence_references=("exhibit-1",))
    errors = validate_sec_manifest(
        replace(valid_manifest(), screening_records=(no_evidence,))
    )
    assert any("declared external URL or linked internal source reference" in error
               for error in errors)

    failed_only = replace(record, evidence_references=("request:req-1",))
    failed_request = valid_request(
        outcome=RequestOutcome.FAILED,
        failure_category=FailureCategory.SOURCE_ACCESS_FAILURE,
        http_status=None,
    )
    errors = validate_sec_manifest(
        replace(
            valid_manifest(),
            screening_records=(failed_only,),
            request_observations=(failed_request,),
        )
    )
    assert any("declared external URL or linked internal source reference" in error
               for error in errors)


def test_screening_internal_evidence_is_typed_and_bound_to_screened_entity() -> None:
    manifest = valid_manifest()
    valid_linked = screening_record(
        "review-linked",
        ScreeningDecision.EXCLUDED,
        "2025-01-03T00:00:00Z",
        evidence=("record:exhibit_occurrence:exhibit-1",),
    )
    assert validate_sec_manifest(
        replace(manifest, screening_records=(valid_linked,))
    ) == []

    content_version_evidence = replace(
        valid_linked,
        evidence_references=("record:content_version:version-A",),
    )
    assert validate_sec_manifest(
        replace(manifest, screening_records=(content_version_evidence,))
    ) == []

    dangling = replace(
        valid_linked,
        evidence_references=("record:filing:missing-accession",),
    )
    errors = validate_sec_manifest(
        replace(manifest, screening_records=(dangling,))
    )
    assert any("unknown internal record" in error for error in errors)

    other_exhibit = replace(
        manifest.exhibits[0],
        occurrence_id="exhibit-2",
        index_row_sequence="4",
        filename="other.html",
        content_version_id="version-B",
    )
    other_exhibit_evidence = replace(
        valid_linked,
        evidence_references=("record:exhibit_occurrence:exhibit-2",),
    )
    errors = validate_sec_manifest(
        replace(
            manifest,
            exhibits=(*manifest.exhibits, other_exhibit),
            screening_records=(other_exhibit_evidence,),
        )
    )
    assert any("internal evidence type or target link is not allowed" in error
               for error in errors)

    filing_evidence = replace(
        valid_linked,
        evidence_references=(
            f"record:filing:{manifest.filings[0].accession_number}",
        ),
    )
    issuer_evidence = replace(
        valid_linked,
        evidence_references=("record:research_issuer:issuer-A",),
    )
    for rejected_evidence in (filing_evidence, issuer_evidence):
        errors = validate_sec_manifest(
            replace(manifest, screening_records=(rejected_evidence,))
        )
        assert any(
            "internal evidence type or target link is not allowed" in error
            for error in errors
        )

    unassigned_version = replace(
        valid_linked,
        evidence_references=("record:content_version:version-B",),
    )
    errors = validate_sec_manifest(
        replace(manifest, screening_records=(unassigned_version,))
    )
    assert any("internal evidence type or target link is not allowed" in error
               for error in errors)


def test_screening_request_evidence_must_exist_be_successful_and_be_bound() -> None:
    manifest = valid_manifest()
    linked_request = screening_record(
        "review-request",
        ScreeningDecision.INCLUDED,
        "2025-01-03T00:00:00Z",
        evidence=("request:req-1",),
    )
    assert validate_sec_manifest(
        replace(manifest, screening_records=(linked_request,))
    ) == []

    dangling = replace(linked_request, evidence_references=("request:missing",))
    errors = validate_sec_manifest(
        replace(manifest, screening_records=(dangling,))
    )
    assert any("unknown request observation" in error for error in errors)

    unrelated = replace(
        linked_request,
        entity_id="version-A",
    )
    errors = validate_sec_manifest(
        replace(manifest, screening_records=(unrelated,))
    )
    assert any("request evidence is not linked" in error for error in errors)


def test_external_screening_urls_are_explicit_but_relevance_is_not_inferred() -> None:
    manifest = valid_manifest()
    unrelated_external = screening_record(
        "review-external",
        ScreeningDecision.EXCLUDED,
        "2025-01-03T00:00:00Z",
        evidence=("url:https://example.test/unrelated-material",),
    )
    assert validate_sec_manifest(
        replace(manifest, screening_records=(unrelated_external,))
    ) == []

    malformed = replace(
        unrelated_external,
        evidence_references=("url:not-a-valid-url",),
    )
    errors = validate_sec_manifest(
        replace(manifest, screening_records=(malformed,))
    )
    assert any("absolute HTTP(S) URL" in error for error in errors)


def test_final_review_can_use_independent_source_evidence_without_successful_retry() -> None:
    failed = valid_request(
        outcome=RequestOutcome.FAILED,
        failure_category=FailureCategory.SOURCE_ACCESS_FAILURE,
        http_status=None,
    )
    record = screening_record(
        "review-excluded",
        ScreeningDecision.EXCLUDED,
        "2025-01-03T00:00:00Z",
        evidence=("https://example.test/independent-review-material",),
    )
    unresolved = screening_record(
        "review-unresolved",
        ScreeningDecision.UNRESOLVED,
        "2025-01-02T00:00:00Z",
    )
    statuses = (
        StatusObservation(
            "status-unresolved", "exhibit_occurrence", "exhibit-1",
            StageStatus.HUMAN_SCREENING_UNRESOLVED, unresolved.reviewed_at,
            screening_record_id=unresolved.screening_record_id,
        ),
        StatusObservation(
            "status-excluded", "exhibit_occurrence", "exhibit-1",
            StageStatus.HUMAN_CONFIRMED_EXCLUSION, record.reviewed_at,
            screening_record_id=record.screening_record_id,
        ),
    )
    manifest = replace(
        valid_manifest(),
        exhibits=(
            replace(
                valid_manifest().exhibits[0],
                retrieval_state=RetrievalState.RETRIEVAL_FAILED,
                content_version_id=None,
            ),
        ),
        screening_records=(unresolved, record),
        status_observations=statuses,
        request_observations=(failed,),
    )
    errors = validate_sec_manifest(manifest)
    assert not any("Final screening record" in error for error in errors)
    assert not any("technical failures" in error for error in errors)


def test_foreign_keys_are_checked_for_each_entity_reference() -> None:
    manifest = valid_manifest()
    bad_filing = replace(
        manifest.filings[0],
        issuer_ids=("missing-issuer",),
        registrant_ids=("missing-registrant",),
        submitting_entity_id="missing-agent",
        provenance_ids=("missing-request",),
    )
    bad_exhibit = replace(
        manifest.exhibits[0],
        accession_number="missing-filing",
        provenance_ids=("missing-request",),
        content_version_id="missing-version",
    )
    bad_party = replace(manifest.parties[0], issuer_id="missing-issuer")
    bad_family = replace(manifest.agreement_families[0], party_ids=("missing-party",))
    bad_equivalence = ContentEquivalence(
        "bad-equivalence", "missing-left", "missing-right",
        ContentEquivalenceKind.SOURCE_BYTE_EXACT,
    )
    bad_status = StatusObservation(
        "bad-status", "exhibit_occurrence", "missing-exhibit",
        StageStatus.EXTRACTION_FAILURE, "2025-01-03T00:00:00Z",
        provenance_id="missing-request",
    )
    bad_screening = screening_record(
        "bad-screening", ScreeningDecision.UNRESOLVED, "2025-01-03T00:00:00Z",
        evidence=("missing-request",),
    )
    bad_screening = replace(bad_screening, entity_id="missing-exhibit")
    errors = validate_sec_manifest(
        replace(
            manifest,
            filings=(bad_filing,),
            exhibits=(bad_exhibit,),
            parties=(bad_party, *manifest.parties[1:]),
            agreement_families=(bad_family,),
            content_equivalences=(bad_equivalence,),
            status_observations=(bad_status,),
            screening_records=(bad_screening,),
        )
    )
    for missing in (
        "missing-issuer", "missing-registrant", "missing-agent", "missing-request",
        "missing-filing", "missing-version", "missing-party", "missing-left",
        "missing-right", "missing-exhibit",
    ):
        assert any(missing in error for error in errors), missing


def test_manifest_validation_reports_malformed_runtime_values_without_raising() -> None:
    manifest = SecManifest(
        schema_version="v1",
        issuers=(ResearchIssuer([], []),),  # type: ignore[arg-type]
        request_observations=(
            RequestObservation(
                observation_id=[],  # type: ignore[arg-type]
                request_series_id=[],
                requested_url=[],
                retrieved_at=[],
                attempt_number=[],
                outcome=[],
                http_status=[],
                failure_category=[],
                parser_version=[],
                schema_version=[],
                configuration_id=[],
            ),
        ),
        relationships=(
            EntityRelationship(
                "rel",
                [],
                "source",
                "agreement_family",
                [],
                "member_of_family",
                [],  # type: ignore[arg-type]
            ),
        ),
        status_observations=(
            StatusObservation([], [], [], [], [], evidence_references=[]),  # type: ignore[arg-type]
        ),
        screening_records=(
            ScreeningRecord([], [], [], [], [], [], [], [], []),  # type: ignore[arg-type]
        ),
    )
    errors = validate_sec_manifest(manifest)
    assert errors


def test_deterministic_serialization_sorts_unordered_nested_ids() -> None:
    manifest = valid_manifest()
    reordered = replace(
        manifest,
        filings=(
            replace(
                manifest.filings[0],
                issuer_ids=("issuer-A",),
                registrant_ids=("registrant-B", "registrant-A"),
                provenance_ids=("req-1",),
            ),
        ),
        agreement_families=(
            replace(manifest.agreement_families[0], party_ids=("party-B", "party-A")),
        ),
    )
    assert manifest_to_json(manifest) == manifest_to_json(reordered)


def test_deterministic_serialization_sorts_top_level_record_collections() -> None:
    manifest = valid_manifest()
    reordered = replace(
        manifest,
        registrants=tuple(reversed(manifest.registrants)),
        parties=tuple(reversed(manifest.parties)),
        content_versions=tuple(reversed(manifest.content_versions)),
    )
    assert manifest_to_json(manifest) == manifest_to_json(reordered)


def test_deterministic_serialization_canonicalizes_symmetric_links() -> None:
    manifest = valid_manifest()
    forward_relation = relationship(
        "same-family", "content_version", "version-A", "content_version",
        "version-B", "same_family_as",
    )
    forward_equivalence = ContentEquivalence(
        "same-bytes", "version-A", "version-B", ContentEquivalenceKind.SOURCE_BYTE_EXACT
    )
    reverse_relation = replace(
        forward_relation, source_id="version-B", target_id="version-A"
    )
    reverse_equivalence = replace(
        forward_equivalence,
        left_content_version_id="version-B",
        right_content_version_id="version-A",
    )
    first = replace(
        manifest,
        relationships=(forward_relation,),
        content_equivalences=(forward_equivalence,),
    )
    reversed_input = replace(
        manifest,
        relationships=(reverse_relation,),
        content_equivalences=(reverse_equivalence,),
    )
    assert manifest_to_json(first) == manifest_to_json(reversed_input)


def test_request_attempt_serialization_preserves_attempt_order() -> None:
    first = valid_request("req-1", "series", 1)
    second = valid_request("req-2", "series", 2)
    ordered = SecManifest(schema_version="v1", request_observations=(first, second))
    reversed_input = replace(ordered, request_observations=(second, first))
    assert manifest_to_json(ordered) == manifest_to_json(reversed_input)


def test_invalid_status_values_are_reported_safely() -> None:
    assert validate_relationship(
        EntityRelationship(
            "r", "content_version", "v1", "agreement_family", "f1",
            "member_of_family", [],  # type: ignore[arg-type]
        )
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[" * MAX_JSON_NESTING, False),
        ("[" * (MAX_JSON_NESTING + 1), True),
        ('{"a":[' * (MAX_JSON_NESTING // 2) + "{", True),
        ("[]" * (MAX_JSON_NESTING + 1), False),
        ('"' + "[" * (MAX_JSON_NESTING + 1) + '"', False),
        (r'"\"' + "[" * (MAX_JSON_NESTING + 1) + '"', False),
        (r'"\\"' + "[" * (MAX_JSON_NESTING + 1), True),
        ('"' + "[" * (MAX_JSON_NESTING + 1), False),
    ],
)
def test_json_nesting_limit_counts_only_structural_brackets(
    text: str, expected: bool
) -> None:
    assert json_nesting_exceeds_limit(text) is expected
