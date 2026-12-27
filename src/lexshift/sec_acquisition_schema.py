"""Typed, deterministic records for SEC acquisition; this module performs no I/O."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from lexshift.sec_schema import (
    MAX_JSON_NESTING,
    json_nesting_exceeds_limit,
    parse_utc_timestamp,
)

SCHEMA_VERSION = "sec-acquisition-1"
MAX_ARTIFACT_BYTES = 25 * 1024 * 1024


class AcquisitionFailureCategory(StrEnum):
    SELECTION = "selection"
    TRANSPORT = "transport"
    HTTP = "http"
    RESPONSE_INVALID = "response_invalid"
    INTEGRITY = "integrity"
    PERSISTENCE = "persistence"
    CHECKPOINT = "checkpoint"
    POLICY = "policy"


@dataclass(frozen=True)
class AcquisitionIssue:
    code: str
    message: str
    category: AcquisitionFailureCategory
    artifact_request_id: str | None = None
    attempt_id: str | None = None


@dataclass(frozen=True)
class SelectedArtifact:
    selection_id: str
    discovery_manifest_sha256: str
    source_occurrence_id: str
    accession_number: str
    document_role: str
    requested_url: str
    discovery_request_observation_ids: tuple[str, ...] = ()
    expected_content_type: str | None = None
    expected_byte_count: int | None = None


@dataclass(frozen=True)
class AcquisitionPolicy:
    policy_version: str = "lexshift-sec-acquisition-v0.5"
    scheme: str = "https"
    host: str = "www.sec.gov"
    requests_per_second: int = 1
    max_concurrency: int = 1
    max_attempts_per_artifact: int = 3
    backoff_base_seconds: float = 1.0
    backoff_multiplier: float = 2.0
    backoff_max_seconds: float = 60.0
    retry_after_max_seconds: float = 300.0
    max_artifact_bytes: int = MAX_ARTIFACT_BYTES
    connect_timeout_seconds: float = 10.0
    read_timeout_seconds: float = 30.0
    max_redirect_hops: int = 5


@dataclass(frozen=True)
class AcquisitionRuntimeConfig:
    live_network_enabled: bool = False
    user_agent: str | None = None
    project_contact_arrangement_established: bool = False
    output_root: str = "data/raw/sec_acquisition"


@dataclass(frozen=True)
class RedirectObservation:
    status_code: int
    source_url: str
    target_url: str

    def validate(self) -> None:
        if type(self.status_code) is not int or self.status_code not in REDIRECT_STATUS_CODES:
            raise ValueError("redirect status must be recognized")
        if not validate_sec_url(self.source_url) or not validate_sec_url(self.target_url):
            raise ValueError("redirect URLs must be HTTPS on www.sec.gov")
        if self.source_url == self.target_url:
            raise ValueError("redirect loop detected")


REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_HTTP_FIELD_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")


def _valid_response_headers(headers: object) -> bool:
    if not isinstance(headers, tuple):
        return False
    seen: set[str] = set()
    for pair in headers:
        if (
            not isinstance(pair, tuple)
            or len(pair) != 2
            or not isinstance(pair[0], str)
            or not isinstance(pair[1], str)
            or _HTTP_FIELD_NAME.fullmatch(pair[0]) is None
            or any((ord(char) < 32 and char != "\t") or ord(char) == 127 for char in pair[1])
        ):
            return False
        name = pair[0].casefold()
        if name in seen:
            return False
        seen.add(name)
    return True


@dataclass(frozen=True)
class AcquisitionAttempt:
    attempt_id: str
    artifact_request_id: str
    source_occurrence_id: str
    attempt_number: int
    started_at: str
    completed_at: str
    requested_url: str
    final_url: str | None
    redirect_observations: tuple[RedirectObservation, ...] = ()
    http_status: int | None = None
    response_headers: tuple[tuple[str, str], ...] = ()
    entity_byte_count: int = 0
    body_complete: bool = False
    partial_entity_sha256: str | None = None
    outcome: str = "failed"
    failure_category: AcquisitionFailureCategory | None = None
    retry_after_raw: str | None = None
    retry_wait_seconds: float | None = None
    diagnostic: str | None = None


@dataclass(frozen=True)
class AcquiredArtifact:
    artifact_id: str
    artifact_request_id: str
    source_occurrence_id: str
    successful_attempt_id: str
    blob_relative_path: str
    entity_sha256: str
    entity_byte_count: int
    final_url: str
    persisted_at: str
    content_type: str | None = None
    content_encoding: str | None = None
    independently_verified: bool = False


@dataclass(frozen=True)
class AcquisitionManifest:
    schema_version: str
    run_id: str
    policy_fingerprint: str
    discovery_manifest_sha256: str
    selection_sha256: str
    selected_artifacts: tuple[SelectedArtifact, ...] = ()
    attempts: tuple[AcquisitionAttempt, ...] = ()
    artifacts: tuple[AcquiredArtifact, ...] = ()
    issues: tuple[AcquisitionIssue, ...] = ()


def _stable(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not any(ord(c) < 32 for c in value)


def _sha(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _finite_number(value: object) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def validate_sec_url(value: object) -> bool:
    if (
        not isinstance(value, str)
        or value != value.strip()
        or not _stable(value)
        or any(char.isspace() for char in value)
    ):
        return False
    try:
        parsed = urlsplit(value)
        if not parsed.netloc or parsed.hostname is None:
            return False
        return (
            parsed.scheme == "https"
            and parsed.hostname == "www.sec.gov"
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and not parsed.fragment
        )
    except ValueError:
        return False


def validate_selected_artifact(item: object) -> list[str]:
    if not isinstance(item, SelectedArtifact):
        return ["selected artifact must be SelectedArtifact."]
    errors: list[str] = []
    for name in ("selection_id", "source_occurrence_id", "accession_number"):
        if not _stable(getattr(item, name)):
            errors.append(f"{name} must be a stable non-empty string.")
    if not _sha(item.discovery_manifest_sha256):
        errors.append("discovery_manifest_sha256 must be lowercase SHA-256.")
    if not isinstance(item.document_role, str) or item.document_role not in {
        "primary",
        "exhibit_candidate",
    }:
        errors.append("document_role is invalid.")
    if not validate_sec_url(item.requested_url):
        errors.append("requested_url must use HTTPS on exactly www.sec.gov.")
    if not isinstance(item.discovery_request_observation_ids, tuple) or any(
        not _stable(value) for value in item.discovery_request_observation_ids
    ):
        errors.append("discovery_request_observation_ids must be a tuple of stable IDs.")
    if item.expected_byte_count is not None and (
        type(item.expected_byte_count) is not int or item.expected_byte_count < 0
    ):
        errors.append("expected_byte_count must be a nonnegative integer.")
    if item.expected_content_type is not None and not _stable(item.expected_content_type):
        errors.append("expected_content_type must be non-empty when supplied.")
    return errors


def validate_policy(policy: object) -> list[str]:
    if not isinstance(policy, AcquisitionPolicy):
        return ["policy must be AcquisitionPolicy."]
    errors: list[str] = []
    if policy.scheme != "https" or policy.host != "www.sec.gov":
        errors.append("policy endpoint is frozen to HTTPS www.sec.gov.")
    if (
        type(policy.requests_per_second) is not int
        or policy.requests_per_second != 1
        or type(policy.max_concurrency) is not int
        or policy.max_concurrency != 1
    ):
        errors.append("request pace and concurrency are frozen to one.")
    if type(policy.max_attempts_per_artifact) is not int or policy.max_attempts_per_artifact != 3:
        errors.append("maximum attempts is frozen to three.")
    if (
        type(policy.max_artifact_bytes) is not int
        or not 1 <= policy.max_artifact_bytes <= MAX_ARTIFACT_BYTES
    ):
        errors.append("max_artifact_bytes must be between 1 and 25 MiB.")
    if type(policy.max_redirect_hops) is not int or not 0 <= policy.max_redirect_hops <= 10:
        errors.append("max_redirect_hops must be an integer from 0 through 10.")
    for name in (
        "backoff_base_seconds",
        "backoff_multiplier",
        "backoff_max_seconds",
        "retry_after_max_seconds",
        "connect_timeout_seconds",
        "read_timeout_seconds",
    ):
        value = getattr(policy, name)
        if not _finite_number(value) or value <= 0:
            errors.append(f"{name} must be a positive finite number.")
    numeric_names = (
        "backoff_base_seconds",
        "backoff_multiplier",
        "backoff_max_seconds",
        "retry_after_max_seconds",
        "connect_timeout_seconds",
        "read_timeout_seconds",
    )
    numeric_valid = all(
        _finite_number(getattr(policy, name))
        and getattr(policy, name) > 0
        for name in numeric_names
    )
    if numeric_valid and (
        policy.backoff_multiplier < 1
        or policy.backoff_base_seconds > policy.backoff_max_seconds
        or policy.retry_after_max_seconds > 3600
        or policy.backoff_max_seconds > 3600
    ):
        errors.append("backoff must be finite, bounded, and have multiplier at least one.")
    if numeric_valid and (policy.connect_timeout_seconds > 10 or policy.read_timeout_seconds > 30):
        errors.append("timeouts may not exceed frozen 10/30 second limits.")
    if not _stable(policy.policy_version):
        errors.append("policy_version is required.")
    if not numeric_valid:
        errors.append("policy bounds must be finite numeric values.")
    return errors


def validate_runtime(config: object, *, fake_transport: bool = False) -> list[str]:
    if not isinstance(config, AcquisitionRuntimeConfig):
        return ["runtime config must be AcquisitionRuntimeConfig."]
    if (
        type(config.live_network_enabled) is not bool
        or type(config.project_contact_arrangement_established) is not bool
    ):
        return ["runtime flags must be booleans."]
    if not _stable(config.output_root):
        return ["output_root must be a non-empty path label."]
    if config.live_network_enabled and not fake_transport:
        if not _stable(config.user_agent) or "placeholder" in config.user_agent.casefold():
            return ["live transport requires an explicitly configured descriptive User-Agent."]
        if not config.project_contact_arrangement_established:
            return ["live transport requires established project contact arrangements."]
    return []


def validate_manifest(
    manifest: object, *, max_redirect_hops: int = 5
) -> list[AcquisitionIssue]:
    issues: list[AcquisitionIssue] = []
    valid_hop_limit = type(max_redirect_hops) is int and 0 <= max_redirect_hops <= 10
    if not valid_hop_limit:
        issues.append(
            AcquisitionIssue(
                "invalid_redirect_policy",
                "max_redirect_hops must be an integer from zero through ten",
                AcquisitionFailureCategory.CHECKPOINT,
            )
        )
        max_redirect_hops = 0
    if not isinstance(manifest, AcquisitionManifest):
        return [
            AcquisitionIssue(
                "invalid_manifest_type",
                "manifest has the wrong type",
                AcquisitionFailureCategory.CHECKPOINT,
            )
        ]
    for label, value in (
        ("policy_fingerprint", manifest.policy_fingerprint),
        ("discovery_manifest_sha256", manifest.discovery_manifest_sha256),
        ("selection_sha256", manifest.selection_sha256),
    ):
        if not _sha(value):
            issues.append(
                AcquisitionIssue(
                    "invalid_digest",
                    f"{label} must be lowercase SHA-256",
                    AcquisitionFailureCategory.CHECKPOINT,
                )
            )
    if not _stable(manifest.run_id) or manifest.schema_version != SCHEMA_VERSION:
        issues.append(
            AcquisitionIssue(
                "invalid_manifest_identity",
                "run_id or schema_version is invalid",
                AcquisitionFailureCategory.CHECKPOINT,
            )
        )
    collections = (
        manifest.selected_artifacts,
        manifest.attempts,
        manifest.artifacts,
        manifest.issues,
    )
    if any(not isinstance(items, tuple) for items in collections):
        return [
            *issues,
            AcquisitionIssue(
                "invalid_collection",
                "manifest collections must be tuples",
                AcquisitionFailureCategory.CHECKPOINT,
            ),
        ]
    selected: dict[str, SelectedArtifact] = {}
    for item in manifest.selected_artifacts:
        selection_errors = validate_selected_artifact(item)
        for error in selection_errors:
            issues.append(
                AcquisitionIssue("invalid_selection", error, AcquisitionFailureCategory.CHECKPOINT)
            )
        if isinstance(item, SelectedArtifact) and not selection_errors:
            if not _stable(item.selection_id):
                continue
            if item.selection_id in selected:
                issues.append(
                    AcquisitionIssue(
                        "duplicate_selection_id",
                        "selection_id is duplicated",
                        AcquisitionFailureCategory.CHECKPOINT,
                    )
                )
            selected[item.selection_id] = item
    attempts: dict[str, AcquisitionAttempt] = {}
    grouped: dict[str, list[AcquisitionAttempt]] = {}
    if selection_digest(tuple(selected.values())) != manifest.selection_sha256:
        issues.append(
            AcquisitionIssue(
                "selection_digest_mismatch",
                "selection digest does not match selected artifacts",
                AcquisitionFailureCategory.CHECKPOINT,
            )
        )
    for item in selected.values():
        if item.discovery_manifest_sha256 != manifest.discovery_manifest_sha256:
            issues.append(
                AcquisitionIssue(
                    "discovery_digest_mismatch",
                    "selection references a different discovery manifest",
                    AcquisitionFailureCategory.CHECKPOINT,
                )
            )
    for attempt in manifest.attempts:
        if not isinstance(attempt, AcquisitionAttempt):
            issues.append(
                AcquisitionIssue(
                    "invalid_attempt",
                    "attempt collection contains invalid member",
                    AcquisitionFailureCategory.CHECKPOINT,
                )
            )
            continue
        if (
            not _stable(attempt.attempt_id)
            or not _stable(attempt.artifact_request_id)
            or not _stable(attempt.source_occurrence_id)
        ):
            issues.append(
                AcquisitionIssue(
                    "invalid_attempt_id",
                    "attempt IDs must be stable strings",
                    AcquisitionFailureCategory.CHECKPOINT,
                )
            )
            continue
        if attempt.attempt_id in attempts:
            issues.append(
                AcquisitionIssue(
                    "duplicate_attempt_id",
                    "attempt_id is duplicated",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        attempts[attempt.attempt_id] = attempt
        grouped.setdefault(attempt.artifact_request_id, []).append(attempt)
        selected_request = selected.get(attempt.artifact_request_id)
        if (
            selected_request is None
            or attempt.source_occurrence_id != selected_request.source_occurrence_id
        ):
            issues.append(
                AcquisitionIssue(
                    "orphan_attempt",
                    "attempt request and source occurrence must match a selection",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if (
            selected_request is not None
            and attempt.requested_url != selected_request.requested_url
        ):
            issues.append(
                AcquisitionIssue(
                    "attempt_requested_url_mismatch",
                    "attempt requested URL must match its selected artifact",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if type(attempt.attempt_number) is not int or not 1 <= attempt.attempt_number <= 3:
            issues.append(
                AcquisitionIssue(
                    "invalid_attempt_number",
                    "attempt number must be 1 through 3",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if not isinstance(attempt.outcome, str) or attempt.outcome not in (
            "succeeded",
            "failed",
            "partial",
        ):
            issues.append(
                AcquisitionIssue(
                    "invalid_attempt_outcome",
                    "attempt outcome must be succeeded, failed, or partial",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if attempt.failure_category is not None and not isinstance(
            attempt.failure_category, AcquisitionFailureCategory
        ):
            issues.append(
                AcquisitionIssue(
                    "invalid_failure_category",
                    "failure_category is invalid",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        # Selection errors are found before any network attempt exists.
        if attempt.failure_category == AcquisitionFailureCategory.SELECTION:
            issues.append(
                AcquisitionIssue(
                    "attempt_has_selection_failure",
                    "attempt cannot have the selection failure category",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if attempt.http_status is not None and (
            type(attempt.http_status) is not int or not 100 <= attempt.http_status <= 599
        ):
            issues.append(
                AcquisitionIssue(
                    "invalid_http_status",
                    "HTTP status must be an integer from 100 through 599",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if type(attempt.entity_byte_count) is not int or attempt.entity_byte_count < 0:
            issues.append(
                AcquisitionIssue(
                    "invalid_byte_count",
                    "attempt byte count must be a nonnegative integer",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if type(attempt.body_complete) is not bool:
            issues.append(
                AcquisitionIssue(
                    "invalid_body_complete",
                    "body_complete must be a boolean",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        started, completed = (
            parse_utc_timestamp(attempt.started_at),
            parse_utc_timestamp(attempt.completed_at),
        )
        if started is None or completed is None or started > completed:
            issues.append(
                AcquisitionIssue(
                    "invalid_attempt_time",
                    "attempt timestamps are invalid or reversed",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if not validate_sec_url(attempt.requested_url) or (
            attempt.final_url is not None and not validate_sec_url(attempt.final_url)
        ):
            issues.append(
                AcquisitionIssue(
                    "invalid_attempt_url",
                    "attempt contains disallowed URL",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if not isinstance(attempt.redirect_observations, tuple):
            issues.append(
                AcquisitionIssue(
                    "invalid_redirects",
                    "redirect_observations must be a tuple",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
            redirect_observations: tuple[RedirectObservation, ...] = ()
        else:
            redirect_observations = attempt.redirect_observations
            if len(redirect_observations) > max_redirect_hops:
                issues.append(
                    AcquisitionIssue(
                        "redirect_hop_limit_exceeded",
                        "redirect chain exceeds configured hop limit",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
            previous_url = attempt.requested_url
            visited_urls: set[str] = set()
            for redirect in redirect_observations:
                if not isinstance(redirect, RedirectObservation):
                    issues.append(
                        AcquisitionIssue(
                            "invalid_redirect_observation",
                            "redirect collection contains an invalid member",
                            AcquisitionFailureCategory.CHECKPOINT,
                            attempt.artifact_request_id,
                            attempt.attempt_id,
                        )
                    )
                    continue
                if (
                    type(redirect.status_code) is not int
                    or redirect.status_code not in REDIRECT_STATUS_CODES
                    or not validate_sec_url(redirect.source_url)
                    or not validate_sec_url(redirect.target_url)
                ):
                    issues.append(
                        AcquisitionIssue(
                            "invalid_redirect_observation",
                            "redirect status and URLs are invalid",
                            AcquisitionFailureCategory.CHECKPOINT,
                            attempt.artifact_request_id,
                            attempt.attempt_id,
                        )
                    )
                    continue
                if redirect.source_url != previous_url:
                    issues.append(
                        AcquisitionIssue(
                            "redirect_chain_discontinuity",
                            "redirect source does not match preceding URL",
                            AcquisitionFailureCategory.CHECKPOINT,
                            attempt.artifact_request_id,
                            attempt.attempt_id,
                        )
                    )
                if redirect.target_url == redirect.source_url or (
                    redirect.target_url in visited_urls
                ):
                    issues.append(
                        AcquisitionIssue(
                            "redirect_loop",
                            "redirect chain contains a loop",
                            AcquisitionFailureCategory.CHECKPOINT,
                            attempt.artifact_request_id,
                            attempt.attempt_id,
                        )
                    )
                visited_urls.add(redirect.source_url)
                previous_url = redirect.target_url
            if redirect_observations and attempt.final_url != previous_url:
                issues.append(
                    AcquisitionIssue(
                        "redirect_final_url_mismatch",
                        "final URL does not match the terminal redirect target",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
            if (
                not redirect_observations
                and attempt.final_url is not None
                and attempt.final_url != attempt.requested_url
            ):
                issues.append(
                    AcquisitionIssue(
                        "final_url_without_redirect",
                        "final URL must equal the requested URL when no redirect is recorded",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
        if attempt.partial_entity_sha256 is not None and not _sha(attempt.partial_entity_sha256):
            issues.append(
                AcquisitionIssue(
                    "invalid_partial_hash",
                    "partial entity hash is invalid",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if not _valid_response_headers(attempt.response_headers):
            issues.append(
                AcquisitionIssue(
                    "invalid_headers",
                    "response headers must be string pairs",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if attempt.retry_after_raw is not None and not isinstance(attempt.retry_after_raw, str):
            issues.append(
                AcquisitionIssue(
                    "invalid_retry_after",
                    "retry_after_raw must be a string or null",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if attempt.diagnostic is not None and not isinstance(attempt.diagnostic, str):
            issues.append(
                AcquisitionIssue(
                    "invalid_diagnostic",
                    "diagnostic must be a string or null",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if attempt.retry_wait_seconds is not None and (
            not _finite_number(attempt.retry_wait_seconds)
            or attempt.retry_wait_seconds < 0
        ):
            issues.append(
                AcquisitionIssue(
                    "invalid_retry_wait",
                    "retry wait must be finite and nonnegative",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if (
            type(attempt.http_status) is int
            and not 200 <= attempt.http_status <= 299
            and attempt.failure_category != AcquisitionFailureCategory.HTTP
        ):
            issues.append(
                AcquisitionIssue(
                    "http_failure_category_mismatch",
                    "non-success HTTP status must retain the HTTP failure category",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if attempt.failure_category == AcquisitionFailureCategory.HTTP and (
            type(attempt.http_status) is not int or 200 <= attempt.http_status <= 299
        ):
            issues.append(
                AcquisitionIssue(
                    "http_failure_category_mismatch",
                    "HTTP failure requires a non-success HTTP status",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if (
            attempt.failure_category == AcquisitionFailureCategory.TRANSPORT
            and attempt.http_status is not None
        ):
            issues.append(
                AcquisitionIssue(
                    "transport_status_mismatch",
                    "transport failure cannot claim an HTTP status",
                    AcquisitionFailureCategory.CHECKPOINT,
                    attempt.artifact_request_id,
                    attempt.attempt_id,
                )
            )
        if attempt.outcome == "succeeded":
            if type(attempt.body_complete) is not bool or not attempt.body_complete:
                issues.append(
                    AcquisitionIssue(
                        "incomplete_success",
                        "successful attempt must have a complete body",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
            if type(attempt.http_status) is not int or not 200 <= attempt.http_status <= 299:
                issues.append(
                    AcquisitionIssue(
                        "invalid_success_status",
                        "successful attempt requires HTTP 2xx",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
            if not validate_sec_url(attempt.final_url):
                issues.append(
                    AcquisitionIssue(
                        "invalid_success_url",
                        "successful attempt requires a valid final URL",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
            if attempt.failure_category is not None:
                issues.append(
                    AcquisitionIssue(
                        "success_has_failure",
                        "successful attempt cannot have a failure category",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
            if attempt.partial_entity_sha256 is not None:
                issues.append(
                    AcquisitionIssue(
                        "success_has_partial_hash",
                        "successful attempt cannot have a partial entity hash",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
        elif attempt.outcome == "partial":
            if type(attempt.body_complete) is not bool or attempt.body_complete:
                issues.append(
                    AcquisitionIssue(
                        "invalid_partial_body",
                        "partial attempt must have an incomplete body",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
            if attempt.failure_category not in (
                AcquisitionFailureCategory.TRANSPORT,
                AcquisitionFailureCategory.RESPONSE_INVALID,
                AcquisitionFailureCategory.HTTP,
            ):
                issues.append(
                    AcquisitionIssue(
                        "invalid_partial_failure",
                        "partial attempt requires a transport or response failure",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
            if (
                type(attempt.entity_byte_count) is int
                and attempt.entity_byte_count > 0
                and not _sha(attempt.partial_entity_sha256)
            ):
                issues.append(
                    AcquisitionIssue(
                        "missing_partial_hash",
                        "partial entity bytes require their SHA-256 digest",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
        elif attempt.outcome == "failed":
            if attempt.failure_category is None:
                issues.append(
                    AcquisitionIssue(
                        "failed_without_category",
                        "failed attempt requires a failure category",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
            if attempt.failure_category == AcquisitionFailureCategory.TRANSPORT and (
                attempt.http_status is not None or attempt.body_complete is not False
            ):
                issues.append(
                    AcquisitionIssue(
                        "transport_failure_state_mismatch",
                        "transport failure cannot have an HTTP status or complete body",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
            if (
                attempt.failure_category == AcquisitionFailureCategory.TRANSPORT
                and type(attempt.entity_byte_count) is int
                and attempt.entity_byte_count > 0
            ):
                issues.append(
                    AcquisitionIssue(
                        "transport_partial_outcome_required",
                        "transport failures with retained bytes require partial outcome",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
            if attempt.outcome == "failed" and attempt.partial_entity_sha256 is not None:
                issues.append(
                    AcquisitionIssue(
                        "failed_has_partial_hash",
                        "failed attempts must use partial outcome when partial bytes are retained",
                        AcquisitionFailureCategory.CHECKPOINT,
                        attempt.artifact_request_id,
                        attempt.attempt_id,
                    )
                )
    for request_id, series in grouped.items():
        ordered = sorted(
            series, key=lambda item: item.attempt_number if type(item.attempt_number) is int else 0
        )
        numbers = [item.attempt_number for item in ordered]
        if numbers != list(range(1, len(numbers) + 1)):
            issues.append(
                AcquisitionIssue(
                    "invalid_attempt_sequence",
                    "attempt numbers must be contiguous from one",
                    AcquisitionFailureCategory.CHECKPOINT,
                    request_id,
                )
            )
        if all(type(number) is int for number in numbers) and len(numbers) != len(set(numbers)):
            issues.append(
                AcquisitionIssue(
                    "duplicate_attempt_number",
                    "attempt numbers must be unique per artifact request",
                    AcquisitionFailureCategory.CHECKPOINT,
                    request_id,
                )
            )
        times = [parse_utc_timestamp(item.started_at) for item in ordered]
        if any(
            a > b for a, b in zip(times, times[1:], strict=False) if a is not None and b is not None
        ):
            issues.append(
                AcquisitionIssue(
                    "invalid_attempt_chronology",
                    "attempts are not chronological",
                    AcquisitionFailureCategory.CHECKPOINT,
                    request_id,
                )
            )
        intervals = [
            (parse_utc_timestamp(item.started_at), parse_utc_timestamp(item.completed_at), item)
            for item in ordered
        ]
        if any(
            left_end is not None
            and right_start is not None
            and left_end > right_start
            for (_, left_end, _), (right_start, _, _) in zip(intervals, intervals[1:], strict=False)
        ):
            issues.append(
                AcquisitionIssue(
                    "overlapping_attempts",
                    "attempts for one artifact request must not overlap",
                    AcquisitionFailureCategory.CHECKPOINT,
                    request_id,
                )
            )
    artifact_ids: dict[str, set[tuple[str, str]]] = {}
    blob_paths: dict[str, str] = {}
    for artifact in manifest.artifacts:
        if not isinstance(artifact, AcquiredArtifact):
            issues.append(
                AcquisitionIssue(
                    "invalid_artifact",
                    "artifact collection contains invalid member",
                    AcquisitionFailureCategory.CHECKPOINT,
                )
            )
            continue
        if not _stable(artifact.artifact_request_id) or not _stable(artifact.source_occurrence_id):
            issues.append(
                AcquisitionIssue(
                    "invalid_artifact_id",
                    "artifact request and occurrence IDs must be stable",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
            continue
        if not _stable(artifact.artifact_id):
            issues.append(
                AcquisitionIssue(
                    "invalid_artifact_id",
                    "artifact_id must be a stable string",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
            continue
        if not _sha(artifact.entity_sha256):
            issues.append(
                AcquisitionIssue(
                    "invalid_artifact_identity",
                    "artifact entity hash must be lowercase SHA-256",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
            continue
        if (
            not isinstance(artifact.blob_relative_path, str)
            or not artifact.blob_relative_path
            or PurePosixPath(artifact.blob_relative_path).is_absolute()
            or ".." in PurePosixPath(artifact.blob_relative_path).parts
            or "\\" in artifact.blob_relative_path
        ):
            issues.append(
                AcquisitionIssue(
                    "invalid_blob_path",
                    "blob path must be a safe relative POSIX path",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
            continue
        if artifact.artifact_id != f"sha256:{artifact.entity_sha256}":
            issues.append(
                AcquisitionIssue(
                    "invalid_artifact_identity",
                    "artifact identity must use entity SHA-256",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
        if type(artifact.independently_verified) is not bool:
            issues.append(
                AcquisitionIssue(
                    "invalid_verification_flag",
                    "independently_verified must be a boolean",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
        for field_name in ("content_type", "content_encoding"):
            field_value = getattr(artifact, field_name)
            if field_value is not None and not isinstance(field_value, str):
                issues.append(
                    AcquisitionIssue(
                        "invalid_artifact_metadata",
                        f"{field_name} must be a string or null",
                        AcquisitionFailureCategory.CHECKPOINT,
                        artifact.artifact_request_id,
                    )
                )
        source_identity = (artifact.artifact_request_id, artifact.source_occurrence_id)
        previous_sources = artifact_ids.setdefault(artifact.artifact_id, set())
        if source_identity in previous_sources:
            issues.append(
                AcquisitionIssue(
                    "duplicate_artifact_id",
                    "artifact identity is repeated for the same request and source occurrence",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
        previous_sources.add(source_identity)
        if type(artifact.entity_byte_count) is not int or artifact.entity_byte_count < 0:
            issues.append(
                AcquisitionIssue(
                    "invalid_byte_count",
                    "artifact byte count must be nonnegative",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
        linked = (
            attempts.get(artifact.successful_attempt_id)
            if isinstance(artifact.successful_attempt_id, str)
            else None
        )
        if (
            linked is None
            or linked.outcome != "succeeded"
            or linked.body_complete is not True
            or linked.artifact_request_id != artifact.artifact_request_id
            or linked.source_occurrence_id != artifact.source_occurrence_id
            or linked.entity_byte_count != artifact.entity_byte_count
            or linked.final_url != artifact.final_url
        ):
            issues.append(
                AcquisitionIssue(
                    "orphan_artifact_attempt",
                    "artifact must reference its successful request attempt",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                    artifact.successful_attempt_id,
                )
            )
        selected_request = selected.get(artifact.artifact_request_id)
        if (
            selected_request is None
            or artifact.source_occurrence_id != selected_request.source_occurrence_id
        ):
            issues.append(
                AcquisitionIssue(
                    "orphan_artifact_source",
                    "artifact does not reference a selected occurrence",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
        if parse_utc_timestamp(artifact.persisted_at) is None or not validate_sec_url(
            artifact.final_url
        ):
            issues.append(
                AcquisitionIssue(
                    "invalid_artifact_metadata",
                    "artifact timestamp or URL is invalid",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
        previous_hash = blob_paths.get(artifact.blob_relative_path)
        if previous_hash is not None and previous_hash != artifact.entity_sha256:
            issues.append(
                AcquisitionIssue(
                    "conflicting_blob_path",
                    "blob path maps to conflicting hashes",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
        blob_paths[artifact.blob_relative_path] = artifact.entity_sha256
        expected_blob_path = f"blobs/sha256/{artifact.entity_sha256[:2]}/{artifact.entity_sha256}"
        if artifact.blob_relative_path != expected_blob_path:
            issues.append(
                AcquisitionIssue(
                    "invalid_content_addressed_path",
                    "blob path must be derived from entity SHA-256",
                    AcquisitionFailureCategory.CHECKPOINT,
                    artifact.artifact_request_id,
                )
            )
    for issue in manifest.issues:
        if (
            not isinstance(issue, AcquisitionIssue)
            or not _stable(issue.code)
            or not _stable(issue.message)
            or not isinstance(issue.category, AcquisitionFailureCategory)
        ):
            issues.append(
                AcquisitionIssue(
                    "invalid_issue",
                    "issue collection contains invalid member",
                    AcquisitionFailureCategory.CHECKPOINT,
                )
            )
            continue
        if issue.artifact_request_id is not None and not _stable(issue.artifact_request_id):
            issues.append(
                AcquisitionIssue(
                    "invalid_issue_reference",
                    "issue request reference must be a stable string",
                    AcquisitionFailureCategory.CHECKPOINT,
                )
            )
            continue
        if issue.attempt_id is not None and not _stable(issue.attempt_id):
            issues.append(
                AcquisitionIssue(
                    "invalid_issue_reference",
                    "issue attempt reference must be a stable string",
                    AcquisitionFailureCategory.CHECKPOINT,
                )
            )
            continue
        if issue.artifact_request_id is not None and issue.artifact_request_id not in selected:
            issues.append(
                AcquisitionIssue(
                    "orphan_issue_request",
                    "issue request reference is unknown",
                    AcquisitionFailureCategory.CHECKPOINT,
                )
            )
        if issue.attempt_id is not None and issue.attempt_id not in attempts:
            issues.append(
                AcquisitionIssue(
                    "orphan_issue_attempt",
                    "issue attempt reference is unknown",
                    AcquisitionFailureCategory.CHECKPOINT,
                )
            )
        elif issue.attempt_id is not None:
            referenced = attempts[issue.attempt_id]
            if referenced.artifact_request_id != issue.artifact_request_id:
                issues.append(
                    AcquisitionIssue(
                        "issue_attempt_request_mismatch",
                        "issue and referenced attempt must belong to the same request",
                        AcquisitionFailureCategory.CHECKPOINT,
                        issue.artifact_request_id,
                        issue.attempt_id,
                    )
                )
    return issues


def canonical_json(value: object) -> str:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    )


def policy_fingerprint(policy: AcquisitionPolicy) -> str:
    return hashlib.sha256(canonical_json(asdict(policy)).encode("utf-8")).hexdigest()


def selection_digest(items: tuple[SelectedArtifact, ...]) -> str:
    # Break selection_id ties on content so the digest never depends on input order.
    records = sorted(
        (asdict(item) for item in items),
        key=lambda item: (item["selection_id"], canonical_json(item)),
    )
    return hashlib.sha256(canonical_json(records).encode("utf-8")).hexdigest()


def manifest_digest(manifest: AcquisitionManifest) -> str:
    return hashlib.sha256(manifest_to_json(manifest).encode("utf-8")).hexdigest()


def manifest_to_json(manifest: AcquisitionManifest) -> str:
    payload = asdict(manifest)
    for name, key in (
        ("selected_artifacts", "selection_id"),
        ("attempts", "attempt_id"),
        ("artifacts", "artifact_id"),
        ("issues", "code"),
    ):
        # Sort keys can repeat (shared blobs, issue codes), so break ties on content.
        payload[name] = sorted(
            payload[name], key=lambda item: (item[key], canonical_json(item))
        )
    return canonical_json(payload)


def manifest_from_json(text: str) -> AcquisitionManifest:
    try:
        if json_nesting_exceeds_limit(text):
            raise ValueError(f"manifest JSON nesting exceeds {MAX_JSON_NESTING} levels")

        def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
            result: dict[str, object] = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate JSON object key")
                result[key] = value
            return result

        payload = json.loads(text, object_pairs_hook=unique_object)
        expected_top = {
            "schema_version",
            "run_id",
            "policy_fingerprint",
            "discovery_manifest_sha256",
            "selection_sha256",
            "selected_artifacts",
            "attempts",
            "artifacts",
            "issues",
        }
        if not isinstance(payload, dict) or set(payload) != expected_top:
            raise ValueError("manifest JSON has an invalid top-level structure")

        def record(item: object, fields: set[str], label: str) -> dict[str, object]:
            if not isinstance(item, dict) or set(item) != fields:
                raise ValueError(f"{label} has missing or unexpected fields")
            return item

        def string(value: object, label: str, *, optional: bool = False) -> str | None:
            if optional and value is None:
                return None
            if not isinstance(value, str):
                raise ValueError(f"{label} must be a string")
            return value

        def array(value: object, label: str) -> list[object]:
            if not isinstance(value, list):
                raise ValueError(f"{label} must be a JSON array")
            return value

        for key in (
            "schema_version",
            "run_id",
            "policy_fingerprint",
            "discovery_manifest_sha256",
            "selection_sha256",
        ):
            string(payload[key], key)
        selected_fields = {
            "selection_id",
            "discovery_manifest_sha256",
            "source_occurrence_id",
            "accession_number",
            "document_role",
            "requested_url",
            "discovery_request_observation_ids",
            "expected_content_type",
            "expected_byte_count",
        }
        selected: list[SelectedArtifact] = []
        for raw in array(payload["selected_artifacts"], "selected_artifacts"):
            item = record(raw, selected_fields, "selected artifact")
            for name in (
                "selection_id",
                "discovery_manifest_sha256",
                "source_occurrence_id",
                "accession_number",
                "document_role",
                "requested_url",
            ):
                string(item[name], name)
            obs = array(
                item["discovery_request_observation_ids"], "discovery_request_observation_ids"
            )
            if any(not isinstance(value, str) for value in obs):
                raise ValueError("discovery request IDs must be strings")
            if item["expected_content_type"] is not None and not isinstance(
                item["expected_content_type"], str
            ):
                raise ValueError("expected_content_type must be string or null")
            if (
                item["expected_byte_count"] is not None
                and type(item["expected_byte_count"]) is not int
            ):
                raise ValueError("expected_byte_count must be integer or null")
            selected.append(
                SelectedArtifact(**{**item, "discovery_request_observation_ids": tuple(obs)})
            )

        attempt_fields = {
            "attempt_id",
            "artifact_request_id",
            "source_occurrence_id",
            "attempt_number",
            "started_at",
            "completed_at",
            "requested_url",
            "final_url",
            "redirect_observations",
            "http_status",
            "response_headers",
            "entity_byte_count",
            "body_complete",
            "partial_entity_sha256",
            "outcome",
            "failure_category",
            "retry_after_raw",
            "retry_wait_seconds",
            "diagnostic",
        }
        attempts: list[AcquisitionAttempt] = []
        for raw in array(payload["attempts"], "attempts"):
            item = record(raw, attempt_fields, "attempt")
            for name in (
                "attempt_id",
                "artifact_request_id",
                "source_occurrence_id",
                "started_at",
                "completed_at",
                "requested_url",
                "outcome",
            ):
                string(item[name], name)
            for name in ("final_url", "partial_entity_sha256", "retry_after_raw", "diagnostic"):
                string(item[name], name, optional=True)
            if (
                type(item["attempt_number"]) is not int
                or type(item["entity_byte_count"]) is not int
                or type(item["body_complete"]) is not bool
            ):
                raise ValueError("attempt number, byte count, and body_complete have invalid types")
            if item["http_status"] is not None and type(item["http_status"]) is not int:
                raise ValueError("http_status must be integer or null")
            redirects = array(item["redirect_observations"], "redirect_observations")
            headers = array(item["response_headers"], "response_headers")
            redirect_observations: list[RedirectObservation] = []
            for raw_redirect in redirects:
                redirect = record(
                    raw_redirect,
                    {"status_code", "source_url", "target_url"},
                    "redirect observation",
                )
                if type(redirect["status_code"]) is not int:
                    raise ValueError("redirect status must be an integer")
                string(redirect["source_url"], "redirect source URL")
                string(redirect["target_url"], "redirect target URL")
                redirect_observations.append(RedirectObservation(**redirect))
            if any(
                not isinstance(pair, list)
                or len(pair) != 2
                or any(not isinstance(part, str) for part in pair)
                for pair in headers
            ):
                raise ValueError("response_headers must contain string pairs")
            category = item["failure_category"]
            if category is not None:
                category = AcquisitionFailureCategory(category)
            retry_wait = item["retry_wait_seconds"]
            if retry_wait is not None and type(retry_wait) not in (int, float):
                raise ValueError("retry_wait_seconds must be numeric or null")
            attempts.append(
                AcquisitionAttempt(
                    **{
                        **item,
                        "redirect_observations": tuple(redirect_observations),
                        "response_headers": tuple(tuple(pair) for pair in headers),
                        "failure_category": category,
                    }
                )
            )

        artifact_fields = {
            "artifact_id",
            "artifact_request_id",
            "source_occurrence_id",
            "successful_attempt_id",
            "blob_relative_path",
            "entity_sha256",
            "entity_byte_count",
            "final_url",
            "persisted_at",
            "content_type",
            "content_encoding",
            "independently_verified",
        }
        artifacts: list[AcquiredArtifact] = []
        for raw in array(payload["artifacts"], "artifacts"):
            item = record(raw, artifact_fields, "artifact")
            for name in (
                "artifact_id",
                "artifact_request_id",
                "source_occurrence_id",
                "successful_attempt_id",
                "blob_relative_path",
                "entity_sha256",
                "final_url",
                "persisted_at",
            ):
                string(item[name], name)
            if (
                type(item["entity_byte_count"]) is not int
                or type(item["independently_verified"]) is not bool
            ):
                raise ValueError("artifact byte count or verification flag has invalid type")
            for name in ("content_type", "content_encoding"):
                string(item[name], name, optional=True)
            artifacts.append(AcquiredArtifact(**item))

        issue_fields = {"code", "message", "category", "artifact_request_id", "attempt_id"}
        issues: list[AcquisitionIssue] = []
        for raw in array(payload["issues"], "issues"):
            item = record(raw, issue_fields, "issue")
            string(item["code"], "issue code")
            string(item["message"], "issue message")
            for name in ("artifact_request_id", "attempt_id"):
                string(item[name], name, optional=True)
            issues.append(
                AcquisitionIssue(
                    item["code"],
                    item["message"],
                    AcquisitionFailureCategory(item["category"]),
                    item["artifact_request_id"],
                    item["attempt_id"],
                )
            )
        manifest = AcquisitionManifest(
            payload["schema_version"],
            payload["run_id"],
            payload["policy_fingerprint"],
            payload["discovery_manifest_sha256"],
            payload["selection_sha256"],
            tuple(selected),
            tuple(attempts),
            tuple(artifacts),
            tuple(issues),
        )
        if validate_manifest(manifest):
            raise ValueError("manifest failed integrity validation")
        return manifest
    except (KeyError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        raise ValueError("manifest JSON contains malformed structures or field types") from exc
