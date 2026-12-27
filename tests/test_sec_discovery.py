import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from sec_synthetic import header_document, header_page

from lexshift.sec_discovery import (
    DiscoveryConfig,
    DiscoveryInput,
    DiscoveryInputKind,
    DocumentReason,
    DocumentRole,
    FilingReason,
    ReasonCount,
    discover_from_inputs,
    discovery_to_manifest,
    resume_discovery,
)
from lexshift.sec_manifest import manifest_to_json, validate_sec_manifest
from lexshift.sec_schema import FailureCategory, RequestOutcome

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "sec_discovery"
MASTER_FIXTURE = (FIXTURE_DIR / "master.idx").read_text(encoding="utf-8")
ACCESSION_FIXTURE = (FIXTURE_DIR / "accession-index.json").read_text(
    encoding="utf-8"
)
HEADER_FIXTURE = (FIXTURE_DIR / "header-page.html").read_text(encoding="utf-8")
DISCOVERY_TIMESTAMP = "2025-02-01T12:00:00Z"
ACCESSION = "0000000001-25-000001"
MASTER_URL = "https://example.com/master.idx"
ACCESSION_URL = (
    "https://example.com/Archives/edgar/data/0000000001/"
    "000000000125000001/index.json"
)
HEADER_URL = ACCESSION_URL.replace("index.json", f"{ACCESSION}-index-headers.html")


def _config(**updates: object) -> DiscoveryConfig:
    values = {
        "start_date": date(2021, 1, 1),
        "end_date": date(2025, 12, 31),
        "discovery_timestamp": DISCOVERY_TIMESTAMP,
        "issuer_cik_by_accession": {ACCESSION: "0000000001"},
    }
    values.update(updates)
    return DiscoveryConfig(**values)


def _master_input(
    text: str = MASTER_FIXTURE,
    *,
    url: str = MASTER_URL,
    source_id: str = "master-fixture",
) -> DiscoveryInput:
    return DiscoveryInput(
        kind=DiscoveryInputKind.MASTER_INDEX,
        requested_url=url,
        retrieved_at=DISCOVERY_TIMESTAMP,
        text=text,
        source_id=source_id,
    )


def _accession_input(
    text: str = ACCESSION_FIXTURE,
    *,
    url: str = ACCESSION_URL,
    source_id: str = "accession-fixture",
    accession_number: str | None = ACCESSION,
    source_path: str | None = None,
) -> DiscoveryInput:
    return DiscoveryInput(
        kind=DiscoveryInputKind.ACCESSION_INDEX,
        requested_url=url,
        retrieved_at=DISCOVERY_TIMESTAMP,
        text=text,
        source_id=source_id,
        source_path=source_path,
        accession_number=accession_number,
    )


def _header_input(
    text: str = HEADER_FIXTURE,
    *,
    url: str = HEADER_URL,
    accession_number: str | None = ACCESSION,
) -> DiscoveryInput:
    return DiscoveryInput(
        kind=DiscoveryInputKind.HEADER_PAGE,
        requested_url=url,
        retrieved_at=DISCOVERY_TIMESTAMP,
        text=text,
        source_id="header-fixture",
        accession_number=accession_number,
    )


def _master_text(
    *,
    cik: str = "0000000001",
    form: str = "8-K",
    filing_date: str = "2025-01-03",
    path: str = (
        "edgar/data/0000000001/0000000001-25-000001.txt"
    ),
) -> str:
    return "\n".join(
        (
            "CIK|Company Name|Form Type|Date Filed|Filename",
            "-" * 80,
            "|".join((cik, "Synthetic Issuer", form, filing_date, path)),
            "",
        )
    )


def _index_json(*items: object, directory: str = "000000000125000001") -> str:
    name = f"/Archives/edgar/data/1/{directory}"
    return json.dumps({"directory": {"name": name, "item": list(items)}})


def _request_ids_by_kind(result) -> tuple[str, ...]:
    """Request IDs in the order in which a filing lists them."""
    kinds = {item.observation_id: item.kind for item in result.completed_request_metadata}
    order = list(DiscoveryInputKind)
    return tuple(sorted(kinds, key=lambda value: order.index(kinds[value])))


def _codes(result) -> set[str]:
    return {issue.code for issue in result.errors}


def _warning_codes(result) -> set[str]:
    return {issue.code for issue in result.warnings}


def test_valid_discovery_and_manifest_conversion() -> None:
    result = discover_from_inputs(
        (_master_input(), _accession_input(), _header_input()),
        _config(),
    )

    assert result.errors == ()
    assert result.warnings == ()
    assert len(result.filings) == 1
    assert result.filings[0].issuer_cik == "0000000001"
    assert len(result.requests) == 3
    assert result.filings[0].candidate.filing.provenance_ids == _request_ids_by_kind(result)
    assert [document.role for document in result.documents] == [
        DocumentRole.PRIMARY,
        DocumentRole.EXHIBIT_CANDIDATE,
    ]
    assert result.documents[1].source_url == (
        "https://example.com/Archives/edgar/data/0000000001/"
        "000000000125000001/exhibit-10.htm"
    )

    manifest, issues = discovery_to_manifest(result)
    assert not issues
    assert validate_sec_manifest(manifest) == []
    assert len(manifest.exhibits) == 1
    assert manifest.exhibits[0].document_type == "EX-10.1"


def test_duplicate_and_conflicting_filing_metadata_are_reported() -> None:
    duplicate = discover_from_inputs(
        (
            _master_input(),
            _master_input(url="https://example.com/second-master.idx"),
        ),
        _config(),
    )
    assert "DUPLICATE_FILING" in _warning_codes(duplicate)

    conflict = discover_from_inputs(
        (
            _master_input(),
            _master_input(
                text=_master_text(form="10-K"),
                url="https://example.com/conflicting-master.idx",
            ),
        ),
        _config(),
    )
    assert "CONFLICTING_FILING_METADATA" in _codes(conflict)


def _rows_input(*rows: str, url: str = MASTER_URL) -> DiscoveryInput:
    header = "CIK|Company Name|Form Type|Date Filed|Filename"
    return _master_input(text="\n".join((header, *rows, "")), url=url)


def _row(
    cik: str = "1",
    name: str = "A Co",
    form: str = "8-K",
    filed: str = "2025-01-03",
    accession: str = ACCESSION,
) -> str:
    return f"{cik}|{name}|{form}|{filed}|edgar/data/{cik}/{accession}.txt"


def test_one_filing_under_several_ciks_keeps_rows_and_every_registrant() -> None:
    rows = (_row(cik="22", name="B Co"), _row(cik="3", name="A Co"))
    result = discover_from_inputs((_rows_input(*rows),), _config())

    assert result.errors == ()
    assert result.warnings == ()
    assert result.held_filings == ()
    assert {item.candidate.raw_row for item in result.filings} == set(rows)

    manifest, issues = discovery_to_manifest(result)
    assert issues == ()
    assert len(manifest.filings) == 1
    names = {item.registrant_id: item.name for item in manifest.registrants}
    assert [names[value] for value in manifest.filings[0].registrant_ids] == ["A Co", "B Co"]


def test_real_quarterly_sample_joins_the_filing_listed_under_two_ciks() -> None:
    text = (Path(__file__).parent / "fixtures" / "sec_real" / "master.idx").read_text(
        encoding="utf-8"
    )
    config = _config(
        start_date=date(1993, 10, 1),
        end_date=date(1993, 12, 31),
        filing_forms=("10-k", "10-k/a", "10-q", "8-k", "sc 13d/a"),
        issuer_cik_by_accession={},
    )
    result = discover_from_inputs((_master_input(text=text),), config)
    manifest, issues = discovery_to_manifest(result)

    assert result.errors == ()
    assert result.held_filings == ()
    assert issues == ()
    assert len(result.filings) == 14
    assert len(manifest.filings) == 13
    shared = [item for item in manifest.filings if len(item.registrant_ids) > 1]
    ciks = {item.registrant_id: item.cik for item in manifest.registrants}
    assert [item.accession_number for item in shared] == ["0001021408-01-503754"]
    assert [ciks[value] for value in shared[0].registrant_ids] == ["895421", "909465"]
    # CIK 60512 filed three times but is one registrant.
    assert list(ciks.values()).count("60512") == 1
    assert result.counts_by_reason == (
        ReasonCount(FilingReason.OUT_OF_SCOPE_FORM, "row", 6),
    )


def test_company_with_several_filings_is_one_registrant_with_its_latest_name() -> None:
    rows = (
        _row(name="New Co", filed="2025-03-01", accession="0000000001-25-000001"),
        _row(name="Old Co", filed="2025-01-01", accession="0000000001-25-000002"),
        _row(cik="0000000001", name="Old Co", filed="2025-02-01",
             accession="0000000001-25-000003"),
    )
    for ordered in (rows, rows[::-1]):
        result = discover_from_inputs((_rows_input(*ordered),), _config())
        assert result.errors == ()
        renamed = [i for i in result.warnings if i.code == "REGISTRANT_NAME_CHANGED"]
        assert len(renamed) == 1
        assert "0000000001" in renamed[0].message

        manifest, issues = discovery_to_manifest(result)
        assert issues == ()
        assert [item.name for item in manifest.registrants] == ["New Co"]
        assert len(manifest.filings) == 3


def test_two_names_for_one_cik_on_one_filing_warn_and_use_the_latest_source() -> None:
    older = replace(
        _rows_input(_row(name="Old Co"), url="https://example.com/z.idx"),
        retrieved_at="2025-01-31T23:30:00-05:00",
    )
    # Earlier as text, but the later instant once the offsets are applied.
    newer = replace(
        _rows_input(_row(cik="0000000001", name="New Co"), url="https://example.com/a.idx"),
        retrieved_at="2025-02-01T05:00:00Z",
    )
    for inputs in ((older, newer), (newer, older)):
        result = discover_from_inputs(inputs, _config())
        assert result.errors == ()
        assert result.held_filings == ()
        assert [issue.code for issue in result.warnings] == ["REGISTRANT_NAMES_DIFFER"]
        assert "'New Co'" in result.warnings[0].message
        assert "'Old Co'" in result.warnings[0].message
        assert result.warnings[0].raw_record == ACCESSION
        assert {item.candidate.registrant.name for item in result.filings} == {
            "Old Co",
            "New Co",
        }

        manifest, issues = discovery_to_manifest(result)
        assert issues == ()
        assert [item.name for item in manifest.registrants] == ["New Co"]
        assert len(manifest.filings) == 1

    resumed = resume_discovery(
        discover_from_inputs((newer,), _config()), (older,), _config()
    )
    assert resumed == discover_from_inputs((older, newer), _config())


def test_two_names_in_one_file_use_the_last_line() -> None:
    names = [f"Name {number}" for number in range(11)]
    result = discover_from_inputs(
        (_rows_input(*(_row(name=name) for name in names)),), _config()
    )
    assert result.errors == ()
    manifest, _ = discovery_to_manifest(result)
    assert [item.name for item in manifest.registrants] == ["Name 10"]


@pytest.mark.parametrize(
    ("second_row", "reasons"),
    [
        (_row(cik="2", form="10-K"), (FilingReason.FORM_TYPE_CONFLICT,)),
        (_row(cik="2", filed="2025-01-04"), (FilingReason.FILING_DATE_CONFLICT,)),
        (
            _row().replace("edgar/data/1/", "edgar/data/7/"),
            (FilingReason.ARCHIVE_PATH_CONFLICT,),
        ),
        # The second row is out of scope, but it still contradicts the first.
        (_row(cik="2", form="SC 13D/A"), (FilingReason.FORM_TYPE_CONFLICT,)),
        (_row(cik="2", filed="2019-01-03"), (FilingReason.FILING_DATE_CONFLICT,)),
        (
            _row(form="10-K", filed="2025-01-04"),
            (FilingReason.FILING_DATE_CONFLICT, FilingReason.FORM_TYPE_CONFLICT),
        ),
    ],
)
def test_contradictory_rows_hold_the_filing_back_with_reasons(
    second_row: str, reasons: tuple[FilingReason, ...]
) -> None:
    kept = _row(cik="5", name="Kept Co", accession="0000000005-25-000009")
    result = discover_from_inputs(
        (_rows_input(_row(), second_row, kept), _accession_input(), _header_input()),
        _config(),
    )

    assert [(item.accession_number, item.reasons) for item in result.held_filings] == [
        (ACCESSION, reasons)
    ]
    conflicts = [i for i in result.errors if i.code == "CONFLICTING_FILING_METADATA"]
    assert len(conflicts) == 1
    assert all(reason in conflicts[0].message for reason in reasons)
    # Nothing disappears: both rows and the listed documents are still in the result.
    all_rows = {item.candidate.raw_row for item in result.filings}
    assert len(all_rows) + len(result.out_of_scope_rows) == 3
    assert len(result.documents) == 2
    held_counts = {item.reason: item.count for item in result.counts_by_reason
                   if item.unit == "filing"}
    assert held_counts == dict.fromkeys(reasons, 1)
    assert {document.reason for document in result.documents} == {DocumentReason.FILING_HELD}
    assert ReasonCount(DocumentReason.FILING_HELD, "document", 2) in result.counts_by_reason

    manifest, issues = discovery_to_manifest(result)
    assert [item.accession_number for item in manifest.filings] == ["0000000005-25-000009"]
    assert [item.name for item in manifest.registrants] == ["Kept Co"]
    assert manifest.exhibits == ()
    assert {issue.code for issue in issues} == {
        "MANIFEST_CONFLICTING_FILING",
        "MANIFEST_EXHIBIT_FILING_HELD",
    }


def test_out_of_scope_rows_are_kept_and_counted_by_reason() -> None:
    result = discover_from_inputs(
        (
            _rows_input(
                _row(),
                _row(accession="0000000001-20-000001", filed="2020-12-31"),
                _row(accession="0000000001-25-000002", form="4"),
                _row(accession="0000000001-25-000003", form="4"),
            ),
        ),
        _config(),
    )

    assert len(result.filings) == 1
    assert [(row.accession_number, row.reason) for row in result.out_of_scope_rows] == [
        ("0000000001-20-000001", FilingReason.OUT_OF_SCOPE_DATE),
        ("0000000001-25-000002", FilingReason.OUT_OF_SCOPE_FORM),
        ("0000000001-25-000003", FilingReason.OUT_OF_SCOPE_FORM),
    ]
    assert result.held_filings == ()
    assert result.counts_by_reason == (
        ReasonCount(FilingReason.OUT_OF_SCOPE_DATE, "row", 1),
        ReasonCount(FilingReason.OUT_OF_SCOPE_FORM, "row", 2),
    )


def test_resume_gives_the_same_filings_reasons_and_counts_as_one_run() -> None:
    first = _rows_input(
        _row(), _row(cik="9", name="Old", accession="0000000009-25-000001"),
        _row(accession="0000000001-25-000004", form="4"),
    )
    second = _rows_input(
        _row(cik="2", form="SC 13D/A"),
        _row(cik="9", name="New", filed="2025-02-01", accession="0000000009-25-000002"),
        url="https://example.com/second.idx",
    )
    fresh = discover_from_inputs((first, second), _config())
    resumed = resume_discovery(
        discover_from_inputs((first,), _config()), (second,), _config()
    )

    assert resumed == fresh
    assert len(resumed.held_filings) == 1
    assert resumed.counts_by_reason == fresh.counts_by_reason
    assert discovery_to_manifest(resumed) == discovery_to_manifest(fresh)
    assert resume_discovery(resumed, (), _config()) == resumed


@pytest.mark.parametrize("value", [[], (object(),)])
def test_resume_rejects_malformed_out_of_scope_rows(value: object) -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    resumed = resume_discovery(
        replace(previous, out_of_scope_rows=value), (), _config()
    )
    assert _codes(resumed) <= {
        "INVALID_CHECKPOINT_COLLECTION",
        "INVALID_CHECKPOINT_MEMBER",
    }
    assert resumed.errors


def test_malformed_filing_and_conflicting_accession_are_structured() -> None:
    malformed = discover_from_inputs(
        (
            _master_input(
                text=_master_text(
                    path="edgar/data/0000000001/C:/0000000001-25-000001.txt"
                )
            ),
        ),
        _config(),
    )
    assert "INVALID_ARCHIVE_PATH" in _codes(malformed)

    mismatch = discover_from_inputs(
        (
            _master_input(),
            _accession_input(
                text=_index_json(
                    {"name": "filing.htm", "sequence": "1"},
                    directory="000000000125000002",
                )
            ),
        ),
        _config(),
    )
    assert "ACCESSION_MISMATCH" in _codes(mismatch)


def test_partial_accession_failure_and_missing_exhibits_are_preserved() -> None:
    failed = DiscoveryInput(
        kind=DiscoveryInputKind.ACCESSION_INDEX,
        requested_url=ACCESSION_URL,
        retrieved_at=DISCOVERY_TIMESTAMP,
        outcome=RequestOutcome.FAILED,
        http_status=None,
        failure_category=FailureCategory.FILING_INDEX_UNAVAILABLE,
        source_id="failed-accession",
        accession_number=ACCESSION,
    )
    result = discover_from_inputs((_master_input(), failed), _config())
    assert len(result.filings) == 1
    assert "REQUEST_FAILED" in _codes(result)
    assert len(result.requests) == 2
    assert result.filings[0].request_observation_ids == _request_ids_by_kind(result)
    manifest, issues = discovery_to_manifest(result)
    assert not issues
    assert validate_sec_manifest(manifest) == []

    missing = discover_from_inputs(
        (
            _master_input(),
            _accession_input(text=_index_json({"name": "filing.htm"})),
            _header_input(header_page(header_document("8-K", "1", "filing.htm"))),
        ),
        _config(),
    )
    assert "MISSING_EXHIBITS" in _warning_codes(missing)


def test_invalid_url_and_duplicate_exhibit_filenames_are_reported() -> None:
    invalid = discover_from_inputs(
        (
            DiscoveryInput(
                kind=DiscoveryInputKind.MASTER_INDEX,
                requested_url="https://example.com/\x00bad",
                retrieved_at=DISCOVERY_TIMESTAMP,
                text=MASTER_FIXTURE,
            ),
        ),
        _config(),
    )
    assert "INVALID_REQUEST_URL" in _codes(invalid)

    duplicate = discover_from_inputs(
        (
            _master_input(),
            _accession_input(
                text=_index_json(
                    {"name": "filing.htm", "sequence": "1"},
                    {"name": "same.htm", "sequence": "2"},
                    {"name": "same.htm", "sequence": "3"},
                )
            ),
        ),
        _config(),
    )
    assert "DUPLICATE_LISTED_FILENAME" in _warning_codes(duplicate)
    assert len(duplicate.documents) == 3
    assert duplicate.documents[1].occurrence.document_occurrence_id != (
        duplicate.documents[2].occurrence.document_occurrence_id
    )


def test_missing_sequence_prevents_manifest_exhibit_conversion() -> None:
    result = discover_from_inputs(
        (
            _master_input(),
            _header_input(
                header_page(
                    header_document("8-K", "1", "filing.htm"),
                    header_document("EX-10.1", None, "exhibit.htm"),
                )
            ),
        ),
        _config(),
    )
    manifest, issues = discovery_to_manifest(result)
    assert "MANIFEST_MISSING_SEQUENCE" in {issue.code for issue in issues}
    assert len(manifest.exhibits) == 0


def test_only_ex_typed_documents_become_manifest_exhibits() -> None:
    result = discover_from_inputs(
        (
            _master_input(),
            _header_input(
                header_page(
                    header_document("8-K", "1", "main.htm"),
                    header_document("EX-10.1", "2", "exhibit.htm"),
                    header_document("GRAPHIC", "3", "picture.jpg"),
                    header_document("COVER", "4", "cover.htm"),
                    header_document("8-K", "5", "second.htm"),
                )
            ),
        ),
        _config(),
    )
    manifest, issues = discovery_to_manifest(result)
    assert [item.filename for item in manifest.exhibits] == ["exhibit.htm"]
    assert issues == ()
    assert [document.role for document in result.documents] == [
        DocumentRole.PRIMARY,
        DocumentRole.EXHIBIT_CANDIDATE,
        DocumentRole.OTHER,
        DocumentRole.OTHER,
        DocumentRole.OTHER,
    ]


def test_deterministic_rerun_and_resume_from_checkpoint() -> None:
    inputs = (_master_input(), _accession_input(), _header_input())
    first = discover_from_inputs(inputs, _config())
    second = discover_from_inputs(inputs, _config())
    assert first == second

    previous = discover_from_inputs((_master_input(),), _config())
    resumed = resume_discovery(previous, inputs[1:], _config())
    assert len(resumed.documents) == 2
    assert len(resumed.filings[0].request_observation_ids) == 3
    manifest, issues = discovery_to_manifest(resumed)
    assert not issues
    assert validate_sec_manifest(manifest) == []

    empty_resume = resume_discovery(resumed, (), _config())
    assert empty_resume == resumed


def test_resume_classifies_documents_against_checkpoint_filings() -> None:
    pending = (_accession_input(), _header_input())
    fresh = discover_from_inputs((_master_input(), *pending), _config())
    previous = discover_from_inputs((_master_input(),), _config())
    resumed = resume_discovery(previous, pending, _config())

    assert [document.role for document in resumed.documents] == [
        DocumentRole.PRIMARY,
        DocumentRole.EXHIBIT_CANDIDATE,
    ]
    assert "ORPHAN_ACCESSION_INDEX" not in _codes(resumed)
    assert "MISSING_PRIMARY_DOCUMENT" not in _warning_codes(resumed)
    assert resumed == fresh
    assert discovery_to_manifest(resumed) == discovery_to_manifest(fresh)


def test_resume_still_reports_accession_index_without_any_filing() -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    orphan = _accession_input(
        text=_index_json(
            {"name": "filing.htm", "sequence": "1"},
            directory="000000000125000002",
        ),
        url="https://example.com/orphan/index.json",
        accession_number="0000000001-25-000002",
    )
    resumed = resume_discovery(previous, (orphan,), _config())
    assert "ORPHAN_ACCESSION_INDEX" in _codes(resumed)
    assert len(resumed.filings) == 1


def test_equivalent_request_permutations_are_deterministic() -> None:
    first = discover_from_inputs(
        (
            _master_input(url="https://example.com/a"),
            _master_input(url="https://example.com/b"),
        ),
        _config(),
    )
    second = discover_from_inputs(
        (
            _master_input(url="https://example.com/b"),
            _master_input(url="https://example.com/a"),
        ),
        _config(),
    )
    assert first == second


def test_custom_configuration_id_and_changed_configuration_resume() -> None:
    custom = _config(configuration_id="custom-discovery")
    result = discover_from_inputs((_master_input(),), custom)
    assert result.configuration_id == "custom-discovery"
    assert result.requests[0].configuration_id == "custom-discovery"

    resumed = resume_discovery(
        result,
        (_master_input(),),
        _config(configuration_id="changed-discovery"),
    )
    assert "CONFIGURATION_CHANGED" in _codes(resumed)
    assert resumed.filings == result.filings

    mismatch = discover_from_inputs(
        (
            replace(
                _master_input(),
                configuration_id="wrong-config",
            ),
        ),
        custom,
    )
    assert "CONFIGURATION_ID_MISMATCH" in _codes(mismatch)


def test_resume_detects_changed_master_and_accession_content() -> None:
    master_previous = discover_from_inputs((_master_input(),), _config())
    changed_master = resume_discovery(
        master_previous,
        (
            _master_input(
                text=_master_text().replace(
                    "Synthetic Issuer",
                    "Changed Issuer",
                ),
            ),
        ),
        _config(),
    )
    assert "CONFLICTING_COMPLETED_REQUEST" in _codes(changed_master)
    assert changed_master.filings == master_previous.filings

    previous = discover_from_inputs(
        (_master_input(), _accession_input()),
        _config(),
    )
    changed_accession = resume_discovery(
        previous,
        (
            _accession_input(
                text=_index_json(
                    {"name": "filing.htm", "sequence": "1"},
                    {"name": "changed.htm", "sequence": "2"},
                )
            ),
        ),
        _config(),
    )
    assert "CONFLICTING_COMPLETED_REQUEST" in _codes(changed_accession)
    assert changed_accession.documents == previous.documents


@pytest.mark.parametrize(
    ("metadata_change", "expected_code"),
    [
        ("missing", "MISSING_COMPLETED_METADATA"),
        ("duplicate", "DUPLICATE_COMPLETED_METADATA"),
        ("orphan", "ORPHAN_COMPLETED_METADATA"),
        ("inconsistent", "INCONSISTENT_COMPLETED_METADATA"),
    ],
)
def test_resume_rejects_unverifiable_completed_metadata(
    metadata_change: str,
    expected_code: str,
) -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    metadata = previous.completed_request_metadata[0]
    if metadata_change == "missing":
        changed = replace(previous, completed_request_metadata=())
    elif metadata_change == "duplicate":
        changed = replace(
            previous,
            completed_request_metadata=(metadata, metadata),
        )
    elif metadata_change == "orphan":
        changed = replace(
            previous,
            completed_request_metadata=(
                metadata,
                replace(metadata, observation_id="orphan-observation"),
            ),
        )
    else:
        changed = replace(
            previous,
            completed_request_metadata=(
                replace(metadata, source_artifact_sha256="0" * 64),
            ),
        )
    resumed = resume_discovery(changed, (), _config())
    assert expected_code in _codes(resumed)


@pytest.mark.parametrize(
    ("field", "value", "expected_code"),
    [
        ("attempt_number", "1", "INVALID_CHECKPOINT_OBSERVATION"),
        ("attempt_number", None, "INVALID_CHECKPOINT_OBSERVATION"),
        ("outcome", "bad", "INVALID_CHECKPOINT_OBSERVATION"),
        ("requested_url", "bad", "INVALID_CHECKPOINT_OBSERVATION"),
        ("retrieved_at", "bad", "INVALID_CHECKPOINT_OBSERVATION"),
        ("configuration_id", "bad", "INVALID_CHECKPOINT_OBSERVATION"),
        ("schema_version", "bad", "INVALID_CHECKPOINT_OBSERVATION"),
        ("parser_version", "bad", "INVALID_CHECKPOINT_OBSERVATION"),
    ],
)
@pytest.mark.parametrize("pending", [(), ("pending",)])
def test_resume_rejects_malformed_prior_observations(
    field: str,
    value: object,
    expected_code: str,
    pending: tuple[object, ...],
) -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    malformed = replace(previous.requests[0], **{field: value})
    changed = replace(previous, requests=(malformed,))
    pending_inputs = (
        (_master_input(),)
        if pending
        else ()
    )
    resumed = resume_discovery(changed, pending_inputs, _config())
    assert expected_code in _codes(resumed)


def test_resume_rejects_unhashable_observation_id() -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    malformed = replace(previous.requests[0], observation_id=[])
    changed = replace(
        previous,
        requests=(malformed,),
        completed_request_ids=(),
        completed_request_metadata=(),
    )

    resumed = resume_discovery(changed, (), _config())

    assert [issue.code for issue in resumed.errors] == [
        "INVALID_CHECKPOINT_OBSERVATION",
    ]
    assert resumed.errors[0].request_observation_id is None


@pytest.mark.parametrize("pending", [(), ("pending",)])
def test_resume_rejects_malformed_observation_object(
    pending: tuple[object, ...],
) -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    changed = replace(previous, requests=(object(),))
    pending_inputs = (
        (_master_input(),)
        if pending
        else ()
    )
    resumed = resume_discovery(changed, pending_inputs, _config())
    assert "INVALID_CHECKPOINT_MEMBER" in _codes(resumed)


def test_resume_rejects_unhashable_completed_metadata_id() -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    malformed = replace(
        previous.completed_request_metadata[0],
        observation_id=[],
    )
    changed = replace(
        previous,
        completed_request_metadata=(malformed,),
    )

    resumed = resume_discovery(changed, (), _config())

    assert [issue.code for issue in resumed.errors] == [
        "INVALID_COMPLETED_METADATA",
        "MISSING_COMPLETED_METADATA",
    ]


def test_resume_rejects_unhashable_completed_request_id() -> None:
    class UnhashableString(str):
        __hash__ = None

    previous = discover_from_inputs((_master_input(),), _config())
    malformed_id = UnhashableString(previous.completed_request_ids[0])
    changed = replace(
        previous,
        completed_request_ids=(malformed_id,),
    )

    resumed = resume_discovery(changed, (), _config())

    assert [issue.code for issue in resumed.errors] == [
        "INVALID_CHECKPOINT_MEMBER",
    ]


@pytest.mark.parametrize(
    ("collection", "member"),
    [
        ("filings", object()),
        ("documents", object()),
        ("listings", object()),
        ("headers", object()),
        ("completed_request_ids", object()),
        ("completed_request_metadata", object()),
        ("warnings", object()),
        ("errors", object()),
    ],
)
def test_resume_rejects_malformed_checkpoint_collection_members(
    collection: str,
    member: object,
) -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    changed = replace(previous, **{collection: (member,)})
    resumed = resume_discovery(changed, (), _config())
    assert "INVALID_CHECKPOINT_MEMBER" in _codes(resumed)


@pytest.mark.parametrize(
    ("collection", "value"),
    [
        ("requests", []),
        ("filings", []),
        ("documents", []),
        ("listings", []),
        ("headers", []),
        ("completed_request_ids", []),
        ("completed_request_metadata", []),
        ("warnings", []),
        ("errors", []),
    ],
)
def test_resume_rejects_malformed_checkpoint_collection_types(
    collection: str,
    value: object,
) -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    changed = replace(previous, **{collection: value})
    resumed = resume_discovery(changed, (), _config())
    assert "INVALID_CHECKPOINT_COLLECTION" in _codes(resumed)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("configuration_id", ""),
        ("configuration_fingerprint", "bad"),
        ("discovery_timestamp", "bad"),
    ],
)
def test_resume_rejects_malformed_checkpoint_state_fields(
    field: str,
    value: object,
) -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    changed = replace(previous, **{field: value})
    resumed = resume_discovery(changed, (), _config())
    assert "INVALID_CHECKPOINT_STATE" in _codes(resumed)


@pytest.mark.parametrize(
    "identity_change",
    ["source_id", "source_path", "accession_number"],
)
def test_resume_rejects_inconsistent_completed_identity(
    identity_change: str,
) -> None:
    previous = discover_from_inputs(
        (
            _master_input(),
            _accession_input(
                source_path=(
                    "original-accession.json"
                    if identity_change == "source_path"
                    else None
                )
            ),
        ),
        _config(),
    )
    metadata = next(
    item
    for item in previous.completed_request_metadata
    if item.kind == DiscoveryInputKind.ACCESSION_INDEX
    )
    changed = replace(
    metadata,
    **{
        identity_change: (
            "changed"
            if identity_change != "accession_number"
            else "0000000001-25-000002"
        )
    },
    )
    modified = replace(
    previous,
    completed_request_metadata=tuple(
        changed if item.observation_id == metadata.observation_id else item
        for item in previous.completed_request_metadata
    ),
    )
    resumed = resume_discovery(modified, (), _config())
    assert "INCONSISTENT_COMPLETED_METADATA" in _codes(resumed)


def test_resume_accepts_failed_accession_with_source_identity() -> None:
    failed = DiscoveryInput(
        kind=DiscoveryInputKind.ACCESSION_INDEX,
        requested_url="https://example.com/failed-index.json",
        retrieved_at=DISCOVERY_TIMESTAMP,
        outcome=RequestOutcome.FAILED,
        http_status=None,
        failure_category=FailureCategory.FILING_INDEX_UNAVAILABLE,
        source_id="failed-accession",
        accession_number=ACCESSION,
    )
    previous = discover_from_inputs(
        (_master_input(), failed),
        _config(),
    )
    resumed = resume_discovery(previous, (), _config())
    assert "INCONSISTENT_COMPLETED_METADATA" not in _codes(resumed)
    assert "REQUEST_FAILED" in _codes(resumed)


def test_resume_accepts_malformed_accession_without_parsed_provenance() -> None:
    previous = discover_from_inputs(
        (
            _master_input(),
            _accession_input(
                text="{",
                source_id="malformed-accession",
            ),
        ),
        _config(),
    )
    resumed = resume_discovery(previous, (), _config())
    assert "INCONSISTENT_COMPLETED_METADATA" not in _codes(resumed)
    assert "MALFORMED_JSON" in _codes(resumed)


def test_resume_accepts_partial_accession_provenance() -> None:
    previous = discover_from_inputs(
        (
            _master_input(),
            _accession_input(
                text=_index_json(
                    {"name": "filing.htm", "sequence": "1"},
                    {"name": "bad:name.htm", "sequence": "2"},
                ),
                source_id="partial-accession",
            ),
        ),
        _config(),
    )
    resumed = resume_discovery(previous, (), _config())
    assert "INCONSISTENT_COMPLETED_METADATA" not in _codes(resumed)
    assert "INVALID_DOCUMENT_PATH" in _codes(resumed)


def test_resume_rejects_contradictory_source_identity() -> None:
    previous = discover_from_inputs(
        (_master_input(), _accession_input()),
        _config(),
    )
    accession_metadata = next(
        item
        for item in previous.completed_request_metadata
        if item.kind == DiscoveryInputKind.ACCESSION_INDEX
    )
    changed = replace(
        accession_metadata,
        source_id="contradictory-accession",
    )
    modified = replace(
        previous,
        completed_request_metadata=tuple(
            changed if item.observation_id == accession_metadata.observation_id else item
            for item in previous.completed_request_metadata
        ),
    )
    resumed = resume_discovery(modified, (), _config())
    assert "INCONSISTENT_COMPLETED_METADATA" in _codes(resumed)


@pytest.mark.parametrize(
    ("request_change", "expected_code"),
    [
        ("identical", "DUPLICATE_OBSERVATION_ID"),
        ("series", "DUPLICATE_OBSERVATION_ID"),
        ("url", "DUPLICATE_OBSERVATION_ID"),
        ("outcome", "DUPLICATE_OBSERVATION_ID"),
    ],
)
def test_resume_rejects_duplicate_prior_observation_ids(
    request_change: str,
    expected_code: str,
) -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    original = previous.requests[0]
    duplicate = original
    if request_change == "series":
        duplicate = replace(original, request_series_id="different-series")
    elif request_change == "url":
        duplicate = replace(original, requested_url="https://example.com/other")
    elif request_change == "outcome":
        duplicate = replace(
            original,
            outcome=RequestOutcome.FAILED,
            http_status=None,
            failure_category=FailureCategory.FILING_INDEX_UNAVAILABLE,
        )
    changed = replace(previous, requests=(original, duplicate))
    resumed = resume_discovery(changed, (), _config())
    assert expected_code in _codes(resumed)


def test_duplicate_filing_forms_are_rejected() -> None:
    result = discover_from_inputs(
        (),
        _config(filing_forms=("8-K", "8-K")),
    )
    assert "DUPLICATE_FILING_FORMS" in _codes(result)


def test_duplicate_filing_forms_are_case_insensitive() -> None:
    result = discover_from_inputs(
        (),
        _config(filing_forms=("8-K", "8-k")),
    )
    assert "DUPLICATE_FILING_FORMS" in _codes(result)


def test_duplicate_filing_forms_do_not_change_valid_config_behavior() -> None:
    valid = discover_from_inputs(
        (),
        _config(filing_forms=("8-K",)),
    )
    duplicate = discover_from_inputs(
        (),
        _config(filing_forms=("8-K", "8-K")),
    )
    assert not valid.errors
    assert "DUPLICATE_FILING_FORMS" in _codes(duplicate)


@pytest.mark.parametrize(
    ("dimension", "changed"),
    [
        ("start_date", date(2022, 1, 1)),
        ("end_date", date(2024, 12, 31)),
        ("filing_forms", ("10-K",)),
        ("schema_version", "0.3.4"),
        ("configuration_id", "changed-config"),
        ("discovery_timestamp", "2025-02-02T12:00:00Z"),
        ("issuer_cik_by_accession", {}),
    ],
)
def test_resume_rejects_each_changed_configuration_dimension(
    dimension: str,
    changed: object,
) -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    resumed = resume_discovery(
        previous,
        (),
        _config(**{dimension: changed}),
    )
    assert "CONFIGURATION_CHANGED" in _codes(resumed)


def test_request_observation_ids_are_configuration_safe() -> None:
    config_a = _config(configuration_id="config-a")
    config_b = _config(configuration_id="config-b")
    request = replace(
        _master_input(),
        request_series_id="explicit-series",
    )
    first = discover_from_inputs((request,), config_a)
    repeated = discover_from_inputs((request,), config_a)
    other_config = discover_from_inputs((request,), config_b)

    assert first.requests[0].observation_id == repeated.requests[0].observation_id
    assert first.requests[0].observation_id != other_config.requests[0].observation_id


def test_resume_rejects_backwards_retry_timestamp() -> None:
    previous = discover_from_inputs(
        (
            replace(
                _master_input(),
                attempt_number=1,
                retrieved_at="2025-02-01T12:00:00Z",
            ),
        ),
        _config(),
    )
    resumed = resume_discovery(
        previous,
        (
            replace(
                _master_input(),
                attempt_number=2,
                retrieved_at="2025-01-01T12:00:00Z",
            ),
        ),
        _config(),
    )
    assert "INVALID_REQUEST_SERIES" in _codes(resumed)
    manifest, issues = discovery_to_manifest(resumed)
    assert "MANIFEST_VALIDATION_FAILED" in {issue.code for issue in issues}
    assert validate_sec_manifest(manifest)


def test_resume_accepts_valid_continuous_retry_series() -> None:
    previous = discover_from_inputs(
        (
            replace(
                _master_input(),
                attempt_number=1,
                retrieved_at="2025-01-01T12:00:00Z",
            ),
        ),
        _config(),
    )
    resumed = resume_discovery(
        previous,
        (
            replace(
                _master_input(),
                attempt_number=2,
                retrieved_at="2025-02-01T12:00:00Z",
            ),
        ),
        _config(),
    )
    assert "INVALID_REQUEST_SERIES" not in _codes(resumed)
    assert [request.attempt_number for request in resumed.requests] == [1, 2]


@pytest.mark.parametrize(
    "invalid",
    ["", " ", "\t", 1, None],
)
def test_whitespace_and_non_string_configuration_ids_are_rejected(
    invalid: object,
) -> None:
    config = _config(configuration_id=invalid)
    result = discover_from_inputs((), config)
    assert "INVALID_CONFIGURATION_ID" in _codes(result)


@pytest.mark.parametrize(
    "invalid",
    ["", " ", "\t", 1, None],
)
def test_whitespace_and_non_string_schema_versions_are_rejected(
    invalid: object,
) -> None:
    config = _config(schema_version=invalid)
    result = discover_from_inputs((), config)
    assert "INVALID_SCHEMA_VERSION" in _codes(result)


def test_resume_applies_filing_identity_rules_across_checkpoints() -> None:
    previous = discover_from_inputs((_master_input(),), _config())

    duplicate = resume_discovery(
        previous,
        (_master_input(url="https://example.com/second-master.idx"),),
        _config(),
    )
    assert "DUPLICATE_FILING" in _warning_codes(duplicate)
    assert len(duplicate.filings) == 2

    renamed = resume_discovery(
        previous,
        (
            _master_input(
                text=_master_text().replace(
                    "Synthetic Issuer",
                    "Conflicting Issuer",
                ),
                url="https://example.com/conflicting-master.idx",
            ),
        ),
        _config(),
    )
    assert "CONFLICTING_FILING_METADATA" not in _codes(renamed)
    assert "REGISTRANT_NAMES_DIFFER" in _warning_codes(renamed)

    for changed_text in (
        _master_text(form="10-K"),
        _master_text(filing_date="2025-01-04"),
    ):
        conflict = resume_discovery(
            previous,
            (
                _master_input(
                    text=changed_text,
                    url="https://example.com/conflicting-master.idx",
                ),
            ),
            _config(),
        )
        assert "CONFLICTING_FILING_METADATA" in _codes(conflict)


def test_repeated_resume_operations_are_stable() -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    first = resume_discovery(previous, (_master_input(),), _config())
    second = resume_discovery(first, (_master_input(),), _config())
    assert first == second == previous

    repeated_input = discover_from_inputs(
        (_master_input(), _master_input()),
        _config(),
    )
    assert "DUPLICATE_REQUEST_ATTEMPT" in _codes(repeated_input)
    assert len(repeated_input.filings) == 1


def test_malformed_configuration_types_return_structured_errors() -> None:
    invalid_configs = (
        (
            DiscoveryConfig(
                start_date="2021-01-01",
                end_date=date(2025, 12, 31),
                discovery_timestamp=DISCOVERY_TIMESTAMP,
            ),
            "INVALID_DATE_TYPE",
        ),
        (
            DiscoveryConfig(
                start_date=date(2025, 1, 1),
                end_date=date(2021, 1, 1),
                discovery_timestamp=DISCOVERY_TIMESTAMP,
            ),
            "INVALID_DATE_RANGE",
        ),
        (
            DiscoveryConfig(
                start_date=date(2021, 1, 1),
                end_date=date(2025, 12, 31),
                discovery_timestamp=DISCOVERY_TIMESTAMP,
                filing_forms=["8-K"],
            ),
            "INVALID_FILING_FORMS",
        ),
        (
            DiscoveryConfig(
                start_date=date(2021, 1, 1),
                end_date=date(2025, 12, 31),
                discovery_timestamp=DISCOVERY_TIMESTAMP,
                filing_forms=("8-K", 1),
            ),
            "INVALID_FILING_FORMS",
        ),
        (
            DiscoveryConfig(
                start_date=date(2021, 1, 1),
                end_date=date(2025, 12, 31),
                discovery_timestamp=DISCOVERY_TIMESTAMP,
                issuer_cik_by_accession=[],
            ),
            "INVALID_ISSUER_MAPPING",
        ),
    )

    for config, expected_code in invalid_configs:
        result = discover_from_inputs((_master_input(),), config)
        assert expected_code in _codes(result)
        assert not result.filings


def test_resume_configuration_failure_preserves_previous_errors() -> None:
    malformed = discover_from_inputs((_master_input(text="{"),), _config())
    preserved = malformed.errors[0]
    previous = replace(malformed, errors=(preserved,))

    resumed = resume_discovery(
        previous,
        (),
        _config(start_date="2021-01-01"),
    )

    assert [issue.code for issue in resumed.errors] == [
        "DATA_BEFORE_HEADER",
        "INVALID_DATE_TYPE",
    ]
    assert resumed.errors[0] == preserved
    assert resumed.errors[0].message == preserved.message
    assert resumed.errors[0].location == preserved.location


def test_resume_checkpoint_failure_preserves_previous_errors() -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    malformed = discover_from_inputs((_master_input(text="{"),), _config())
    preserved = malformed.errors[0]
    changed = replace(
        previous,
        errors=(preserved,),
        configuration_fingerprint="bad",
    )

    resumed = resume_discovery(changed, (), _config())

    assert [issue.code for issue in resumed.errors] == [
        "DATA_BEFORE_HEADER",
        "INVALID_CHECKPOINT_STATE",
    ]
    assert resumed.errors[0] == preserved
    assert resumed.errors[0].message == preserved.message
    assert resumed.errors[0].location == preserved.location


@pytest.mark.parametrize("field", ["configuration_id", "schema_version", "parser_version"])
def test_resume_observation_config_failure_preserves_previous_errors(field: str) -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    preserved = discover_from_inputs((_master_input(text="{"),), _config()).errors[0]
    changed = replace(
        previous,
        errors=(preserved,),
        requests=(replace(previous.requests[0], **{field: "other"}),),
    )

    resumed = resume_discovery(changed, (), _config())

    assert [issue.code for issue in resumed.errors] == [
        "DATA_BEFORE_HEADER",
        "INVALID_CHECKPOINT_OBSERVATION",
    ]
    assert resumed.errors[0] == preserved
    assert "conflicts with" in resumed.errors[1].message


@pytest.mark.parametrize(
    ("config", "checkpoint_change", "expected_code"),
    [
        (
            _config(start_date="2021-01-01"),
            {},
            "INVALID_DATE_TYPE",
        ),
        (
            _config(),
            {"configuration_fingerprint": "bad"},
            "INVALID_CHECKPOINT_MEMBER",
        ),
    ],
)
def test_resume_preserves_valid_errors_among_malformed_entries(
    config: DiscoveryConfig,
    checkpoint_change: dict[str, object],
    expected_code: str,
) -> None:
    previous = discover_from_inputs((_master_input(),), _config())
    preserved = discover_from_inputs(
        (_master_input(text="{"),),
        _config(),
    ).errors[0]
    changed = replace(
        previous,
        errors=(preserved, object()),
        **checkpoint_change,
    )

    resumed = resume_discovery(changed, (), config)

    assert [issue.code for issue in resumed.errors] == [
        "DATA_BEFORE_HEADER",
        expected_code,
    ]
    assert resumed.errors[0] == preserved


@pytest.mark.parametrize(
    ("cik", "expected_code"),
    [
        ("0000000000", "INVALID_ISSUER_CIK"),
        ("bad", "INVALID_ISSUER_CIK"),
        ("1", "INVALID_ISSUER_CIK"),
        ("0000000001", None),
    ],
)
def test_explicit_issuer_cik_validation(
    cik: str,
    expected_code: str | None,
) -> None:
    config = _config(issuer_cik_by_accession={ACCESSION: cik})
    result = discover_from_inputs((_master_input(),), config)
    if expected_code is None:
        assert not result.errors
        assert result.filings[0].issuer_cik == cik
    else:
        assert expected_code in _codes(result)
        assert not result.filings


def test_malformed_issuer_mapping_key_is_structured() -> None:
    result = discover_from_inputs(
        (_master_input(),),
        _config(issuer_cik_by_accession={"bad": "0000000001"}),
    )
    assert "INVALID_ISSUER_MAPPING" in _codes(result)
    assert not result.filings


def test_successful_accession_requests_attach_provenance_before_parsing() -> None:
    for text, expected_code, expected_kind in (
        ("{", "MALFORMED_JSON", "error"),
        (_index_json(), "MISSING_HEADER_PAGE", "warning"),
        (
            _index_json(
                {"name": "filing.htm", "sequence": "1"},
                {"name": "bad:name.htm", "sequence": "2"},
            ),
            "INVALID_DOCUMENT_PATH",
            "error",
        ),
    ):
        result = discover_from_inputs(
            (_master_input(), _accession_input(text=text)),
            _config(),
        )
        if expected_kind == "error":
            assert expected_code in _codes(result)
        else:
            assert expected_code in _warning_codes(result)
        request_ids = _request_ids_by_kind(result)
        assert len(request_ids) == 2
        assert result.filings[0].request_observation_ids == request_ids
        assert result.filings[0].candidate.filing.provenance_ids == request_ids


def test_primary_document_requires_sequence_one_and_the_filing_form_type() -> None:
    def roles(*documents: str) -> tuple[list[DocumentRole], set[str]]:
        result = discover_from_inputs(
            (_master_input(), _header_input(header_page(*documents))), _config()
        )
        return [document.role for document in result.documents], _warning_codes(result)

    exhibit = header_document("EX-10.1", "2", "exhibit.htm")
    found, warnings = roles(header_document("8-k", "01", "any.htm"), exhibit)
    assert found == [DocumentRole.PRIMARY, DocumentRole.EXHIBIT_CANDIDATE]
    assert "MISSING_PRIMARY_DOCUMENT" not in warnings

    for not_primary, role in (
        (header_document("8-K", "2", "filing.htm"), DocumentRole.OTHER),
        (header_document("10-K", "1", "filing.htm"), DocumentRole.OTHER),
        (header_document("8-K", None, "filing.htm"), DocumentRole.OTHER),
        (header_document(None, "1", "filing.htm"), DocumentRole.UNCLASSIFIED),
        (header_document("EX-10.1", "1", "filing.htm"), DocumentRole.EXHIBIT_CANDIDATE),
    ):
        found, warnings = roles(not_primary)
        assert found == [role]
        assert "MISSING_PRIMARY_DOCUMENT" in warnings


def test_manifest_serialization_is_deterministic_and_structured() -> None:
    row_one = "|".join(
        (
            "0000000001",
            "Synthetic Issuer",
            "8-K",
            "2025-01-03",
            "edgar/data/0000000001/0000000001-25-000001.txt",
        )
    )
    row_two = "|".join(
        (
            "0000000002",
            "Second Issuer",
            "8-K",
            "2025-01-04",
            "edgar/data/0000000002/0000000002-25-000002.txt",
        )
    )
    master = "\n".join(
        (
            "CIK|Company Name|Form Type|Date Filed|Filename",
            "-" * 80,
            row_one,
            row_two,
            "",
        )
    )
    result = discover_from_inputs(
        (
            _master_input(text=master, url="https://example.com/master-one"),
            _master_input(
                text=master,
                url="https://example.com/master-two",
                source_id="master-two",
            ),
        ),
        _config(),
    )
    manifest, issues = discovery_to_manifest(result)
    assert not issues

    reordered = replace(
        manifest,
        registrants=tuple(reversed(manifest.registrants)),
        filings=tuple(reversed(manifest.filings)),
        request_observations=tuple(reversed(manifest.request_observations)),
    )
    serialized = manifest_to_json(manifest)
    reordered_serialized = manifest_to_json(reordered)
    assert serialized == reordered_serialized

    payload = json.loads(serialized)
    assert set(payload) == {
        "schema_version",
        "issuers",
        "registrants",
        "submitting_entities",
        "filings",
        "exhibits",
        "parties",
        "agreement_families",
        "content_versions",
        "relationships",
        "content_equivalences",
        "request_observations",
        "status_observations",
        "screening_records",
    }
    assert [
        filing["accession_number"] for filing in payload["filings"]
    ] == [
        "0000000001-25-000001",
        "0000000002-25-000002",
    ]
