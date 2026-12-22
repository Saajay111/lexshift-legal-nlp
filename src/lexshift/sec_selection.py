"""Strict validation between a typed SEC discovery manifest and selections."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass

from lexshift.sec_acquisition_schema import (
    AcquisitionFailureCategory,
    AcquisitionIssue,
    SelectedArtifact,
    selection_digest,
    validate_selected_artifact,
)
from lexshift.sec_discovery import DISCOVERY_SCHEMA_VERSION
from lexshift.sec_manifest import (
    SecManifest,
    manifest_to_json,
    validate_sec_manifest,
)


@dataclass(frozen=True)
class SelectionValidationResult:
    discovery_manifest_sha256: str | None
    selections: tuple[SelectedArtifact, ...]
    selection_sha256: str | None
    issues: tuple[AcquisitionIssue, ...]

    @property
    def valid(self) -> bool:
        return not self.issues and bool(self.selections)


def _issue(
    code: str,
    message: str,
    selection: SelectedArtifact | None = None,
) -> AcquisitionIssue:
    request_id = (
        selection.selection_id
        if isinstance(selection, SelectedArtifact)
        and isinstance(selection.selection_id, str)
        and selection.selection_id.strip()
        else None
    )
    return AcquisitionIssue(
        code,
        message,
        AcquisitionFailureCategory.CHECKPOINT,
        artifact_request_id=request_id,
    )


def _validated_manifest_digest(manifest: object) -> tuple[str | None, list[AcquisitionIssue]]:
    if not isinstance(manifest, SecManifest):
        return None, [_issue("invalid_discovery_manifest", "Expected a typed SecManifest.")]
    manifest_errors = validate_sec_manifest(manifest)
    if manifest.schema_version != DISCOVERY_SCHEMA_VERSION:
        manifest_errors.append(
            "schema_version does not match the current SEC discovery manifest version."
        )
    if manifest_errors:
        return None, [
            _issue("invalid_discovery_manifest", message) for message in manifest_errors
        ]
    try:
        encoded = manifest_to_json(manifest)
    except (TypeError, ValueError, OverflowError) as exc:
        return None, [
            _issue(
                "discovery_manifest_serialization_failed",
                f"Validated manifest could not be serialized: {exc}",
            )
        ]
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest(), []


def validate_selection_set(
    manifest: object,
    selections: object,
) -> SelectionValidationResult:
    """Validate selections against the exact canonical bytes of a SEC manifest."""
    manifest_digest, issues = _validated_manifest_digest(manifest)
    if issues or not isinstance(manifest, SecManifest) or manifest_digest is None:
        return SelectionValidationResult(manifest_digest, (), None, tuple(issues))

    if not isinstance(selections, (tuple, list)):
        issue = _issue("invalid_selection_collection", "Selections must be a tuple or list.")
        return SelectionValidationResult(manifest_digest, (), None, (issue,))
    if not selections:
        issue = _issue(
            "empty_selection_set", "At least one discovery-backed selection is required."
        )
        return SelectionValidationResult(manifest_digest, (), None, (issue,))

    exhibits = {item.occurrence_id: item for item in manifest.exhibits}
    request_observations = {item.observation_id: item for item in manifest.request_observations}
    selected_ids: dict[str, SelectedArtifact] = {}
    selected_occurrences: dict[str, SelectedArtifact] = {}
    accepted: list[SelectedArtifact] = []

    for selection in selections:
        record_errors = validate_selected_artifact(selection)
        if record_errors:
            issues.extend(
                _issue("invalid_selection", message, selection) for message in record_errors
            )
            continue
        assert isinstance(selection, SelectedArtifact)

        if selection.selection_id in selected_ids:
            issues.append(
                _issue("duplicate_selection_id", "selection_id appears more than once.", selection)
            )
        else:
            selected_ids[selection.selection_id] = selection

        prior_occurrence = selected_occurrences.get(selection.source_occurrence_id)
        if prior_occurrence is not None:
            issues.append(
                _issue(
                    "duplicate_source_occurrence",
                    "A source occurrence may be selected only once.",
                    selection,
                )
            )
            if (
                prior_occurrence.discovery_manifest_sha256,
                prior_occurrence.accession_number,
                prior_occurrence.document_role,
                prior_occurrence.requested_url,
                prior_occurrence.discovery_request_observation_ids,
                prior_occurrence.expected_content_type,
                prior_occurrence.expected_byte_count,
            ) != (
                selection.discovery_manifest_sha256,
                selection.accession_number,
                selection.document_role,
                selection.requested_url,
                selection.discovery_request_observation_ids,
                selection.expected_content_type,
                selection.expected_byte_count,
            ):
                issues.append(
                    _issue(
                        "contradictory_selection",
                        "Selections for one source occurrence disagree.",
                        selection,
                    )
                )
        else:
            selected_occurrences[selection.source_occurrence_id] = selection

        if selection.discovery_manifest_sha256 != manifest_digest:
            issues.append(
                _issue(
                    "discovery_manifest_digest_mismatch",
                    "Selection digest does not match the validated discovery manifest.",
                    selection,
                )
            )

        occurrence = exhibits.get(selection.source_occurrence_id)
        if occurrence is None:
            issues.append(
                _issue(
                    "unknown_source_occurrence",
                    "source_occurrence_id is not an exhibit occurrence in the discovery manifest.",
                    selection,
                )
            )
            continue

        if selection.document_role != "exhibit_candidate":
            issues.append(
                _issue(
                    "document_role_mismatch",
                    "Manifest exhibit occurrences require document_role='exhibit_candidate'.",
                    selection,
                )
            )
        if selection.accession_number != occurrence.accession_number:
            issues.append(
                _issue(
                    "accession_number_mismatch",
                    "accession_number does not match the source occurrence.",
                    selection,
                )
            )
        if selection.requested_url != occurrence.source_url:
            issues.append(
                _issue(
                    "requested_url_mismatch",
                    "requested_url does not match the discovered source URL.",
                    selection,
                )
            )

        requested_ids = selection.discovery_request_observation_ids
        source_ids = occurrence.provenance_ids
        for observation_id in requested_ids:
            if observation_id not in request_observations:
                issues.append(
                    _issue(
                        "unknown_request_observation",
                        f"Request observation {observation_id!r} is absent from the manifest.",
                        selection,
                    )
                )
            elif observation_id not in source_ids:
                issues.append(
                    _issue(
                        "request_observation_not_associated",
                        "Request observation "
                        f"{observation_id!r} is not provenance for this occurrence.",
                        selection,
                    )
                )
        if requested_ids != source_ids:
            issues.append(
                _issue(
                    "request_observation_set_mismatch",
                    "Selection must preserve the occurrence's complete ordered provenance IDs.",
                    selection,
                )
            )
        accepted.append(selection)

    ordered = tuple(sorted(accepted, key=lambda item: item.selection_id))
    if issues:
        return SelectionValidationResult(manifest_digest, (), None, tuple(issues))
    return SelectionValidationResult(
        manifest_digest,
        ordered,
        selection_digest(ordered),
        (),
    )


def build_selection_set(
    manifest: object,
    source_occurrence_ids: object,
    *,
    selection_id_by_occurrence: Mapping[str, str] | None = None,
) -> SelectionValidationResult:
    """Create selections only from manifest exhibit records, then validate them."""
    manifest_digest, issues = _validated_manifest_digest(manifest)
    if issues or not isinstance(manifest, SecManifest) or manifest_digest is None:
        return SelectionValidationResult(manifest_digest, (), None, tuple(issues))
    if not isinstance(source_occurrence_ids, (tuple, list)):
        issue = _issue("invalid_occurrence_collection", "Occurrence IDs must be a tuple or list.")
        return SelectionValidationResult(manifest_digest, (), None, (issue,))
    if not source_occurrence_ids:
        issue = _issue("empty_selection_set", "At least one source occurrence must be selected.")
        return SelectionValidationResult(manifest_digest, (), None, (issue,))
    if selection_id_by_occurrence is not None and not isinstance(
        selection_id_by_occurrence, Mapping
    ):
        issue = _issue(
            "invalid_selection_id_mapping", "Selection IDs must be supplied as a mapping."
        )
        return SelectionValidationResult(manifest_digest, (), None, (issue,))

    exhibits = {item.occurrence_id: item for item in manifest.exhibits}
    generated: list[SelectedArtifact] = []
    build_issues: list[AcquisitionIssue] = []
    for occurrence_id in source_occurrence_ids:
        if not isinstance(occurrence_id, str) or not occurrence_id.strip():
            build_issues.append(_issue("invalid_source_occurrence_id", "Occurrence ID is invalid."))
            continue
        occurrence = exhibits.get(occurrence_id)
        if occurrence is None:
            build_issues.append(
                _issue(
                    "unknown_source_occurrence",
                    "source_occurrence_id is not an exhibit occurrence in the discovery manifest.",
                )
            )
            continue
        if selection_id_by_occurrence is None:
            selection_id = f"artifact-request:{occurrence_id}"
        else:
            selection_id = selection_id_by_occurrence.get(occurrence_id)
            if not isinstance(selection_id, str) or not selection_id.strip():
                build_issues.append(
                    _issue(
                        "missing_selection_id",
                        f"No stable selection ID was supplied for occurrence {occurrence_id!r}.",
                    )
                )
                continue
        generated.append(
            SelectedArtifact(
                selection_id=selection_id,
                discovery_manifest_sha256=manifest_digest,
                source_occurrence_id=occurrence.occurrence_id,
                accession_number=occurrence.accession_number,
                document_role="exhibit_candidate",
                requested_url=occurrence.source_url or "",
                discovery_request_observation_ids=occurrence.provenance_ids,
                expected_content_type=None,
                expected_byte_count=None,
            )
        )
    if build_issues:
        return SelectionValidationResult(manifest_digest, (), None, tuple(build_issues))
    return validate_selection_set(manifest, tuple(generated))
