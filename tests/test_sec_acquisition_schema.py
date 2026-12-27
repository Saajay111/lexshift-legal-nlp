import json
from dataclasses import replace

import pytest

from lexshift.sec_acquisition_schema import (
    SCHEMA_VERSION,
    AcquiredArtifact,
    AcquisitionAttempt,
    AcquisitionFailureCategory,
    AcquisitionIssue,
    AcquisitionManifest,
    AcquisitionPolicy,
    AcquisitionRuntimeConfig,
    RedirectObservation,
    SelectedArtifact,
    manifest_digest,
    manifest_from_json,
    manifest_to_json,
    policy_fingerprint,
    selection_digest,
    validate_manifest,
    validate_policy,
    validate_runtime,
    validate_sec_url,
    validate_selected_artifact,
)
from lexshift.sec_schema import MAX_JSON_NESTING

DIGEST = "a" * 64
URL = "https://www.sec.gov/Archives/edgar/data/x/doc.htm"


def selected(**updates: object) -> SelectedArtifact:
    fields = dict(
        selection_id="request-1",
        discovery_manifest_sha256=DIGEST,
        source_occurrence_id="occ-1",
        accession_number="0000000001-25-000001",
        document_role="exhibit_candidate",
        requested_url=URL,
        discovery_request_observation_ids=("disc-1",),
    )
    fields.update(updates)
    return SelectedArtifact(**fields)


def base_manifest() -> AcquisitionManifest:
    selection = selected()
    attempt = AcquisitionAttempt(
        "attempt-1",
        "request-1",
        "occ-1",
        1,
        "2025-01-01T00:00:00Z",
        "2025-01-01T00:00:01Z",
        URL,
        URL,
        http_status=200,
        entity_byte_count=3,
        body_complete=True,
        outcome="succeeded",
        response_headers=(("Content-Type", "text/html"),),
    )
    artifact = AcquiredArtifact(
        f"sha256:{DIGEST}",
        "request-1",
        "occ-1",
        "attempt-1",
        f"blobs/sha256/{DIGEST[:2]}/{DIGEST}",
        DIGEST,
        3,
        URL,
        "2025-01-01T00:00:02Z",
        "text/html",
        "gzip",
        True,
    )
    return AcquisitionManifest(
        SCHEMA_VERSION,
        "run-1",
        policy_fingerprint(AcquisitionPolicy()),
        DIGEST,
        selection_digest((selection,)),
        (selection,),
        (attempt,),
        (artifact,),
    )


@pytest.mark.parametrize(
    "url",
    [
        URL,
        "https://www.sec.gov:443/file",
    ],
)
def test_sec_url_accepts_https_exact_host(url: str) -> None:
    assert validate_sec_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://sec.gov/file",
        "https://www.sec.gov.evil.test/file",
        "https://evil@www.sec.gov/file",
        "https://www.sec.gov:444/file",
        "https://www.sec.gov/file#fragment",
        "not-a-url",
    ],
)
def test_sec_url_rejects_noncanonical_or_unsafe_url(url: str) -> None:
    assert not validate_sec_url(url)


@pytest.mark.parametrize("url", ["https://www.sec.gov/a b", "https://www.sec.gov/a\tb"])
def test_sec_url_rejects_unescaped_whitespace(url: str) -> None:
    assert not validate_sec_url(url)


def test_selection_validation_rejects_bad_digest_and_count() -> None:
    assert validate_selected_artifact(selected(discovery_manifest_sha256="bad"))
    assert validate_selected_artifact(selected(expected_byte_count=-1))
    assert validate_selected_artifact(selected(discovery_request_observation_ids=[]))


def test_policy_frozen_values_and_configurable_bounded_values() -> None:
    assert validate_policy(AcquisitionPolicy()) == []
    assert validate_policy(replace(AcquisitionPolicy(), max_concurrency=2))
    assert validate_policy(replace(AcquisitionPolicy(), max_attempts_per_artifact=4))
    assert validate_policy(replace(AcquisitionPolicy(), max_artifact_bytes=26 * 1024 * 1024))
    assert validate_policy(replace(AcquisitionPolicy(), backoff_max_seconds=float("inf")))
    assert validate_policy(replace(AcquisitionPolicy(), backoff_multiplier="2"))
    assert validate_policy(replace(AcquisitionPolicy(), retry_after_max_seconds=4000))
    assert validate_policy(replace(AcquisitionPolicy(), backoff_base_seconds=10**10000))


def test_canonical_json_rejects_non_finite_numbers() -> None:
    from lexshift.sec_acquisition_schema import canonical_json

    with pytest.raises(ValueError):
        canonical_json({"value": float("nan")})


def test_runtime_requires_contact_and_user_agent_only_for_live_transport() -> None:
    assert validate_runtime(AcquisitionRuntimeConfig()) == []
    live = AcquisitionRuntimeConfig(live_network_enabled=True)
    assert validate_runtime(live)
    assert validate_runtime(live, fake_transport=True) == []
    configured = replace(
        live,
        user_agent="Research Project contact@example.test",
        project_contact_arrangement_established=True,
    )
    assert validate_runtime(configured) == []


def test_fingerprints_and_selection_digest_ignore_mapping_order() -> None:
    assert policy_fingerprint(AcquisitionPolicy()) == policy_fingerprint(
        AcquisitionPolicy(**dict(reversed(list(AcquisitionPolicy().__dict__.items()))))
    )
    assert selection_digest((selected(),)) == selection_digest((selected(),))


def test_manifest_round_trip_and_digest_are_deterministic() -> None:
    manifest = base_manifest()
    encoded = manifest_to_json(manifest)
    assert manifest_from_json(encoded) == manifest
    assert manifest_digest(manifest) == manifest_digest(manifest_from_json(encoded))
    assert validate_manifest(manifest) == []


def test_manifest_reports_duplicate_ids_and_orphan_relationships() -> None:
    manifest = base_manifest()
    duplicated = replace(
        manifest,
        selected_artifacts=(manifest.selected_artifacts[0], manifest.selected_artifacts[0]),
    )
    assert "duplicate_selection_id" in {issue.code for issue in validate_manifest(duplicated)}
    orphan_attempt = replace(manifest.attempts[0], source_occurrence_id="missing")
    orphaned = replace(manifest, attempts=(orphan_attempt,))
    assert "orphan_attempt" in {issue.code for issue in validate_manifest(orphaned)}


def test_manifest_malformed_unhashable_ids_return_structured_issues() -> None:
    manifest = base_manifest()
    bad_selection = replace(manifest.selected_artifacts[0], selection_id=[])
    bad_attempt = replace(manifest.attempts[0], attempt_id=[])
    malformed = replace(
        manifest,
        selected_artifacts=(bad_selection,),
        attempts=(bad_attempt,),
    )
    codes = {issue.code for issue in validate_manifest(malformed)}
    assert "invalid_selection" in codes
    assert "invalid_attempt_id" in codes


@pytest.mark.parametrize(
    "attempt_change",
    [
        {"redirect_observations": None},
        {"redirect_observations": ([],)},
        {"failure_category": []},
        {"started_at": []},
        {"started_at": None},
        {"completed_at": {}},
        {"completed_at": None},
        {"response_headers": (("Bad Name", "value"),)},
        {"response_headers": (("X-Test", "bad\rvalue"),)},
        {"response_headers": (("X-Test", "one"), ("x-test", "two"))},
    ],
)
def test_malformed_direct_attempt_records_return_issues(
    attempt_change: dict[str, object],
) -> None:
    manifest = base_manifest()
    attempt = replace(manifest.attempts[0], **attempt_change)
    issues = validate_manifest(replace(manifest, attempts=(attempt,)))
    assert issues


def test_malformed_artifact_and_issue_references_return_issues() -> None:
    manifest = base_manifest()
    artifact = replace(manifest.artifacts[0], successful_attempt_id=[])
    issue = AcquisitionIssue(
        "malformed", "bad reference", AcquisitionFailureCategory.HTTP, "request-1", []
    )
    issues = validate_manifest(replace(manifest, artifacts=(artifact,), issues=(issue,)))
    codes = {item.code for item in issues}
    assert "orphan_artifact_attempt" in codes
    assert "invalid_issue_reference" in codes


@pytest.mark.parametrize(
    "artifact_change",
    [
        {"entity_sha256": []},
        {"content_type": []},
        {"content_encoding": {}},
        {"independently_verified": 1},
        {"persisted_at": []},
    ],
)
def test_malformed_direct_artifact_records_return_issues(
    artifact_change: dict[str, object],
) -> None:
    manifest = base_manifest()
    artifact = replace(manifest.artifacts[0], **artifact_change)
    assert validate_manifest(replace(manifest, artifacts=(artifact,)))


def test_manifest_checks_attempt_chronology_and_success_link() -> None:
    manifest = base_manifest()
    second = replace(
        manifest.attempts[0],
        attempt_id="attempt-2",
        attempt_number=2,
        started_at="2024-12-31T23:59:59Z",
        completed_at="2025-01-01T00:00:00Z",
    )
    changed = replace(manifest, attempts=(manifest.attempts[0], second))
    assert "invalid_attempt_chronology" in {issue.code for issue in validate_manifest(changed)}
    failed = replace(manifest.attempts[0], outcome="failed")
    assert "orphan_artifact_attempt" in {
        issue.code for issue in validate_manifest(replace(manifest, attempts=(failed,)))
    }


def test_attempts_must_not_overlap_and_equal_boundaries_are_valid() -> None:
    manifest = base_manifest()
    first = manifest.attempts[0]
    overlapping = replace(
        first,
        attempt_id="attempt-2",
        attempt_number=2,
        started_at="2025-01-01T00:00:00.500Z",
        completed_at="2025-01-01T00:00:02Z",
        outcome="failed",
        failure_category=AcquisitionFailureCategory.TRANSPORT,
        http_status=None,
        body_complete=False,
    )
    assert "overlapping_attempts" in {
        issue.code for issue in validate_manifest(replace(manifest, attempts=(first, overlapping)))
    }
    touching = replace(
        overlapping,
        started_at=first.completed_at,
        completed_at="2025-01-01T00:00:02Z",
    )
    assert "overlapping_attempts" not in {
        issue.code for issue in validate_manifest(replace(manifest, attempts=(first, touching)))
    }
    gap = replace(
        touching,
        started_at="2025-01-01T00:00:02Z",
        completed_at="2025-01-01T00:00:03Z",
    )
    assert "overlapping_attempts" not in {
        issue.code for issue in validate_manifest(replace(manifest, attempts=(first, gap)))
    }


def test_attempts_for_different_requests_are_not_compared() -> None:
    manifest = base_manifest()
    first = replace(
        manifest.attempts[0],
        completed_at="2025-01-01T00:00:10Z",
    )
    second_selection = selected(selection_id="request-2", source_occurrence_id="occ-2")
    second = replace(
        manifest.attempts[0],
        attempt_id="attempt-2",
        artifact_request_id="request-2",
        source_occurrence_id="occ-2",
        attempt_number=1,
        started_at="2025-01-01T00:00:02Z",
        completed_at="2025-01-01T00:00:03Z",
    )
    changed = replace(
        manifest,
        selected_artifacts=(manifest.selected_artifacts[0], second_selection),
        selection_sha256=selection_digest((manifest.selected_artifacts[0], second_selection)),
        attempts=(first, second),
    )
    codes = {issue.code for issue in validate_manifest(changed)}
    assert "overlapping_attempts" not in codes
    assert "invalid_attempt_chronology" not in codes


def test_issue_attempt_reference_must_match_issue_request() -> None:
    manifest = base_manifest()
    second_selection = selected(
        selection_id="request-2", source_occurrence_id="occ-2"
    )
    second_attempt = replace(
        manifest.attempts[0],
        attempt_id="attempt-2",
        artifact_request_id="request-2",
        source_occurrence_id="occ-2",
        attempt_number=1,
        started_at="2025-01-01T00:00:03Z",
        completed_at="2025-01-01T00:00:04Z",
    )
    issue = AcquisitionIssue(
        "cross-link", "mismatch", AcquisitionFailureCategory.HTTP, "request-2", "attempt-1"
    )
    changed = replace(
        manifest,
        selected_artifacts=(manifest.selected_artifacts[0], second_selection),
        selection_sha256=selection_digest((manifest.selected_artifacts[0], second_selection)),
        attempts=(manifest.attempts[0], second_attempt),
        issues=(issue,),
    )
    assert "issue_attempt_request_mismatch" in {
        item.code for item in validate_manifest(changed)
    }
    unscoped = replace(issue, artifact_request_id=None)
    assert "issue_attempt_request_mismatch" in {
        item.code
        for item in validate_manifest(replace(changed, issues=(unscoped,)))
    }


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"outcome": "succeeded", "body_complete": False}, "incomplete_success"),
        ({"outcome": "succeeded", "http_status": 503}, "invalid_success_status"),
        ({"outcome": "partial", "body_complete": True}, "invalid_partial_body"),
        ({"body_complete": 1}, "invalid_body_complete"),
        (
            {"outcome": "partial", "body_complete": False, "failure_category": None},
            "invalid_partial_failure",
        ),
        (
            {
                "outcome": "failed",
                "http_status": 503,
                "failure_category": AcquisitionFailureCategory.TRANSPORT,
            },
            "transport_failure_state_mismatch",
        ),
    ],
)
def test_attempt_outcome_combinations_are_consistent(change: dict[str, object], code: str) -> None:
    manifest = base_manifest()
    attempt = replace(manifest.attempts[0], **change)
    assert code in {
        issue.code for issue in validate_manifest(replace(manifest, attempts=(attempt,)))
    }


def test_http_error_response_remains_http_failure() -> None:
    manifest = base_manifest()
    attempt = replace(
        manifest.attempts[0],
        outcome="failed",
        http_status=503,
        body_complete=True,
        failure_category=AcquisitionFailureCategory.HTTP,
    )
    codes = {
        issue.code for issue in validate_manifest(replace(manifest, attempts=(attempt,)))
    }
    assert "http_failure_category_mismatch" not in codes
    assert "orphan_artifact_attempt" in codes


@pytest.mark.parametrize(
    ("category", "status", "body_complete", "outcome"),
    [
        (AcquisitionFailureCategory.HTTP, 503, True, "failed"),
        (AcquisitionFailureCategory.TRANSPORT, None, False, "failed"),
        (AcquisitionFailureCategory.RESPONSE_INVALID, 200, True, "failed"),
        (AcquisitionFailureCategory.INTEGRITY, 200, True, "failed"),
        (AcquisitionFailureCategory.PERSISTENCE, 200, True, "failed"),
        (AcquisitionFailureCategory.POLICY, None, False, "failed"),
        (AcquisitionFailureCategory.CHECKPOINT, 200, True, "failed"),
        (AcquisitionFailureCategory.TRANSPORT, None, False, "partial"),
        (AcquisitionFailureCategory.RESPONSE_INVALID, 200, False, "partial"),
        (AcquisitionFailureCategory.HTTP, 503, False, "partial"),
    ],
)
def test_supported_failure_categories_have_valid_outcome_states(
    category: AcquisitionFailureCategory,
    status: int | None,
    body_complete: bool,
    outcome: str,
) -> None:
    manifest = base_manifest()
    attempt = replace(
        manifest.attempts[0],
        outcome=outcome,
        failure_category=category,
        http_status=status,
        body_complete=body_complete,
        entity_byte_count=(
            0
            if outcome == "failed" and category == AcquisitionFailureCategory.TRANSPORT
            else 3
        ),
        partial_entity_sha256=(DIGEST if outcome == "partial" else None),
    )
    codes = {item.code for item in validate_manifest(replace(manifest, attempts=(attempt,)))}
    assert "invalid_failure_category" not in codes
    assert "failed_without_category" not in codes
    assert "invalid_partial_failure" not in codes


@pytest.mark.parametrize(
    "change",
    [
        {
            "outcome": "partial",
            "failure_category": AcquisitionFailureCategory.TRANSPORT,
            "http_status": 200,
            "body_complete": False,
        },
        {
            "outcome": "failed",
            "failure_category": AcquisitionFailureCategory.TRANSPORT,
            "http_status": None,
            "body_complete": True,
        },
        {
            "outcome": "partial",
            "failure_category": AcquisitionFailureCategory.HTTP,
            "http_status": 503,
            "body_complete": False,
            "entity_byte_count": 1,
        },
    ],
)
def test_failure_state_contradictions_are_rejected(change: dict[str, object]) -> None:
    manifest = base_manifest()
    attempt = replace(manifest.attempts[0], **change)
    codes = {item.code for item in validate_manifest(replace(manifest, attempts=(attempt,)))}
    assert codes & {
        "transport_status_mismatch",
        "transport_failure_state_mismatch",
        "transport_partial_outcome_required",
        "missing_partial_hash",
    }


def test_manifest_deserializer_rejects_tampering() -> None:
    encoded = manifest_to_json(base_manifest()).replace(
        '"entity_byte_count":3', '"entity_byte_count":-1'
    )
    with pytest.raises(ValueError):
        manifest_from_json(encoded)


def test_manifest_rejects_unsafe_blob_path_and_bad_http_status() -> None:
    manifest = base_manifest()
    artifact = replace(manifest.artifacts[0], blob_relative_path="../outside")
    attempt = replace(manifest.attempts[0], http_status=True)
    changed = replace(manifest, attempts=(attempt,), artifacts=(artifact,))
    codes = {issue.code for issue in validate_manifest(changed)}
    assert "invalid_blob_path" in codes
    assert "invalid_http_status" in codes


@pytest.mark.parametrize(
    ("attempt_change", "code"),
    [
        ({"body_complete": False}, "incomplete_success"),
        ({"http_status": 404}, "invalid_success_status"),
        ({"final_url": None}, "invalid_success_url"),
        ({"failure_category": AcquisitionFailureCategory.HTTP}, "success_has_failure"),
    ],
)
def test_successful_attempt_invariants(attempt_change: dict[str, object], code: str) -> None:
    manifest = base_manifest()
    attempt = replace(manifest.attempts[0], **attempt_change)
    assert code in {
        issue.code for issue in validate_manifest(replace(manifest, attempts=(attempt,)))
    }


@pytest.mark.parametrize(
    ("artifact_change", "code"),
    [
        ({"entity_byte_count": 4}, "orphan_artifact_attempt"),
        ({"final_url": "https://www.sec.gov/other"}, "orphan_artifact_attempt"),
        ({"source_occurrence_id": "other"}, "orphan_artifact_attempt"),
        ({"artifact_request_id": "other"}, "orphan_artifact_attempt"),
        ({"artifact_id": "sha256:" + "b" * 64}, "invalid_artifact_identity"),
        ({"blob_relative_path": "blobs/other"}, "invalid_content_addressed_path"),
        ({"persisted_at": "bad-time"}, "invalid_artifact_metadata"),
    ],
)
def test_artifact_attempt_integrity_mismatches(
    artifact_change: dict[str, object], code: str
) -> None:
    manifest = base_manifest()
    artifact = replace(manifest.artifacts[0], **artifact_change)
    assert code in {
        issue.code for issue in validate_manifest(replace(manifest, artifacts=(artifact,)))
    }


def test_distinct_sources_can_share_one_content_addressed_blob() -> None:
    manifest = base_manifest()
    first_selection = manifest.selected_artifacts[0]
    second_selection = selected(selection_id="request-2", source_occurrence_id="occ-2")
    first_attempt = manifest.attempts[0]
    second_attempt = replace(
        first_attempt,
        attempt_id="attempt-2",
        artifact_request_id="request-2",
        source_occurrence_id="occ-2",
        started_at="2025-01-01T00:00:03Z",
        completed_at="2025-01-01T00:00:04Z",
    )
    first_artifact = manifest.artifacts[0]
    second_artifact = replace(
        first_artifact,
        artifact_request_id="request-2",
        source_occurrence_id="occ-2",
        successful_attempt_id="attempt-2",
    )
    shared = replace(
        manifest,
        selected_artifacts=(first_selection, second_selection),
        selection_sha256=selection_digest((first_selection, second_selection)),
        attempts=(first_attempt, second_attempt),
        artifacts=(first_artifact, second_artifact),
    )
    assert validate_manifest(shared) == []


def test_manifest_digest_ignores_order_of_records_with_equal_sort_keys() -> None:
    manifest = base_manifest()
    artifact = manifest.artifacts[0]
    shared_blob = replace(
        artifact,
        artifact_request_id="request-2",
        source_occurrence_id="occ-2",
        successful_attempt_id="attempt-2",
    )
    issues = (
        AcquisitionIssue("same", "first", AcquisitionFailureCategory.HTTP),
        AcquisitionIssue("same", "second", AcquisitionFailureCategory.HTTP, "request-1"),
    )
    ordered = replace(manifest, artifacts=(artifact, shared_blob), issues=issues)
    for swapped in (
        replace(ordered, artifacts=(shared_blob, artifact)),
        replace(ordered, issues=tuple(reversed(issues))),
    ):
        assert manifest_to_json(swapped) == manifest_to_json(ordered)
        assert manifest_digest(swapped) == manifest_digest(ordered)


def test_selection_digest_ignores_order_of_records_with_equal_ids() -> None:
    first = selected()
    second = selected(source_occurrence_id="occ-2")
    assert first.selection_id == second.selection_id
    assert selection_digest((first, second)) == selection_digest((second, first))


def test_shared_blob_rejects_conflicting_hash_or_path() -> None:
    manifest = base_manifest()
    artifact = manifest.artifacts[0]
    conflicting_hash = replace(
        artifact,
        entity_sha256="b" * 64,
        artifact_id="sha256:" + "b" * 64,
    )
    codes = {
        issue.code
        for issue in validate_manifest(replace(manifest, artifacts=(artifact, conflicting_hash)))
    }
    assert "invalid_content_addressed_path" in codes
    assert "conflicting_blob_path" in codes
    bad_path = replace(artifact, blob_relative_path="blobs/sha256/b/" + "b" * 64)
    assert "invalid_content_addressed_path" in {
        issue.code for issue in validate_manifest(replace(manifest, artifacts=(bad_path,)))
    }


def test_redirect_observations_are_complete_and_bounded() -> None:
    manifest = base_manifest()
    attempt = replace(
        manifest.attempts[0],
        requested_url=URL,
        final_url="https://www.sec.gov/final.htm",
        redirect_observations=(
            RedirectObservation(301, URL, "https://www.sec.gov/middle.htm"),
            RedirectObservation(
                307, "https://www.sec.gov/middle.htm", "https://www.sec.gov/final.htm"
            ),
        ),
    )
    artifact = replace(manifest.artifacts[0], final_url=attempt.final_url)
    valid = replace(manifest, attempts=(attempt,), artifacts=(artifact,))
    assert validate_manifest(valid) == []
    assert manifest_from_json(manifest_to_json(valid)) == valid
    assert "redirect_hop_limit_exceeded" in {
        issue.code for issue in validate_manifest(valid, max_redirect_hops=1)
    }


@pytest.mark.parametrize(
    ("observations", "code"),
    [
        (
            (RedirectObservation(300, URL, "https://www.sec.gov/final"),),
            "invalid_redirect_observation",
        ),
        (
            (RedirectObservation(302, "https://evil.test/a", "https://www.sec.gov/final"),),
            "invalid_redirect_observation",
        ),
        (
            (RedirectObservation(302, "https://www.sec.gov/wrong", "https://www.sec.gov/final"),),
            "redirect_chain_discontinuity",
        ),
        (
            (
                RedirectObservation(302, URL, "https://www.sec.gov/middle"),
                RedirectObservation(307, "https://www.sec.gov/middle", URL),
            ),
            "redirect_loop",
        ),
    ],
)
def test_redirect_chain_rejects_invalid_status_hosts_discontinuity_and_loops(
    observations: tuple[RedirectObservation, ...], code: str
) -> None:
    manifest = base_manifest()
    attempt = replace(
        manifest.attempts[0],
        redirect_observations=observations,
        final_url="https://www.sec.gov/final",
    )
    codes = {
        issue.code for issue in validate_manifest(replace(manifest, attempts=(attempt,)))
    }
    assert code in codes


OTHER_URL = "https://www.sec.gov/Archives/edgar/data/x/other.htm"
ATTEMPT_STATES: dict[str, dict[str, object]] = {
    "succeeded": {},
    "failed": {
        "outcome": "failed",
        "http_status": None,
        "body_complete": False,
        "entity_byte_count": 0,
        "failure_category": AcquisitionFailureCategory.TRANSPORT,
        "response_headers": (),
    },
    "partial": {
        "outcome": "partial",
        "http_status": None,
        "body_complete": False,
        "failure_category": AcquisitionFailureCategory.TRANSPORT,
        "partial_entity_sha256": DIGEST,
        "response_headers": (),
    },
}


def manifest_with_attempt(state: str, **changes: object) -> AcquisitionManifest:
    """Return a manifest whose single attempt has the given outcome and changes."""
    manifest = base_manifest()
    attempt = replace(manifest.attempts[0], **{**ATTEMPT_STATES[state], **changes})
    artifacts = (
        (replace(manifest.artifacts[0], final_url=attempt.final_url),)
        if state == "succeeded"
        else ()
    )
    return replace(manifest, attempts=(attempt,), artifacts=artifacts)


@pytest.mark.parametrize("state", ATTEMPT_STATES)
def test_attempt_requested_url_must_match_selected_request(state: str) -> None:
    manifest = manifest_with_attempt(state, requested_url=OTHER_URL, final_url=OTHER_URL)
    issues = validate_manifest(manifest)
    assert [issue.code for issue in issues] == ["attempt_requested_url_mismatch"]
    assert issues[0].artifact_request_id == "request-1"
    assert issues[0].attempt_id == "attempt-1"


@pytest.mark.parametrize("state", ATTEMPT_STATES)
def test_final_url_without_redirects_must_match_requested_url(state: str) -> None:
    manifest = manifest_with_attempt(state, final_url=OTHER_URL)
    assert [issue.code for issue in validate_manifest(manifest)] == [
        "final_url_without_redirect"
    ]


@pytest.mark.parametrize("state", ATTEMPT_STATES)
def test_attempts_without_redirects_accept_the_requested_url(state: str) -> None:
    assert validate_manifest(manifest_with_attempt(state)) == []


@pytest.mark.parametrize("state", ["failed", "partial"])
def test_unsuccessful_attempts_may_omit_final_url(state: str) -> None:
    assert validate_manifest(manifest_with_attempt(state, final_url=None)) == []


@pytest.mark.parametrize("state", ATTEMPT_STATES)
def test_redirected_attempts_must_end_at_terminal_target(state: str) -> None:
    redirects = (RedirectObservation(302, URL, OTHER_URL),)
    valid = manifest_with_attempt(
        state, redirect_observations=redirects, final_url=OTHER_URL
    )
    assert validate_manifest(valid) == []
    wrong = manifest_with_attempt(state, redirect_observations=redirects, final_url=URL)
    assert [issue.code for issue in validate_manifest(wrong)] == [
        "redirect_final_url_mismatch"
    ]


def test_attempt_url_binding_is_checked_per_request() -> None:
    manifest = base_manifest()
    selections = (
        manifest.selected_artifacts[0],
        selected(
            selection_id="request-2",
            source_occurrence_id="occ-2",
            requested_url=OTHER_URL,
        ),
    )
    second = replace(
        manifest.attempts[0],
        attempt_id="attempt-2",
        artifact_request_id="request-2",
        source_occurrence_id="occ-2",
    )
    crossed = replace(
        manifest,
        selected_artifacts=selections,
        selection_sha256=selection_digest(selections),
        attempts=(manifest.attempts[0], second),
    )
    issues = validate_manifest(crossed)
    assert [(issue.code, issue.attempt_id) for issue in issues] == [
        ("attempt_requested_url_mismatch", "attempt-2")
    ]


def test_selection_failure_category_round_trips() -> None:
    issue = AcquisitionIssue(
        "requested_url_mismatch", "mismatch", AcquisitionFailureCategory.SELECTION
    )
    manifest = replace(base_manifest(), issues=(issue,))
    encoded = manifest_to_json(manifest)
    assert '"category":"selection"' in encoded
    assert manifest_from_json(encoded) == manifest
    assert validate_manifest(manifest) == []


def test_corrupted_manifest_selection_remains_a_checkpoint_failure() -> None:
    manifest = replace(
        base_manifest(), selected_artifacts=(selected(document_role="unknown"),)
    )
    issues = [item for item in validate_manifest(manifest) if item.code == "invalid_selection"]
    assert issues
    assert {item.category for item in issues} == {AcquisitionFailureCategory.CHECKPOINT}


@pytest.mark.parametrize("state", ATTEMPT_STATES)
def test_attempts_cannot_fail_with_the_selection_category(state: str) -> None:
    manifest = manifest_with_attempt(
        state, failure_category=AcquisitionFailureCategory.SELECTION
    )
    issues = [
        item
        for item in validate_manifest(manifest)
        if item.code == "attempt_has_selection_failure"
    ]
    assert len(issues) == 1
    assert issues[0].category is AcquisitionFailureCategory.CHECKPOINT
    assert issues[0].artifact_request_id == "request-1"
    assert issues[0].attempt_id == "attempt-1"
    with pytest.raises(ValueError, match="integrity validation"):
        manifest_from_json(manifest_to_json(manifest))


def test_attempt_requested_url_mismatch_is_a_checkpoint_failure() -> None:
    manifest = manifest_with_attempt("failed", requested_url=OTHER_URL, final_url=OTHER_URL)
    assert [(item.code, item.category) for item in validate_manifest(manifest)] == [
        ("attempt_requested_url_mismatch", AcquisitionFailureCategory.CHECKPOINT)
    ]


def test_selection_digest_mismatch_is_a_checkpoint_failure() -> None:
    manifest = replace(base_manifest(), selection_sha256="0" * 64)
    assert [(item.code, item.category) for item in validate_manifest(manifest)] == [
        ("selection_digest_mismatch", AcquisitionFailureCategory.CHECKPOINT)
    ]


def test_attempt_numbers_are_unique_and_retry_metadata_is_validated() -> None:
    manifest = base_manifest()
    duplicate = replace(manifest.attempts[0], attempt_id="attempt-2")
    changed = replace(manifest, attempts=(manifest.attempts[0], duplicate))
    codes = [issue.code for issue in validate_manifest(changed)]
    assert codes.count("duplicate_attempt_number") == 1
    malformed = replace(manifest.attempts[0], retry_wait_seconds=float("inf"))
    assert "invalid_retry_wait" in {
        issue.code for issue in validate_manifest(replace(manifest, attempts=(malformed,)))
    }


@pytest.mark.parametrize(
    "text",
    [
        "[]",
        '{"schema_version":"sec-acquisition-1"}',
        '{"schema_version":"sec-acquisition-1","run_id":[],"policy_fingerprint":"'
        + DIGEST
        + '","discovery_manifest_sha256":"'
        + DIGEST
        + '","selection_sha256":"'
        + DIGEST
        + '","selected_artifacts":[],"attempts":[],"artifacts":[],"issues":[]}',
        manifest_to_json(base_manifest()).replace(
            '"selected_artifacts":[{', '"selected_artifacts":[null,{'
        ),
        manifest_to_json(base_manifest()).replace(
            '"document_role":"exhibit_candidate"', '"document_role":"invalid"'
        ),
        manifest_to_json(
            replace(
                base_manifest(),
                issues=(AcquisitionIssue("x", "y", AcquisitionFailureCategory.HTTP),),
            )
        ).replace('"category":"http"', '"category":"invalid"'),
        manifest_to_json(base_manifest())
        .replace('{"artifacts":', '{"artifacts":', 1)
        .replace('"run_id":"run-1"', '"run_id":"run-1","run_id":"duplicate"'),
    ],
)
def test_deserializer_converts_malformed_json_structures_to_value_error(text: str) -> None:
    with pytest.raises(ValueError):
        manifest_from_json(text)


def test_deserializer_rejects_excess_nesting_before_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def nested(depth: int) -> str:
        return "[" * depth + "]" * depth

    # At the limit the text is parsed, then rejected because the root is not an object.
    with pytest.raises(ValueError, match="top-level structure"):
        manifest_from_json(nested(MAX_JSON_NESTING))

    def unexpected_parse(*args: object, **kwargs: object) -> None:
        raise AssertionError("the nesting limit must be enforced before parsing")

    monkeypatch.setattr(json, "loads", unexpected_parse)
    for depth in (MAX_JSON_NESTING + 1, 100_000):
        with pytest.raises(ValueError, match=f"nesting exceeds {MAX_JSON_NESTING} levels"):
            manifest_from_json(nested(depth))


def test_deserializer_ignores_brackets_inside_strings() -> None:
    manifest = manifest_with_attempt(
        "failed", diagnostic='\\"[{' * (MAX_JSON_NESTING + 1)
    )
    assert manifest_from_json(manifest_to_json(manifest)) == manifest


def test_deserializer_converts_recursion_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def exhausted(*args: object, **kwargs: object) -> None:
        raise RecursionError

    monkeypatch.setattr(json, "loads", exhausted)
    with pytest.raises(ValueError, match="malformed structures"):
        manifest_from_json("{}")


def test_selection_id_is_artifact_request_identity() -> None:
    manifest = base_manifest()
    wrong = replace(manifest.attempts[0], artifact_request_id="different-request")
    assert "orphan_attempt" in {
        issue.code for issue in validate_manifest(replace(manifest, attempts=(wrong,)))
    }


def test_malformed_issue_references_are_structured() -> None:
    manifest = base_manifest()
    issue = AcquisitionIssue(
        "bad", "message", AcquisitionFailureCategory.HTTP, artifact_request_id=[]
    )
    codes = {item.code for item in validate_manifest(replace(manifest, issues=(issue,)))}
    assert "invalid_issue_reference" in codes


def test_issue_failure_category_is_typed() -> None:
    assert AcquisitionFailureCategory.HTTP.value == "http"
