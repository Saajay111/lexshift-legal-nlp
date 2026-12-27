"""How discovery combines a filing's listing and header page."""

import itertools
import json
import sys
from datetime import date
from pathlib import Path

import pytest
from sec_synthetic import header_document, header_page, header_party

from lexshift.sec_discovery import (
    DiscoveryConfig,
    DiscoveryInput,
    DiscoveryInputKind,
    DocumentReason,
    DocumentRole,
    ReasonCount,
    discover_from_inputs,
    discovery_to_manifest,
    resume_discovery,
)
from lexshift.sec_manifest import validate_sec_manifest
from lexshift.sec_schema import FailureCategory, RequestOutcome

SYNTHETIC_DIR = Path(__file__).parent / "fixtures" / "sec_synthetic_filing"
SYNTHETIC_ACCESSION = "9999999903-25-000001"
ACCESSION = "0000000001-25-000001"
TIME = "2025-04-01T12:00:00Z"
CONFIG = DiscoveryConfig(date(2021, 1, 1), date(2025, 12, 31), TIME)
PRIMARY = header_document("8-K", "1", "main.htm")
EXHIBIT = header_document("EX-10.1", "2", "ex10.htm")


def _folder(accession: str, cik: str) -> str:
    return f"https://example.com/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"


def _master(*rows: str) -> DiscoveryInput:
    header = "CIK|Company Name|Form Type|Date Filed|Filename"
    return DiscoveryInput(
        DiscoveryInputKind.MASTER_INDEX,
        "https://example.com/master.idx",
        TIME,
        text="\n".join((header, *rows, "")),
    )


def _row(cik: str = "1", accession: str = ACCESSION, form: str = "8-K") -> str:
    return f"{cik}|Company {cik}|{form}|2025-01-03|edgar/data/{cik}/{accession}.txt"


def _listing(
    *names: str, accession: str = ACCESSION, cik: str = "1", text: str | None = None
) -> DiscoveryInput:
    directory = {
        "item": [{"name": name, "type": "text.gif", "size": ""} for name in names],
        "name": f"/Archives/edgar/data/{cik}/{accession.replace('-', '')}",
    }
    return DiscoveryInput(
        DiscoveryInputKind.ACCESSION_INDEX,
        _folder(accession, cik) + "index.json",
        TIME,
        text=text or json.dumps({"directory": directory}),
        accession_number=accession,
    )


def _header(
    *documents: str,
    accession: str = ACCESSION,
    cik: str = "1",
    text: str | None = None,
    **page: object,
) -> DiscoveryInput:
    return DiscoveryInput(
        DiscoveryInputKind.HEADER_PAGE,
        _folder(accession, cik) + f"{accession}-index-headers.html",
        TIME,
        text=text or header_page(*documents, accession=accession, **page),
        accession_number=accession,
    )


def _failed_header() -> DiscoveryInput:
    return DiscoveryInput(
        DiscoveryInputKind.HEADER_PAGE,
        _folder(ACCESSION, "1") + f"{ACCESSION}-index-headers.html",
        TIME,
        outcome=RequestOutcome.FAILED,
        http_status=404,
        failure_category=FailureCategory.FILING_INDEX_UNAVAILABLE,
        accession_number=ACCESSION,
    )


def _discover(*inputs: DiscoveryInput):
    return discover_from_inputs(inputs, CONFIG)


def _codes(issues) -> list[str]:
    return [issue.code for issue in issues]


def _summary(result) -> dict[str, tuple[DocumentRole, DocumentReason | None]]:
    return {item.occurrence.filename: (item.role, item.reason) for item in result.documents}


def _synthetic_inputs() -> tuple[DiscoveryInput, ...]:
    def read(name: str) -> str:
        return (SYNTHETIC_DIR / name).read_text(encoding="utf-8")

    accession, cik = SYNTHETIC_ACCESSION, "9999999901"
    master = _master()
    return (
        DiscoveryInput(master.kind, master.requested_url, TIME, text=read("master.idx")),
        _listing(accession=accession, cik=cik, text=read("index.json")),
        _header(
            accession=accession, cik=cik, text=read(f"{accession}-index-headers.html")
        ),
    )


def test_synthetic_matching_set_goes_from_master_row_to_manifest_exhibit() -> None:
    result = _discover(*_synthetic_inputs())

    assert result.errors == ()
    assert result.warnings == ()
    submission_file = (DocumentRole.UNCLASSIFIED, DocumentReason.SUBMISSION_FILE)
    assert _summary(result) == {
        f"{SYNTHETIC_ACCESSION}-index-headers.html": submission_file,
        f"{SYNTHETIC_ACCESSION}-index.html": submission_file,
        f"{SYNTHETIC_ACCESSION}.txt": submission_file,
        "atlas-8k.htm": (DocumentRole.PRIMARY, None),
        "atlas-ex101.htm": (DocumentRole.EXHIBIT_CANDIDATE, None),
        "atlas-ex991.htm": (DocumentRole.EXHIBIT_CANDIDATE, None),
        "logo.jpg": (DocumentRole.OTHER, None),
    }
    assert result.headers[0].header.roles_by_cik == {
        "9999999901": ("FILER",),
        "9999999902": ("FILER",),
    }

    manifest, issues = discovery_to_manifest(result)
    assert issues == ()
    assert validate_sec_manifest(manifest) == []
    assert [item.name for item in manifest.registrants] == [
        "ATLAS QUARRY & SUPPLY INC",
        "ATLAS QUARRY FINANCE LLC",
    ]
    assert len(manifest.filings) == 1
    exhibit = manifest.exhibits[0]
    assert exhibit.document_type == "EX-10.1"
    assert exhibit.index_row_sequence == "2"
    assert exhibit.description == "SUPPLY AGREEMENT, R&D PRODUCTS"
    assert exhibit.source_url == _folder(SYNTHETIC_ACCESSION, "9999999901") + "atlas-ex101.htm"
    kinds = {item.observation_id: item.kind for item in result.completed_request_metadata}
    assert [kinds[value] for value in exhibit.provenance_ids] == [
        DiscoveryInputKind.ACCESSION_INDEX,
        DiscoveryInputKind.HEADER_PAGE,
    ]
    assert [kinds[value] for value in manifest.filings[0].provenance_ids] == [
        DiscoveryInputKind.MASTER_INDEX,
        DiscoveryInputKind.ACCESSION_INDEX,
        DiscoveryInputKind.HEADER_PAGE,
    ]


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
def test_inputs_may_arrive_in_any_order_and_across_resumes(order: tuple[int, ...]) -> None:
    inputs = [_synthetic_inputs()[index] for index in order]
    fresh = _discover(*_synthetic_inputs())
    assert _discover(*inputs) == fresh

    resumed = _discover()
    for item in inputs:
        resumed = resume_discovery(resumed, (item,), CONFIG)
    assert resumed == fresh
    assert resume_discovery(resumed, inputs, CONFIG) == fresh


@pytest.mark.parametrize(
    ("header", "reason"),
    [
        ((), DocumentReason.HEADER_NOT_SUPPLIED),
        ((_failed_header(),), DocumentReason.HEADER_UNUSABLE),
        ((_header(text="<PRE></PRE>"),), DocumentReason.HEADER_UNUSABLE),
        ((_header(text=header_page(accession="0000000002-25-000001")),),
         DocumentReason.HEADER_UNUSABLE),
    ],
)
def test_without_a_usable_header_files_stay_unclassified(
    header: tuple[DiscoveryInput, ...], reason: DocumentReason
) -> None:
    result = _discover(
        _master(_row()), _listing("main.htm", "ex10.htm", f"{ACCESSION}.txt"), *header
    )
    assert _summary(result) == {
        "main.htm": (DocumentRole.UNCLASSIFIED, reason),
        "ex10.htm": (DocumentRole.UNCLASSIFIED, reason),
        f"{ACCESSION}.txt": (DocumentRole.UNCLASSIFIED, DocumentReason.SUBMISSION_FILE),
    }
    assert _codes(result.warnings) == ["MISSING_HEADER_PAGE"]
    assert bool(result.errors) == bool(header)
    assert ReasonCount(reason, "document", 2) in result.counts_by_reason
    manifest, issues = discovery_to_manifest(result)
    assert len(manifest.filings) == 1
    assert manifest.exhibits == ()
    assert issues == ()


def test_missing_listing_uses_the_header_with_a_warning() -> None:
    result = _discover(_master(_row()), _header(PRIMARY, EXHIBIT))
    assert result.errors == ()
    assert _codes(result.warnings) == ["MISSING_ACCESSION_INDEX"]
    assert _summary(result) == {
        "main.htm": (DocumentRole.PRIMARY, None),
        "ex10.htm": (DocumentRole.EXHIBIT_CANDIDATE, None),
    }
    manifest, issues = discovery_to_manifest(result)
    assert issues == ()
    assert manifest.exhibits[0].source_url == _folder(ACCESSION, "1") + "ex10.htm"


def test_file_in_the_header_but_not_listed_is_held_back() -> None:
    result = _discover(
        _master(_row()), _listing("main.htm", "EX10.htm"), _header(PRIMARY, EXHIBIT)
    )
    assert _codes(result.errors) == ["FILE_NOT_LISTED"]
    # Names must match exactly, including case.
    assert _summary(result) == {
        "main.htm": (DocumentRole.PRIMARY, None),
        "EX10.htm": (DocumentRole.UNCLASSIFIED, DocumentReason.NOT_IN_HEADER),
        "ex10.htm": (DocumentRole.EXHIBIT_CANDIDATE, DocumentReason.FILE_NOT_LISTED),
    }
    manifest, issues = discovery_to_manifest(result)
    assert manifest.exhibits == ()
    assert _codes(issues) == ["MANIFEST_DOCUMENT_HELD"]
    assert "FILE_NOT_LISTED" in issues[0].message


def test_files_missing_from_the_header_give_one_warning_with_a_count() -> None:
    extra = [f"R{number}.htm" for number in range(1, 6)]
    submission = [f"{ACCESSION}{end}" for end in (".txt", "-index.html", "-index-headers.html")]
    result = _discover(
        _master(_row()),
        _listing("main.htm", "ex10.htm", *extra, *submission),
        _header(PRIMARY, EXHIBIT),
    )
    assert result.errors == ()
    assert _codes(result.warnings) == ["FILES_NOT_IN_HEADER"]
    assert result.warnings[0].message.startswith("5 listed files")
    assert result.counts_by_reason == (
        ReasonCount(DocumentReason.NOT_IN_HEADER, "document", 5),
        ReasonCount(DocumentReason.SUBMISSION_FILE, "document", 3),
    )


def test_filename_repeated_in_the_header_holds_both_entries() -> None:
    result = _discover(
        _master(_row()),
        _listing("main.htm", "ex10.htm"),
        _header(PRIMARY, EXHIBIT, header_document("EX-10.2", "3", "ex10.htm")),
    )
    assert _codes(result.errors) == ["DUPLICATE_HEADER_FILENAME"]
    held = [item for item in result.documents if item.reason is not None]
    assert [(item.occurrence.document_type, item.reason) for item in held] == [
        ("EX-10.1", DocumentReason.DUPLICATE_HEADER_FILENAME),
        ("EX-10.2", DocumentReason.DUPLICATE_HEADER_FILENAME),
    ]
    assert len({item.occurrence.document_occurrence_id for item in result.documents}) == 3
    assert discovery_to_manifest(result)[0].exhibits == ()


def test_filename_repeated_in_the_listing_holds_both_rows() -> None:
    result = _discover(
        _master(_row()),
        _listing("main.htm", "ex10.htm", "ex10.htm"),
        _header(PRIMARY, EXHIBIT),
    )
    assert [item.reason for item in result.documents] == [
        None,
        DocumentReason.DUPLICATE_LISTED_FILENAME,
        DocumentReason.DUPLICATE_LISTED_FILENAME,
    ]
    assert discovery_to_manifest(result)[0].exhibits == ()


def test_header_entry_without_a_usable_filename_or_type_stays_with_a_reason() -> None:
    result = _discover(
        _master(_row()),
        _listing("main.htm", "ex10.htm"),
        _header(
            PRIMARY,
            header_document(None, "2", "ex10.htm"),
            header_document("EX-10.2", "3", "../up.htm"),
        ),
    )
    assert _summary(result) == {
        "main.htm": (DocumentRole.PRIMARY, None),
        "ex10.htm": (DocumentRole.UNCLASSIFIED, DocumentReason.HEADER_TYPE_MISSING),
        "": (DocumentRole.EXHIBIT_CANDIDATE, DocumentReason.INVALID_HEADER_ENTRY),
    }
    assert discovery_to_manifest(result)[0].exhibits == ()


def test_different_form_type_holds_the_documents_back() -> None:
    result = _discover(
        _master(_row()),
        _listing("main.htm", "ex10.htm"),
        _header(PRIMARY, EXHIBIT, form="8-K/A"),
    )
    assert _codes(result.errors) == ["HEADER_FORM_CONFLICT"]
    assert "8-K/A" in result.errors[0].message
    assert {item.reason for item in result.documents} == {DocumentReason.HEADER_FORM_CONFLICT}
    manifest, issues = discovery_to_manifest(result)
    assert len(manifest.filings) == 1
    assert manifest.exhibits == ()
    assert _codes(issues) == ["MANIFEST_DOCUMENT_HELD"]


def test_different_date_warns_and_uses_the_master_date() -> None:
    result = _discover(
        _master(_row()),
        _listing("main.htm", "ex10.htm"),
        _header(PRIMARY, EXHIBIT, filed="20250106"),
    )
    assert result.errors == ()
    assert _codes(result.warnings) == ["HEADER_DATE_DIFFERS"]
    assert "2025-01-03" in result.warnings[0].message
    assert "2025-01-06" in result.warnings[0].message
    assert result.headers[0].header.filing_date == "2025-01-06"
    manifest, _ = discovery_to_manifest(result)
    assert manifest.filings[0].filing_date == "2025-01-03"
    assert len(manifest.exhibits) == 1


def test_different_companies_warn_without_adding_a_registrant() -> None:
    result = _discover(
        _master(_row()),
        _listing("main.htm", "ex10.htm"),
        _header(
            PRIMARY,
            EXHIBIT,
            parties=(header_party(), header_party("FILED BY", "0000000007", "Other Co")),
        ),
    )
    assert _codes(result.warnings) == ["HEADER_CIKS_DIFFER"]
    assert "0000000007" in result.warnings[0].message
    manifest, _ = discovery_to_manifest(result)
    assert [item.cik for item in manifest.registrants] == ["1"]


def _two_cik_parties() -> tuple[str, ...]:
    return header_party(), header_party(cik="0000000020", name="Company 20")


def test_identical_pages_from_two_cik_folders_use_the_lowest_cik() -> None:
    names = ("main.htm", "ex10.htm")
    pages = [
        _header(PRIMARY, EXHIBIT, cik=cik, parties=_two_cik_parties()) for cik in ("20", "1")
    ]
    result = _discover(
        _master(_row("1"), _row("20")),
        _listing(*names, cik="20"),
        _listing(*names, cik="1"),
        *pages,
    )
    assert result.errors == ()
    assert result.warnings == ()
    assert len(result.documents) == 2
    assert {item.source_url for item in result.documents} == {
        _folder(ACCESSION, "1") + name for name in names
    }
    assert all(len(item.request_observation_ids) == 5 for item in result.filings)
    assert len(discovery_to_manifest(result)[0].exhibits) == 1


def test_different_pages_from_two_cik_folders_are_an_error() -> None:
    result = _discover(
        _master(_row("1"), _row("20")),
        _listing("main.htm", "ex10.htm"),
        _header(PRIMARY, EXHIBIT, parties=_two_cik_parties()),
        _header(PRIMARY, cik="20", parties=_two_cik_parties()),
    )
    assert _codes(result.errors) == ["HEADER_PAGES_DISAGREE"]
    assert set(_summary(result).values()) == {
        (DocumentRole.UNCLASSIFIED, DocumentReason.HEADER_PAGES_DISAGREE)
    }
    assert len(result.headers) == 2


def test_disagreeing_pages_still_show_files_that_the_listing_lacks() -> None:
    result = _discover(
        _master(_row("1"), _row("20")),
        _listing("main.htm"),
        _header(PRIMARY, EXHIBIT, parties=_two_cik_parties()),
        _header(PRIMARY, cik="20", parties=_two_cik_parties()),
    )
    assert _summary(result) == dict.fromkeys(
        ("main.htm", "ex10.htm"),
        (DocumentRole.UNCLASSIFIED, DocumentReason.HEADER_PAGES_DISAGREE),
    )
    assert len(result.documents) == 2


def test_different_listings_from_two_cik_folders_are_an_error() -> None:
    result = _discover(
        _master(_row("1"), _row("20")),
        _listing("main.htm", "ex10.htm"),
        _listing("main.htm", cik="20"),
        _header(PRIMARY, EXHIBIT, parties=_two_cik_parties()),
    )
    assert _codes(result.errors) == ["LISTINGS_DISAGREE"]
    assert len(result.documents) == 3
    assert {item.reason for item in result.documents} == {DocumentReason.LISTINGS_DISAGREE}
    assert discovery_to_manifest(result)[0].exhibits == ()


def test_documents_of_a_filing_that_is_not_in_scope_are_kept_with_a_reason() -> None:
    result = _discover(
        _master(_row(form="4")), _listing("main.htm", "ex10.htm"), _header(PRIMARY, EXHIBIT)
    )
    assert _codes(result.errors) == ["ORPHAN_ACCESSION_INDEX", "ORPHAN_HEADER_PAGE"]
    assert {item.reason for item in result.documents} == {DocumentReason.NO_MATCHING_FILING}
    manifest, issues = discovery_to_manifest(result)
    assert manifest.exhibits == ()
    assert "MANIFEST_ORPHAN_EXHIBIT" in _codes(issues)


def test_ex_101_files_are_exhibit_candidates_and_icons_are_never_types() -> None:
    result = _discover(
        _master(_row()),
        _listing("main.htm", "a.xsd", "R1.htm"),
        _header(
            PRIMARY,
            header_document("EX-101.SCH", "3", "a.xsd"),
            header_document("XML", "7", "R1.htm"),
        ),
    )
    assert {item.occurrence.document_type for item in result.documents} == {
        "8-K", "EX-101.SCH", "XML",
    }
    assert _summary(result)["a.xsd"] == (DocumentRole.EXHIBIT_CANDIDATE, None)
    assert _summary(result)["R1.htm"] == (DocumentRole.OTHER, None)


def test_two_possible_primary_documents_are_not_guessed() -> None:
    result = _discover(
        _master(_row()), _header(PRIMARY, header_document("8-K", "1", "copy.htm"))
    )
    assert {item.role for item in result.documents} == {DocumentRole.OTHER}
    assert "MISSING_PRIMARY_DOCUMENT" in _codes(result.warnings)


def _instructions_run(action) -> int:
    """Count bytecode instructions run in the discovery module.

    The count does not depend on machine speed, and unlike a line count it sees
    every pass of a loop inside a one-line comprehension.
    """
    count = 0

    def trace(frame, event, _arg):
        nonlocal count
        if not frame.f_code.co_filename.endswith("sec_discovery.py"):
            return None
        frame.f_trace_opcodes = True
        frame.f_trace_lines = False
        if event == "opcode":
            count += 1
        return trace

    previous = sys.gettrace()
    sys.settrace(trace)
    try:
        action()
    finally:
        sys.settrace(previous)
    return count


def _many_filings(count: int) -> tuple[DiscoveryInput, ...]:
    accessions = [f"0000000001-25-{number:06}" for number in range(1, count + 1)]
    return (
        _master(*(_row(accession=accession) for accession in accessions)),
        *(_listing("main.htm", "ex10.htm", accession=value) for value in accessions),
        *(_header(PRIMARY, EXHIBIT, accession=value) for value in accessions),
    )


def test_work_grows_in_step_with_the_number_of_filings() -> None:
    """Each extra filing must cost the same, however many filings there already are."""
    def discover_resume_convert(count: int) -> int:
        master, *pending = _many_filings(count)
        results = []

        def action() -> None:
            previous = discover_from_inputs((master,), CONFIG)
            results.append(resume_discovery(previous, pending, CONFIG))
            results.append(resume_discovery(results[0], pending, CONFIG))
            results.append(discovery_to_manifest(results[1])[0])

        instructions = _instructions_run(action)
        assert len(results[2].exhibits) == count
        return instructions

    # Python 3.13 undercounts the first run, so one uncounted run warms up the code.
    discover_resume_convert(1)
    step = 30
    small, medium, large = (discover_resume_convert(step * n) for n in (1, 2, 3))
    assert small > 0
    # Linear work cancels out here. One scan of every filing per filing leaves at
    # least about ten instructions for each pair.
    growth_per_pair = ((large - medium) - (medium - small)) / step**2
    assert abs(growth_per_pair) < 2
