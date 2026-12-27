import hashlib
import json
import re
from pathlib import Path

import pytest

from lexshift.sec_filing_index import (
    PARSER_NAME,
    PARSER_VERSION,
    ParsedDocumentOccurrence,
    parse_accession_index_json,
    parse_global_master_index,
)
from lexshift.sec_schema import (
    MAX_JSON_NESTING,
    Filing,
    RetrievalState,
    validate_filing,
    validate_filing_registrant,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "sec_filing_index"
MASTER_FIXTURE = (FIXTURE_DIR / "master.idx").read_text(encoding="utf-8")
ACCESSION_FIXTURE = (FIXTURE_DIR / "accession-index.json").read_text(
    encoding="utf-8"
)
MASTER_HEADER = "CIK|Company Name|Form Type|Date Filed|Filename"
SEPARATOR = "-" * 80


LISTING_DIRECTORY = "/Archives/edgar/data/1/000000000125000001"


def _master_text(*rows: str) -> str:
    return "\n".join((MASTER_HEADER, SEPARATOR, *rows, ""))


def _master_row(
    *,
    cik: str = "0000000001",
    company: str = "Synthetic Issuer",
    form: str = "8-K",
    filing_date: str = "2025-01-03",
    path: str = (
        "edgar/data/0000000001/0000000001-25-000001.txt"
    ),
) -> str:
    return "|".join((cik, company, form, filing_date, path))


def _index_json(*items: object, directory_name: str = LISTING_DIRECTORY) -> str:
    return json.dumps(
        {
            "directory": {
                "name": directory_name,
                "parent": "/Archives/edgar/data/1",
                "item": list(items),
            }
        }
    )


def _error_codes(result) -> set[str]:
    return {issue.code for issue in result.errors}


def test_standard_master_index_fixture_parses_filing_and_registrant() -> None:
    result = parse_global_master_index(
        MASTER_FIXTURE,
        source_id="fixture:master-v1",
        source_path="tests/fixtures/sec_filing_index/master.idx",
    )

    assert not result.errors
    assert len(result.records) == 2
    first, second = result.records
    assert isinstance(first.filing, Filing)
    assert first.filing.accession_number == "0000000001-25-000001"
    assert first.filing.form_type == "8-K"
    assert first.filing.filing_date == "2025-01-03"
    assert first.filing.registrant_ids == (first.registrant.registrant_id,)
    assert first.registrant.cik == "0000000001"
    assert first.filing.issuer_ids == ()
    assert first.filing.provenance_ids == ()
    assert validate_filing(first.filing) == []
    assert validate_filing_registrant(first.registrant) == []
    assert second.filing.accession_number == "0000000042-24-000007"
    assert first.provenance.record_location == "line:6"
    assert first.provenance.source_id == "fixture:master-v1"
    assert first.provenance.parser_name == PARSER_NAME
    assert first.provenance.parser_version == PARSER_VERSION


def test_master_index_preserves_leading_zero_cik_and_source_row_values() -> None:
    result = parse_global_master_index(
        _master_text(_master_row(cik="0000000007")),
        source_id="leading-zero-fixture",
    )

    assert not result.errors
    record = result.records[0]
    assert record.registrant.cik == "0000000007"
    assert record.raw_fields[0] == "0000000007"
    assert record.filing.accession_prefix_cik == "0000000001"


@pytest.mark.parametrize("cik", ["0", "0000000000", "12345678901"])
def test_master_index_rejects_zero_and_overlong_ciks(cik: str) -> None:
    result = parse_global_master_index(
        _master_text(_master_row(cik=cik)),
        source_id="invalid-cik",
    )

    assert not result.records
    assert "INVALID_CIK" in _error_codes(result)


def test_registrant_identity_normalizes_cik_padding_without_changing_source_value() -> None:
    unpadded = parse_global_master_index(
        _master_text(
            _master_row(
                cik="1",
                path=(
                    "edgar/data/1/0000000001-25-000001.txt"
                ),
            )
        ),
        source_id="cik-padding",
    ).records[0]
    padded = parse_global_master_index(
        _master_text(_master_row(cik="0000000001")),
        source_id="cik-padding",
    ).records[0]

    assert unpadded.registrant.cik == "1"
    assert padded.registrant.cik == "0000000001"
    assert unpadded.registrant.registrant_id == padded.registrant.registrant_id


def test_master_index_handles_multiple_forms_dates_and_accessions() -> None:
    result = parse_global_master_index(
        MASTER_FIXTURE,
        source_id="multiple-filings",
    )

    assert [record.filing.form_type for record in result.records] == ["8-K", "10-K"]
    assert [record.filing.filing_date for record in result.records] == [
        "2025-01-03",
        "2024-12-31",
    ]
    assert len({record.candidate_id for record in result.records}) == 2


def test_duplicate_master_rows_are_reported_but_not_merged() -> None:
    row = _master_row()
    result = parse_global_master_index(
        _master_text(row, row),
        source_id="duplicate-master",
    )

    assert len(result.records) == 2
    assert result.records[0].candidate_id != result.records[1].candidate_id
    assert {"DUPLICATE_ROW", "DUPLICATE_ACCESSION"} <= _error_codes(result)


@pytest.mark.parametrize(
    "filing_date",
    ["2025-02-29", "01/03/2025", "", "20250229", "2025013", "2025-0103"],
)
def test_invalid_or_missing_master_dates_are_actionable(filing_date: str) -> None:
    result = parse_global_master_index(
        _master_text(_master_row(filing_date=filing_date)),
        source_id="bad-date",
    )

    assert not result.records
    assert "INVALID_FILING_DATE" in _error_codes(result)
    assert result.errors[0].raw_record is not None
    assert result.errors[0].provenance.record_location == "line:3"


def test_missing_master_fields_are_reported() -> None:
    result = parse_global_master_index(
        _master_text("||||"),
        source_id="missing-fields",
    )

    assert not result.records
    assert {
        "INVALID_CIK",
        "MISSING_COMPANY_NAME",
        "MISSING_FORM_TYPE",
        "INVALID_FILING_DATE",
        "INVALID_ARCHIVE_PATH",
    } <= _error_codes(result)


def test_extra_master_fields_are_not_silently_truncated() -> None:
    result = parse_global_master_index(
        _master_text(_master_row() + "|unexpected"),
        source_id="extra-field",
    )

    assert not result.records
    issue = next(issue for issue in result.errors if issue.code == "UNEXPECTED_FIELD_COUNT")
    assert "found 6" in issue.message
    assert issue.raw_record.endswith("|unexpected")


def test_invalid_archive_path_is_reported_with_row_location() -> None:
    result = parse_global_master_index(
        _master_text(_master_row(path="../outside/file.htm")),
        source_id="invalid-path",
    )

    assert not result.records
    issue = next(issue for issue in result.errors if issue.code == "INVALID_ARCHIVE_PATH")
    assert issue.provenance.record_location == "line:3"
    assert "unsafe path" in issue.message


@pytest.mark.parametrize(
    "path",
    [
        "edgar/data/1/C:/0000000001-25-000001.txt",
        "edgar/data/1:bad/0000000001-25-000001.txt",
        "edgar/data/1/0000000001-25-000001:part.txt",
        "edgar/data/1/C%3A/0000000001-25-000001.txt",
        "C:/0000000001-25-000001.txt",
        "edgar/data/1/dir/0000000001-25-000001.txt",
        "edgar/data/1/0000000001-25-000001.txt/extra",
        "//edgar/data/1/0000000001-25-000001.txt",
        "edgar/data/../data/1/0000000001-25-000001.txt",
    ],
)
def test_master_archive_paths_reject_colons_drive_syntax_and_extra_parts(
    path: str,
) -> None:
    result = parse_global_master_index(
        _master_text(_master_row(path=path)),
        source_id="unsafe-master-structure",
    )

    assert result.records == ()
    assert "INVALID_ARCHIVE_PATH" in _error_codes(result)


@pytest.mark.parametrize(
    "path",
    [
        "edgar/data/1/000000000125000001/filing.htm",
        "/edgar/data/1/0000000001-25-000001.txt",
        "/Archives/edgar/data/1/0000000001-25-000001.txt",
        "EDGAR/data/1/0000000001-25-000001.txt",
        "edgar/data/1/000000000125000001.txt",
        "edgar/data/1/0000000001-25-000001.htm",
        "edgar/data/1/0000000001-25-000001.txt.gz",
        "edgar/data/12345678901/0000000001-25-000001.txt",
        "edgar/data/0/0000000001-25-000001.txt",
        "edgar/data/1/0000000000-25-000001.txt",
    ],
)
def test_master_archive_paths_accept_only_the_real_submission_form(path: str) -> None:
    result = parse_global_master_index(
        _master_text(_master_row(path=path)), source_id="other-path-form"
    )

    assert result.records == ()
    assert [issue.code for issue in result.errors] == ["INVALID_ARCHIVE_PATH"]
    assert result.errors[0].raw_record is not None


@pytest.mark.parametrize(
    "path",
    [
        "edgar/data/1/0000000001-25-000001%2f..%2foutside.txt",
        "edgar/data/1/0000000001-25-000001.txt%3fquery",
        "edgar/data/1/0000000001-25-000001.txt%23fragment",
        "edgar/data/1/0000000001%2D25-000001.txt",
    ],
)
def test_master_index_rejects_encoded_path_controls(path: str) -> None:
    result = parse_global_master_index(
        _master_text(_master_row(path=path)),
        source_id="encoded-master-path",
    )

    assert not result.records
    assert "INVALID_ARCHIVE_PATH" in _error_codes(result)


def test_accession_prefix_can_differ_from_path_cik() -> None:
    result = parse_global_master_index(
        _master_text(_master_row(cik="2", path="edgar/data/2/0000000001-25-000001.txt")),
        source_id="filing-agent-prefix",
    )

    assert result.errors == ()
    assert result.warnings == ()
    record = result.records[0]
    assert record.path_cik == "2"
    assert record.registrant.cik == "2"
    assert record.filing.accession_number == "0000000001-25-000001"
    assert record.filing.accession_prefix_cik == "0000000001"


REAL_DIR = Path(__file__).parent / "fixtures" / "sec_real"


@pytest.mark.parametrize(
    ("name", "row_count", "first"),
    [
        (
            "master.idx",
            20,
            ("1095785", "SAGE CAPITAL LP", "REGDEX", "1993-12-30", "9999999997-02-056978"),
        ),
        (
            "master.20181231.idx",
            10,
            ("1000228", "HENRY SCHEIN INC", "4", "2018-12-31", "0001209191-18-064398"),
        ),
    ],
)
def test_real_master_index_samples_keep_every_row(
    name: str, row_count: int, first: tuple[str, ...]
) -> None:
    text = (REAL_DIR / name).read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if re.match(r"[0-9]+\|", line)]
    result = parse_global_master_index(text, source_id=name)

    assert len(rows) == row_count
    assert [record.raw_row for record in result.records] == rows
    record = result.records[0]
    assert (
        record.registrant.cik,
        record.registrant.name,
        record.filing.form_type,
        record.filing.filing_date,
        record.filing.accession_number,
    ) == first
    assert result.errors == ()
    assert {issue.code for issue in result.warnings} <= {"UNEXPECTED_FORM_TYPE"}
    assert all(validate_filing(record.filing) == [] for record in result.records)


def test_compact_master_date_is_stored_as_iso_and_kept_raw() -> None:
    result = parse_global_master_index(
        _master_text(_master_row(filing_date="20250103")), source_id="compact-date"
    )

    assert result.errors == ()
    assert result.records[0].filing.filing_date == "2025-01-03"
    assert result.records[0].raw_fields[3] == "20250103"


def test_unknown_preamble_line_is_reported_without_losing_rows() -> None:
    result = parse_global_master_index(
        "Mystery Label: value\n" + _master_text(_master_row()), source_id="preamble"
    )

    assert [issue.code for issue in result.errors] == ["DATA_BEFORE_HEADER"]
    assert len(result.records) == 1


def test_row_registrant_cik_can_differ_from_path_prefix_without_inference() -> None:
    result = parse_global_master_index(
        _master_text(_master_row(cik="0000000099")),
        source_id="different-registrant",
    )

    assert not result.errors
    assert len(result.records) == 1
    record = result.records[0]
    assert record.registrant.cik == "0000000099"
    assert record.filing.accession_prefix_cik == "0000000001"
    assert record.filing.issuer_ids == ()
    assert {issue.code for issue in result.warnings} == {
        "REGISTRANT_PATH_CIK_MISMATCH"
    }


def test_unexpected_form_is_retained_and_warned() -> None:
    result = parse_global_master_index(
        _master_text(_master_row(form="X-SYNTHETIC")),
        source_id="unknown-form",
    )

    assert len(result.records) == 1
    assert result.records[0].filing.form_type == "X-SYNTHETIC"
    assert "UNEXPECTED_FORM_TYPE" in {issue.code for issue in result.warnings}


@pytest.mark.parametrize("text", ["", MASTER_HEADER + "\n" + SEPARATOR + "\n"])
def test_empty_and_header_only_master_indexes_are_valid(text: str) -> None:
    result = parse_global_master_index(text, source_id="empty-master")

    assert result.records == ()
    assert result.errors == ()


def test_data_before_header_is_reported_not_skipped() -> None:
    result = parse_global_master_index(
        _master_row() + "\n" + MASTER_HEADER,
        source_id="missing-master-header",
    )

    assert "DATA_BEFORE_HEADER" in _error_codes(result)
    assert "MISSING_HEADER" not in _error_codes(result)


def test_repeated_filing_accessions_remain_distinct_candidates() -> None:
    first = _master_row()
    second = _master_row(company="Second source row", form="10-Q")
    result = parse_global_master_index(
        _master_text(first, second),
        source_id="repeated-accession",
    )

    assert len(result.records) == 2
    assert result.records[0].filing.accession_number == result.records[1].filing.accession_number
    assert result.records[0].candidate_id != result.records[1].candidate_id
    assert "DUPLICATE_ACCESSION" in _error_codes(result)


def test_one_accession_under_several_ciks_is_not_a_duplicate() -> None:
    result = parse_global_master_index(
        _master_text(
            _master_row(cik="1", path="edgar/data/1/0000000009-25-000001.txt"),
            _master_row(cik="2", path="edgar/data/2/0000000009-25-000001.txt"),
        ),
        source_id="several-ciks",
    )

    assert result.errors == ()
    assert [record.registrant.cik for record in result.records] == ["1", "2"]


def test_name_only_difference_on_one_accession_is_a_warning() -> None:
    result = parse_global_master_index(
        _master_text(_master_row(company="Old Co"), _master_row(company="New Co")),
        source_id="two-names",
    )

    assert result.errors == ()
    assert [issue.code for issue in result.warnings] == ["DUPLICATE_ACCESSION"]
    assert len(result.records) == 2


def test_padded_cik_does_not_hide_a_duplicate_accession() -> None:
    result = parse_global_master_index(
        _master_text(
            _master_row(cik="1"),
            _master_row(cik="0000000001"),
        ),
        source_id="padded-duplicate",
    )

    assert [issue.code for issue in result.errors] == ["DUPLICATE_ACCESSION"]


def test_master_candidate_ids_are_deterministic_for_identical_input() -> None:
    text = _master_text(_master_row())
    first = parse_global_master_index(text, source_id="stable-master")
    second = parse_global_master_index(text, source_id="stable-master")

    assert first.records[0].candidate_id == second.records[0].candidate_id
    assert first.records[0].registrant.registrant_id == (
        second.records[0].registrant.registrant_id
    )


def test_master_candidate_ids_include_source_path() -> None:
    text = _master_text(_master_row())
    first = parse_global_master_index(
        text,
        source_id="reused-source-label",
        source_path="fixtures/first.idx",
    )
    second = parse_global_master_index(
        text,
        source_id="reused-source-label",
        source_path="fixtures/second.idx",
    )

    assert first.records[0].candidate_id != second.records[0].candidate_id


def test_master_candidate_ids_include_source_artifact_content() -> None:
    target = _master_row()
    variant_a = _master_row(
        cik="0000000002",
        company="Synthetic Other A",
        path="edgar/data/0000000002/0000000002-25-000002.txt",
    )
    variant_b = _master_row(
        cik="0000000002",
        company="Synthetic Other B",
        path="edgar/data/0000000002/0000000002-25-000002.txt",
    )
    text_a = _master_text(target, variant_a)
    text_b = _master_text(target, variant_b)
    first = parse_global_master_index(
        text_a,
        source_id="same-source",
        source_path="fixtures/reused.idx",
    ).records[0]
    repeated = parse_global_master_index(
        text_a,
        source_id="same-source",
        source_path="fixtures/reused.idx",
    ).records[0]
    changed = parse_global_master_index(
        text_b,
        source_id="same-source",
        source_path="fixtures/reused.idx",
    ).records[0]

    assert first.candidate_id == repeated.candidate_id
    assert first.candidate_id != changed.candidate_id
    assert first.provenance.source_artifact_sha256 == hashlib.sha256(
        text_a.encode("utf-8")
    ).hexdigest()


@pytest.mark.parametrize("source_id", [" padded ", "line\nbreak"])
def test_source_identifiers_reject_whitespace_padding_and_controls(
    source_id: str,
) -> None:
    result = parse_global_master_index(
        _master_text(_master_row()),
        source_id=source_id,
    )

    assert not result.records
    assert "INVALID_SOURCE_ID" in _error_codes(result)


def test_accession_fixture_preserves_every_document_occurrence() -> None:
    result = parse_accession_index_json(
        ACCESSION_FIXTURE,
        source_id="fixture:accession-v1",
        source_index_url="https://synthetic.test/index.json",
        source_path="tests/fixtures/sec_filing_index/accession-index.json",
    )

    assert not result.errors
    assert len(result.records) == 4
    assert isinstance(result.records[0], ParsedDocumentOccurrence)
    assert result.directory is not None
    assert result.directory.name == LISTING_DIRECTORY
    assert result.directory.parent == "/Archives/edgar/data/1"
    assert result.directory.cik == "1"
    assert result.directory.accession_number == "0000000001-25-000001"
    assert result.records[0].accession_number == "0000000001-25-000001"
    assert result.records[0].index_row_sequence is None
    assert result.records[0].document_order == 1
    assert result.records[0].filename == "alpha-8k.htm"
    assert result.records[0].size_bytes == 1024
    assert result.records[0].relative_path == "alpha-8k.htm"
    assert result.records[0].source_index_url == "https://synthetic.test/index.json"
    assert result.records[0].provenance is not None
    assert result.records[0].provenance.record_location == "$/directory/item/0"


def test_indexed_documents_with_identical_names_remain_distinct() -> None:
    result = parse_accession_index_json(
        ACCESSION_FIXTURE,
        source_id="repeated-documents",
    )
    documents = result.records[1:3]

    assert documents[0].filename == documents[1].filename == "exhibit.html"
    assert documents[0].description == documents[1].description
    assert documents[0].document_occurrence_id != documents[1].document_occurrence_id


def test_inventory_documents_are_not_labeled_as_exhibits() -> None:
    result = parse_accession_index_json(
        ACCESSION_FIXTURE,
        source_id="generic-documents",
    )

    primary_document = result.records[0]
    assert isinstance(primary_document, ParsedDocumentOccurrence)
    assert primary_document.document_type is None
    assert not hasattr(primary_document, "agreement_family_id")
    assert not hasattr(primary_document, "content_version_id")


def test_exact_duplicate_document_entries_are_not_deduplicated() -> None:
    entry = {"name": "same.htm", "type": "EX-10.1"}
    result = parse_accession_index_json(
        _index_json(entry, entry),
        source_id="duplicate-document-entries",
    )

    assert not result.errors
    assert len(result.records) == 2
    assert (
        result.records[0].document_occurrence_id
        != result.records[1].document_occurrence_id
    )
    assert result.records[0].raw_metadata_json == result.records[1].raw_metadata_json


def test_missing_optional_document_fields_remain_absent() -> None:
    result = parse_accession_index_json(
        _index_json({"name": "bare.bin"}),
        source_id="optional-fields",
    )

    assert not result.errors
    record = result.records[0]
    assert record.index_row_sequence is None
    assert record.document_type is None
    assert record.description is None
    assert record.size_bytes is None
    assert record.document_order == 1


def test_missing_required_document_name_is_reported_without_hiding_other_items() -> None:
    result = parse_accession_index_json(
        _index_json({"type": "EX-10.1"}, {"name": "valid.htm"}),
        source_id="missing-document-name",
    )

    assert len(result.records) == 1
    assert result.records[0].filename == "valid.htm"
    assert "INVALID_DOCUMENT_PATH" in _error_codes(result)
    assert result.errors[0].provenance.record_location == "$/directory/item/0/name"


def test_malformed_json_and_duplicate_object_keys_are_rejected() -> None:
    malformed = parse_accession_index_json(
        '{"directory": ',
        source_id="malformed-json",
    )
    duplicate_key = parse_accession_index_json(
        '{"directory":{"name":"x","name":"y","item":[]}}',
        source_id="duplicate-json-key",
    )

    assert "MALFORMED_JSON" in _error_codes(malformed)
    assert "MALFORMED_JSON" in _error_codes(duplicate_key)
    assert malformed.records == duplicate_key.records == ()


@pytest.mark.parametrize(
    "path",
    [
        "../outside.txt",
        "/absolute.txt",
        r"C:\\outside.txt",
        "https:outside.txt",
        "%2e%2e/outside.txt",
        "%252525252e%252525252e/outside.txt",
        "folder/%2f..%2foutside.txt",
        "doc%3fquery",
        "doc%23fragment",
    ],
)
def test_unsafe_document_paths_are_rejected(path: str) -> None:
    result = parse_accession_index_json(
        _index_json({"name": path}),
        source_id="unsafe-path",
    )

    assert not result.records
    assert "INVALID_DOCUMENT_PATH" in _error_codes(result)


@pytest.mark.parametrize(
    "path",
    [
        "folder:part/doc.htm",
        "doc:part.htm",
        "C:secret.htm",
        "folder/C:/secret.htm",
        "folder/C%3A/secret.htm",
    ],
)
def test_accession_document_paths_reject_colons_and_drive_syntax(path: str) -> None:
    result = parse_accession_index_json(
        _index_json({"name": path}),
        source_id="colon-document-path",
    )

    assert result.records == ()
    assert "INVALID_DOCUMENT_PATH" in _error_codes(result)


@pytest.mark.parametrize(
    "source_index_url",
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
def test_invalid_source_index_urls_return_structured_errors(
    source_index_url: str,
) -> None:
    result = parse_accession_index_json(
        _index_json({"name": "doc.htm"}),
        source_id="invalid-index-url",
        source_index_url=source_index_url,
    )

    assert "INVALID_SOURCE_INDEX_URL" in _error_codes(result)
    assert len(result.records) == 1
    assert result.records[0].source_index_url is None


@pytest.mark.parametrize(
    "source_index_url",
    ["http://example.com/index.json", "https://example.com/index.json"],
)
def test_http_and_https_source_index_urls_are_preserved(
    source_index_url: str,
) -> None:
    result = parse_accession_index_json(
        _index_json({"name": "doc.htm"}),
        source_id="valid-index-url",
        source_index_url=source_index_url,
    )

    assert not result.errors
    assert result.records[0].source_index_url == source_index_url


def test_real_listing_is_only_a_file_listing() -> None:
    result = parse_accession_index_json(
        (REAL_DIR / "0001213900-24-004875-index.json").read_text(encoding="utf-8"),
        source_id="real-listing",
        accession_number="0001213900-24-004875",
    )

    assert result.errors == ()
    assert result.warnings == ()
    assert result.directory is not None
    assert result.directory.cik == "1648960"
    assert result.directory.accession_number == "0001213900-24-004875"
    assert result.directory.parent == "/Archives/edgar/data/1648960"
    assert len(result.records) == 25
    # Icon names stay in the raw metadata and never become a document type.
    assert all("text.gif" not in (record.document_type or "") for record in result.records)
    assert {record.document_type for record in result.records} == {None}
    assert '"type":"text.gif"' in result.records[0].raw_metadata_json
    sizes = {record.filename: record.size_bytes for record in result.records}
    assert sizes["0001213900-24-004875.txt"] is None
    assert sizes["ea191807-8k_datchat.htm"] == 47202


def test_listing_never_supplies_type_sequence_or_description() -> None:
    result = parse_accession_index_json(
        _index_json(
            {"name": "a.htm", "type": "EX-10.1", "sequence": "2", "description": "X"},
            {"name": "b.htm", "type": 7, "sequence": "nonsense", "description": []},
        ),
        source_id="listing-only",
    )

    assert result.errors == ()
    assert result.warnings == ()
    for record in result.records:
        assert record.document_type is None
        assert record.index_row_sequence is None
        assert record.description is None
    assert '"type":"EX-10.1"' in result.records[0].raw_metadata_json


@pytest.mark.parametrize(
    "directory_name",
    [
        "000000000125000001",
        "0000000001-25-000001",
        "Archives/edgar/data/1/000000000125000001",
        "/archives/edgar/data/1/000000000125000001",
        "/Archives/edgar/data/1/000000000125000001/",
        "/Archives/edgar/data/1/0000000001-25-000001",
        "/Archives/edgar/data/0/000000000125000001",
        "/Archives/edgar/data/12345678901/000000000125000001",
        "/Archives/edgar/data/1/../1/000000000125000001",
        "/Archives/edgar/data/1/000000000125000001\n",
    ],
)
def test_only_the_real_directory_path_form_is_accepted(directory_name: str) -> None:
    result = parse_accession_index_json(
        _index_json({"name": "doc.htm"}, directory_name=directory_name),
        source_id="directory-form",
        accession_number="0000000001-25-000001",
    )

    assert result.records == ()
    assert _error_codes(result) == {"INVALID_DIRECTORY_ACCESSION"}


def test_empty_document_inventory_is_valid() -> None:
    result = parse_accession_index_json(
        _index_json(),
        source_id="empty-inventory",
    )

    assert result.records == ()
    assert result.errors == ()


def test_invalid_size_is_reported_but_other_document_metadata_is_preserved() -> None:
    for raw_size in ("-12", "9" * 5000):
        result = parse_accession_index_json(
            _index_json({"name": "doc.htm", "size": raw_size}),
            source_id="invalid-size",
        )

        assert len(result.records) == 1
        assert result.records[0].size_bytes is None
        assert "INVALID_DOCUMENT_SIZE" in _error_codes(result)


def test_directory_accession_mismatch_and_missing_accession_are_reported() -> None:
    mismatch = parse_accession_index_json(
        _index_json({"name": "doc.htm"}),
        source_id="accession-mismatch",
        accession_number="0000000002-25-000001",
    )
    missing = parse_accession_index_json(
        _index_json({"name": "doc.htm"}, directory_name="not-an-accession"),
        source_id="missing-accession",
    )

    assert "ACCESSION_MISMATCH" in _error_codes(mismatch)
    assert mismatch.records == ()
    assert "MISSING_ACCESSION_NUMBER" in _error_codes(missing)
    assert "INVALID_DIRECTORY_ACCESSION" in _error_codes(missing)
    assert missing.records == ()


def test_malformed_directory_name_is_rejected_even_with_supplied_accession() -> None:
    result = parse_accession_index_json(
        _index_json(
            {"name": "doc.htm"},
            directory_name="not-an-accession",
        ),
        source_id="malformed-directory-name",
        accession_number="0000000001-25-000001",
    )

    assert "INVALID_DIRECTORY_ACCESSION" in _error_codes(result)
    assert result.records == ()


def test_null_directory_name_is_not_overridden_by_supplied_accession() -> None:
    text = json.dumps(
        {"directory": {"name": None, "item": [{"name": "doc.htm"}]}}
    )
    result = parse_accession_index_json(
        text,
        source_id="null-directory-name",
        accession_number="0000000001-25-000001",
    )

    assert result.records == ()
    assert "INVALID_DIRECTORY_ACCESSION" in _error_codes(result)


def test_source_index_url_is_validated() -> None:
    result = parse_accession_index_json(
        _index_json({"name": "doc.htm"}),
        source_id="bad-index-url",
        source_index_url="not-a-url",
    )

    assert "INVALID_SOURCE_INDEX_URL" in _error_codes(result)
    assert result.records[0].source_index_url is None


def test_accession_occurrences_are_deterministic_and_not_retrieved_or_classified() -> None:
    text = _index_json(
        {"name": "same.htm", "type": "EX-10.1"},
        {"name": "same.htm", "type": "EX-10.1"},
    )
    first = parse_accession_index_json(text, source_id="stable-index")
    second = parse_accession_index_json(text, source_id="stable-index")

    assert [record.document_occurrence_id for record in first.records] == [
        record.document_occurrence_id for record in second.records
    ]
    assert all(record.retrieval_state == RetrievalState.NOT_REQUESTED for record in first.records)
    assert first.records[0].provenance is not None
    assert first.records[0].provenance.source_id == "stable-index"
    assert first.records[0].provenance.parser_version == PARSER_VERSION


def test_document_occurrence_ids_include_source_path() -> None:
    text = _index_json({"name": "doc.htm"})
    first = parse_accession_index_json(
        text,
        source_id="reused-source-label",
        source_path="fixtures/first-index.json",
    )
    second = parse_accession_index_json(
        text,
        source_id="reused-source-label",
        source_path="fixtures/second-index.json",
    )

    assert (
        first.records[0].document_occurrence_id
        != second.records[0].document_occurrence_id
    )


def test_document_occurrence_ids_include_source_artifact_content() -> None:
    first_text = _index_json({"name": "target.htm"}, {"name": "other-a.htm"})
    changed_text = _index_json({"name": "target.htm"}, {"name": "other-b.htm"})
    first = parse_accession_index_json(
        first_text,
        source_id="same-source",
        source_path="fixtures/reused-index.json",
    ).records[0]
    repeated = parse_accession_index_json(
        first_text,
        source_id="same-source",
        source_path="fixtures/reused-index.json",
    ).records[0]
    changed = parse_accession_index_json(
        changed_text,
        source_id="same-source",
        source_path="fixtures/reused-index.json",
    ).records[0]

    assert first.document_occurrence_id == repeated.document_occurrence_id
    assert first.document_occurrence_id != changed.document_occurrence_id
    assert first.provenance.source_artifact_sha256 == hashlib.sha256(
        first_text.encode("utf-8")
    ).hexdigest()


@pytest.mark.parametrize(
    ("directory_name", "accession_number", "expected_error"),
    [
        (
            "/Archives/edgar/data/1/000000000000000001",
            "0000000000-00-000001",
            "INVALID_DIRECTORY_ACCESSION",
        ),
        (
            LISTING_DIRECTORY,
            "0000000000-25-000001",
            "INVALID_ACCESSION_NUMBER",
        ),
        (
            "/Archives/edgar/data/1/000000000000000001",
            "0000000001-25-000001",
            "INVALID_DIRECTORY_ACCESSION",
        ),
    ],
)
def test_zero_cik_accession_identity_is_rejected(
    directory_name: str,
    accession_number: str,
    expected_error: str,
) -> None:
    result = parse_accession_index_json(
        _index_json({"name": "doc.htm"}, directory_name=directory_name),
        source_id="zero-accession-cik",
        accession_number=accession_number,
    )

    assert result.records == ()
    assert expected_error in _error_codes(result)


@pytest.mark.parametrize(
    "accession_number", ["0000000001-25-000001", "000000000125000001"]
)
def test_dashed_and_undashed_accessions_reconcile(accession_number: str) -> None:
    result = parse_accession_index_json(
        _index_json({"name": "doc.htm"}),
        source_id="equivalent-accessions",
        accession_number=accession_number,
    )

    assert not result.errors
    assert len(result.records) == 1
    assert result.records[0].accession_number == "0000000001-25-000001"


@pytest.mark.parametrize("control", ["\x1f", "\x7f", "\x85"])
def test_unicode_control_characters_are_rejected_in_labels_and_paths(
    control: str,
) -> None:
    for parser in (parse_global_master_index, parse_accession_index_json):
        source_id_result = parser(
            _master_text(_master_row())
            if parser is parse_global_master_index
            else _index_json({"name": "doc.htm"}),
            source_id=f"bad{control}source",
        )
        assert not source_id_result.records
        assert "INVALID_SOURCE_ID" in _error_codes(source_id_result)

        source_path_result = parser(
            _master_text(_master_row())
            if parser is parse_global_master_index
            else _index_json({"name": "doc.htm"}),
            source_id="valid-source",
            source_path=f"fixtures/bad{control}path",
        )
        assert not source_path_result.records
        assert "INVALID_SOURCE_PATH" in _error_codes(source_path_result)

    indexed_path = parse_accession_index_json(
        _index_json({"name": f"doc{control}.htm"}),
        source_id="control-in-document-path",
    )
    assert indexed_path.records == ()
    assert "INVALID_DOCUMENT_PATH" in _error_codes(indexed_path)

    master_path = parse_global_master_index(
        _master_text(_master_row(path=f"edgar/data/0000000001/000000000125000001/doc{control}.htm")),
        source_id="control-in-master-path",
    )
    assert master_path.records == ()
    assert "INVALID_INPUT_CONTROL_CHARACTER" in _error_codes(master_path)


@pytest.mark.parametrize("path", ["doc%ZZ", "doc%2", "doc%%", "doc%2G"])
def test_malformed_percent_escapes_are_rejected_in_both_parsers(path: str) -> None:
    accession = parse_accession_index_json(
        _index_json({"name": path}),
        source_id="malformed-percent-accession",
    )
    master = parse_global_master_index(
        _master_text(
            _master_row(
                path=(
                    "edgar/data/0000000001/0000000001-25-000001.txt"
                    + path
                )
            )
        ),
        source_id="malformed-percent-master",
    )

    assert accession.records == ()
    assert "INVALID_DOCUMENT_PATH" in _error_codes(accession)
    assert master.records == ()
    assert "INVALID_ARCHIVE_PATH" in _error_codes(master)


def test_percent_encoded_unicode_control_characters_are_rejected() -> None:
    result = parse_accession_index_json(
        _index_json({"name": "doc%C2%85.htm"}),
        source_id="encoded-unicode-control",
    )

    assert result.records == ()
    assert "INVALID_DOCUMENT_PATH" in _error_codes(result)


@pytest.mark.parametrize(
    "text",
    [
        (
            '{"directory":{"name":"/Archives/edgar/data/1/000000000125000001","item":'
            + "[" * 1100
            + "0"
            + "]" * 1100
            + "}}"
        ),
    ],
)
def test_json_numeric_overflow_and_nesting_return_errors(text: str) -> None:
    result = parse_accession_index_json(text, source_id="malformed-json-edge")

    assert "MALFORMED_JSON" in _error_codes(result)
    assert result.records == ()


def _index_json_nested_to(depth: int) -> str:
    # The root and directory objects account for the first two levels.
    arrays = depth - 2
    return (
        '{"directory":{"name":"/Archives/edgar/data/1/000000000125000001","item":[{"name":"doc.htm"}],"extra":'
        + "[" * arrays
        + "]" * arrays
        + "}}"
    )


def test_json_nesting_at_the_limit_is_parsed() -> None:
    result = parse_accession_index_json(
        _index_json_nested_to(MAX_JSON_NESTING), source_id="nesting-limit"
    )

    assert result.errors == ()
    assert len(result.records) == 1


def test_json_nesting_over_the_limit_is_rejected_before_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = _index_json_nested_to(MAX_JSON_NESTING + 1)

    def unexpected_parse(*args: object, **kwargs: object) -> None:
        raise AssertionError("the nesting limit must be enforced before parsing")

    monkeypatch.setattr(json, "loads", unexpected_parse)
    result = parse_accession_index_json(text, source_id="nesting-over-limit")

    assert [issue.code for issue in result.errors] == ["MALFORMED_JSON"]
    assert str(MAX_JSON_NESTING) in result.errors[0].message
    assert result.records == ()


def test_json_nesting_ignores_brackets_inside_strings() -> None:
    note = '\\"[{' * (MAX_JSON_NESTING + 1)
    result = parse_accession_index_json(
        _index_json({"name": "doc.htm", "note": note}), source_id="bracket-text"
    )

    assert result.errors == ()
    assert len(result.records) == 1


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ("1e999", '{"name":"doc.htm","value":1e999}'),
        ("1e-9999", '{"name":"doc.htm","value":1e-9999}'),
        ("1.00000000000000001", '{"name":"doc.htm","value":1.00000000000000001}'),
        ("1E+03", '{"name":"doc.htm","value":1E+03}'),
        ("1.0", '{"name":"doc.htm","value":1.0}'),
    ],
)
def test_json_numeric_lexemes_are_preserved_exactly(
    number: str,
    expected: str,
) -> None:
    text = (
        '{"directory":{"name":"/Archives/edgar/data/1/000000000125000001","item":'
        + '[{"name":"doc.htm","value":'
        + number
        + "}]}}"
    )
    result = parse_accession_index_json(text, source_id="numeric-fidelity")

    assert not result.errors
    assert result.records[0].raw_metadata_json == expected


@pytest.mark.parametrize(
    "number",
    ["NaN", "Infinity", "-Infinity", "1e999999999999999999999999999999999"],
)
def test_nonfinite_or_unsupported_json_numbers_return_structured_errors(
    number: str,
) -> None:
    text = (
        '{"directory":{"name":"/Archives/edgar/data/1/000000000125000001","item":'
        f'[{{"name":"doc.htm","value":{number}}}]}}'
    )
    result = parse_accession_index_json(text, source_id="unsupported-number")

    assert result.records == ()
    assert "MALFORMED_JSON" in _error_codes(result)


def test_json_canonicalization_preserves_precision_and_order_for_large_inventory() -> None:
    items = ",".join(
        f'{{"name":"doc-{index}.htm","exact":1.00000000000000001}}'
        for index in range(10_000)
    )
    text = (
        '{"directory":{"name":"/Archives/edgar/data/1/000000000125000001","item":['
        + items
        + "]}}"
    )
    result = parse_accession_index_json(text, source_id="large-inventory")

    assert not result.errors
    assert len(result.records) == 10_000
    assert len({record.document_occurrence_id for record in result.records}) == 10_000
    assert result.records[0].raw_metadata_json == (
        '{"exact":1.00000000000000001,"name":"doc-0.htm"}'
    )


def test_non_string_inputs_return_actionable_errors() -> None:
    master = parse_global_master_index(
        None,  # type: ignore[arg-type]
        source_id="bad-master-type",
    )
    accession = parse_accession_index_json(
        [],  # type: ignore[arg-type]
        source_id="bad-json-type",
    )

    assert "INVALID_INPUT_TYPE" in _error_codes(master)
    assert "INVALID_INPUT_TYPE" in _error_codes(accession)


def test_invalid_source_identifiers_fail_without_raising() -> None:
    master = parse_global_master_index(
        _master_text(_master_row()),
        source_id="",  # type: ignore[arg-type]
    )
    accession = parse_accession_index_json(
        _index_json({"name": "doc.htm"}),
        source_id=None,  # type: ignore[arg-type]
    )

    assert "INVALID_SOURCE_ID" in _error_codes(master)
    assert master.records == ()
    assert "INVALID_SOURCE_ID" in _error_codes(accession)
    assert accession.records == ()

    invalid_path = parse_accession_index_json(
        _index_json({"name": "doc.htm"}),
        source_id="bad-source-path",
        source_path=" ",
    )
    assert "INVALID_SOURCE_PATH" in _error_codes(invalid_path)
    assert invalid_path.records == ()
