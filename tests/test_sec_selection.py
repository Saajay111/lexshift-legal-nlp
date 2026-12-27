from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from lexshift.sec_acquisition_schema import AcquisitionFailureCategory
from lexshift.sec_discovery import (
    DiscoveryConfig,
    DiscoveryInput,
    DiscoveryInputKind,
    discover_from_inputs,
    discovery_to_manifest,
)
from lexshift.sec_manifest import validate_sec_manifest
from lexshift.sec_selection import build_selection_set, validate_selection_set

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "sec_discovery"
MASTER_FIXTURE = (FIXTURE_DIR / "master.idx").read_text(encoding="utf-8")
ACCESSION_FIXTURE = (FIXTURE_DIR / "accession-index.json").read_text(encoding="utf-8")
HEADER_FIXTURE = (FIXTURE_DIR / "header-page.html").read_text(encoding="utf-8")
ACCESSION = "0000000001-25-000001"
ACCESSION_TWO = "0000000002-25-000002"
MASTER_URL = "https://www.sec.gov/Archives/edgar/data/master.idx"


def _config() -> DiscoveryConfig:
    return DiscoveryConfig(
        start_date=date(2021, 1, 1),
        end_date=date(2025, 12, 31),
        discovery_timestamp="2025-02-01T12:00:00Z",
        issuer_cik_by_accession={ACCESSION: "0000000001", ACCESSION_TWO: "0000000002"},
    )


def _accession_url(accession: str) -> str:
    compact = accession.replace("-", "")
    cik = str(int(accession[:10]))
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{compact}/index.json"


def _header_url(accession: str) -> str:
    return _accession_url(accession).replace("index.json", f"{accession}-index-headers.html")


def _single_manifest():
    result = discover_from_inputs(
        (
            DiscoveryInput(
                DiscoveryInputKind.MASTER_INDEX,
                MASTER_URL,
                "2025-02-01T12:00:00Z",
                text=MASTER_FIXTURE,
                source_id="master-fixture",
            ),
            DiscoveryInput(
                DiscoveryInputKind.ACCESSION_INDEX,
                _accession_url(ACCESSION),
                "2025-02-01T12:00:00Z",
                text=ACCESSION_FIXTURE,
                source_id="accession-fixture",
                accession_number=ACCESSION,
            ),
            DiscoveryInput(
                DiscoveryInputKind.HEADER_PAGE,
                _header_url(ACCESSION),
                "2025-02-01T12:00:00Z",
                text=HEADER_FIXTURE,
                source_id="header-fixture",
                accession_number=ACCESSION,
            ),
        ),
        _config(),
    )
    assert result.errors == ()
    manifest, conversion_issues = discovery_to_manifest(result)
    assert conversion_issues == ()
    assert validate_sec_manifest(manifest) == []
    return manifest


def _two_occurrence_manifest():
    master = "\n".join(
        (
            "CIK|Company Name|Form Type|Date Filed|Filename",
            "-" * 80,
            "0000000001|Synthetic Issuer|8-K|2025-01-03|"
            "edgar/data/0000000001/0000000001-25-000001.txt",
            "0000000002|Synthetic Issuer Two|8-K|2025-01-04|"
            "edgar/data/0000000002/0000000002-25-000002.txt",
            "",
        )
    )
    result = discover_from_inputs(
        (
            DiscoveryInput(
                DiscoveryInputKind.MASTER_INDEX,
                MASTER_URL,
                "2025-02-01T12:00:00Z",
                text=master,
                source_id="master-two-fixture",
            ),
            *(
                DiscoveryInput(
                    DiscoveryInputKind.ACCESSION_INDEX,
                    _accession_url(accession),
                    "2025-02-01T12:00:00Z",
                    text=ACCESSION_FIXTURE.replace(
                        "000000000125000001", accession.replace("-", "")
                    ).replace("/data/1", f"/data/{int(accession[:10])}"),
                    source_id=f"accession-{accession}",
                    accession_number=accession,
                )
                for accession in (ACCESSION, ACCESSION_TWO)
            ),
            *(
                DiscoveryInput(
                    DiscoveryInputKind.HEADER_PAGE,
                    _header_url(accession),
                    "2025-02-01T12:00:00Z",
                    text=HEADER_FIXTURE.replace(ACCESSION, accession)
                    .replace("KEY:\t\t\t0000000001", f"KEY:\t\t\t{accession[:10]}")
                    .replace("20250103", filed),
                    source_id=f"header-{accession}",
                    accession_number=accession,
                )
                for accession, filed in ((ACCESSION, "20250103"), (ACCESSION_TWO, "20250104"))
            ),
        ),
        _config(),
    )
    assert result.errors == ()
    manifest, conversion_issues = discovery_to_manifest(result)
    assert conversion_issues == ()
    assert validate_sec_manifest(manifest) == []
    assert len(manifest.exhibits) == 2
    return manifest


def _built(manifest=None):
    manifest = manifest or _single_manifest()
    return build_selection_set(
        manifest,
        (manifest.exhibits[0].occurrence_id,),
    )


def test_valid_discovery_to_selection_conversion_is_deterministic() -> None:
    manifest = _single_manifest()
    occurrence_id = manifest.exhibits[0].occurrence_id
    first = build_selection_set(manifest, (occurrence_id,))
    second = build_selection_set(manifest, (occurrence_id,))

    assert first.valid
    assert first.selections == second.selections
    assert first.selection_sha256 == second.selection_sha256
    selection = first.selections[0]
    occurrence = manifest.exhibits[0]
    assert selection.source_occurrence_id == occurrence.occurrence_id
    assert selection.accession_number == occurrence.accession_number
    assert selection.requested_url == occurrence.source_url
    assert selection.document_role == "exhibit_candidate"
    assert selection.discovery_request_observation_ids == occurrence.provenance_ids


def test_unknown_occurrence_is_rejected() -> None:
    manifest = _single_manifest()
    result = validate_selection_set(
        manifest,
        (replace(_built(manifest).selections[0], source_occurrence_id="unknown"),),
    )
    assert "unknown_source_occurrence" in {issue.code for issue in result.issues}


@pytest.mark.parametrize(
    ("change", "expected_code"),
    [
        ({"accession_number": ACCESSION_TWO}, "accession_number_mismatch"),
        (
            {"requested_url": "https://www.sec.gov/Archives/edgar/data/arbitrary.htm"},
            "requested_url_mismatch",
        ),
        ({"requested_url": "https://evil.example/document.htm"}, "invalid_selection"),
        ({"document_role": "primary"}, "document_role_mismatch"),
        (
            {"discovery_request_observation_ids": ("unknown-observation",)},
            "unknown_request_observation",
        ),
    ],
)
def test_selection_fields_must_match_discovery_occurrence(
    change: dict[str, object], expected_code: str
) -> None:
    manifest = _single_manifest()
    selection = replace(_built(manifest).selections[0], **change)
    result = validate_selection_set(manifest, (selection,))
    assert expected_code in {issue.code for issue in result.issues}


def test_request_observation_from_another_occurrence_is_rejected() -> None:
    manifest = _two_occurrence_manifest()
    first, second = manifest.exhibits
    first_selection = build_selection_set(manifest, (first.occurrence_id,)).selections[0]
    other_selection = build_selection_set(manifest, (second.occurrence_id,)).selections[0]
    contradictory = replace(
        first_selection,
        discovery_request_observation_ids=other_selection.discovery_request_observation_ids,
    )
    result = validate_selection_set(manifest, (contradictory,))
    assert "request_observation_not_associated" in {issue.code for issue in result.issues}


def test_discovery_manifest_digest_mismatch_is_rejected() -> None:
    manifest = _single_manifest()
    selection = replace(_built(manifest).selections[0], discovery_manifest_sha256="0" * 64)
    result = validate_selection_set(manifest, (selection,))
    assert "discovery_manifest_digest_mismatch" in {issue.code for issue in result.issues}


def test_duplicate_and_contradictory_selections_are_rejected() -> None:
    manifest = _single_manifest()
    selection = _built(manifest).selections[0]
    duplicate = replace(
        selection,
        selection_id="a-second-id",
        requested_url="https://www.sec.gov/Archives/edgar/data/other.htm",
    )
    result = validate_selection_set(manifest, (selection, duplicate))
    codes = {issue.code for issue in result.issues}
    assert "duplicate_source_occurrence" in codes
    assert "contradictory_selection" in codes

    duplicate_id = validate_selection_set(manifest, (selection, selection))
    assert "duplicate_selection_id" in {issue.code for issue in duplicate_id.issues}


def test_empty_selection_set_is_rejected() -> None:
    manifest = _single_manifest()
    assert "empty_selection_set" in {
        issue.code for issue in validate_selection_set(manifest, ()).issues
    }
    assert "empty_selection_set" in {
        issue.code for issue in build_selection_set(manifest, ()).issues
    }


@pytest.mark.parametrize(
    "manifest",
    [
        object(),
        replace(
            _single_manifest(),
            schema_version="invalid-version",
        ),
        replace(
            _single_manifest(),
            exhibits=(),
            request_observations=(),
        ),
        replace(_single_manifest(), exhibits=(object(),)),
    ],
)
def test_malformed_or_invalid_discovery_manifests_are_rejected(manifest: object) -> None:
    result = validate_selection_set(manifest, ())
    assert result.issues
    assert result.selection_sha256 is None


def test_selection_output_sorts_by_selection_id() -> None:
    manifest = _two_occurrence_manifest()
    occurrences = tuple(item.occurrence_id for item in manifest.exhibits)
    ids = {occurrences[0]: "z-request", occurrences[1]: "a-request"}
    result = build_selection_set(manifest, occurrences, selection_id_by_occurrence=ids)
    reverse = build_selection_set(
        manifest, tuple(reversed(occurrences)), selection_id_by_occurrence=ids
    )
    assert result.valid
    assert [item.selection_id for item in result.selections] == ["a-request", "z-request"]
    assert reverse.selections == result.selections
    assert reverse.selection_sha256 == result.selection_sha256


def test_selection_failures_use_the_selection_category() -> None:
    manifest = _single_manifest()
    selection = _built(manifest).selections[0]
    results = (
        validate_selection_set(object(), (selection,)),
        validate_selection_set(manifest, "not-a-collection"),
        validate_selection_set(manifest, ()),
        validate_selection_set(manifest, (object(),)),
        validate_selection_set(manifest, (selection, selection)),
        validate_selection_set(manifest, (replace(selection, document_role="primary"),)),
        validate_selection_set(manifest, (replace(selection, document_role="unknown"),)),
        validate_selection_set(
            manifest, (replace(selection, discovery_manifest_sha256="0" * 64),)
        ),
        validate_selection_set(
            manifest, (replace(selection, discovery_request_observation_ids=("unknown",)),)
        ),
        build_selection_set(manifest, ("unknown",)),
        build_selection_set(manifest, ()),
    )
    for result in results:
        assert result.issues
        assert {issue.category for issue in result.issues} == {
            AcquisitionFailureCategory.SELECTION
        }
