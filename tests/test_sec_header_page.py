"""Header-page parser tests. The page builder below makes synthetic pages only."""

from pathlib import Path

import pytest

from lexshift.sec_header_page import parse_filing_header_page

REAL_DIR = Path(__file__).parent / "fixtures" / "sec_real"
REAL_PAGE = REAL_DIR / "0001193125-24-152391-index-headers.html"
ACCESSION = "0000000001-25-000001"


def _document(
    document_type: str | None = "EX-10.1",
    sequence: str | None = "2",
    filename: str | None = "ex10.htm",
    description: str | None = "AGREEMENT",
    *,
    close: bool = True,
) -> str:
    fields = (
        ("TYPE", document_type),
        ("SEQUENCE", sequence),
        ("FILENAME", filename),
        ("DESCRIPTION", description),
    )
    lines = ["&lt;DOCUMENT&gt;"]
    lines += [f"&lt;{tag}&gt;{value}" for tag, value in fields if value is not None]
    lines += ["&lt;TEXT&gt;", f'<a href="other.htm">Document - file: {filename}</a><br>']
    if close:
        lines.append("&lt;/DOCUMENT&gt;")
    return "\n".join(lines)


PRIMARY = _document("8-K", "1", "main.htm", "8-K")


def _party(
    role: str = "FILER",
    cik: str = "0000000001",
    name: str = "Synthetic Issuer",
    *,
    former: str | None = None,
    form: str = "8-K",
) -> str:
    text = (
        f"{role}:\n\n\tCOMPANY DATA:\t\n"
        f"\t\tCOMPANY CONFORMED NAME:\t\t\t{name}\n"
        f"\t\tCENTRAL INDEX KEY:\t\t\t{cik}\n\n"
        f"\tFILING VALUES:\n\t\tFORM TYPE:\t\t{form}\n"
    )
    if former is not None:
        text += (
            "\n\tFORMER COMPANY:\t\n"
            f"\t\tFORMER CONFORMED NAME:\t{former}\n"
            "\t\tDATE OF NAME CHANGE:\t20200101\n"
        )
    return text


def _page(
    *documents: str,
    parties: tuple[str, ...] = (_party(),),
    accession: str = ACCESSION,
    form: str = "8-K",
    filed: str = "20250103",
    count: str | None = None,
    copy_accession: str | None = None,
    copy_form: str | None = None,
) -> str:
    documents = documents or (PRIMARY, _document())
    return "\n".join(
        (
            f"<HTML><HEAD><TITLE>SEC EDGAR Submission {accession}</TITLE>",
            "<!--",
            f"<SEC-HEADER>{accession}.hdr.sgml : {filed}",
            f"<ACCESSION-NUMBER>{copy_accession or accession}",
            f"<TYPE>{copy_form or form}",
            "</SEC-HEADER>",
            "-->",
            "</HEAD><BODY>",
            f"<PRE>&lt;SEC-DOCUMENT&gt;{accession}-index.html : {filed}",
            f"&lt;SEC-HEADER&gt;{accession}.hdr.sgml : {filed}",
            f"&lt;ACCEPTANCE-DATETIME&gt;{filed}080602",
            f"ACCESSION NUMBER:\t\t{accession}",
            f"CONFORMED SUBMISSION TYPE:\t{form}",
            f"PUBLIC DOCUMENT COUNT:\t\t{count or len(documents)}",
            f"FILED AS OF DATE:\t\t{filed}",
            "",
            *parties,
            "&lt;/SEC-HEADER&gt;",
            *documents,
            "&lt;/SEC-DOCUMENT&gt;</PRE></BODY></HTML>",
        )
    )


def _parse(text: object, **updates: object):
    return parse_filing_header_page(text, source_id="header", **updates)


def _codes(issues) -> list[str]:
    return [issue.code for issue in issues]


def test_real_header_page_gives_types_sequences_and_the_filer() -> None:
    result = _parse(
        REAL_PAGE.read_text(encoding="utf-8"), accession_number="0001193125-24-152391"
    )

    assert result.errors == ()
    # The page declares 14 documents but lists 13.
    assert _codes(result.warnings) == ["DOCUMENT_COUNT_MISMATCH"]
    header = result.header
    assert header is not None
    assert header.accession_number == "0001193125-24-152391"
    assert header.form_type == "8-K"
    assert header.filing_date == "2024-06-03"
    assert header.declared_document_count == 14
    assert [(p.role, p.cik, p.company_name) for p in header.parties] == [
        ("FILER", "0001804591", "23andMe Holding Co.")
    ]
    assert [(d.sequence, d.document_type, d.filename) for d in header.documents] == [
        ("1", "8-K", "d836506d8k.htm"),
        ("2", "EX-99.1", "d836506dex991.htm"),
        ("3", "EX-101.SCH", "me-20240603.xsd"),
        ("4", "EX-101.LAB", "me-20240603_lab.xml"),
        ("5", "EX-101.PRE", "me-20240603_pre.xml"),
        ("7", "XML", "R1.htm"),
        ("8", "EXCEL", "Financial_Report.xlsx"),
        ("9", "XML", "Show.js"),
        ("10", "XML", "report.css"),
        ("12", "XML", "FilingSummary.xml"),
        ("15", "JSON", "MetaLinks.json"),
        ("16", "ZIP", "0001193125-24-152391-xbrl.zip"),
        ("18", "XML", "d836506d8k_htm.xml"),
    ]


@pytest.mark.parametrize("path", sorted((REAL_DIR / "header_excerpts").iterdir()))
def test_derived_plain_tag_excerpts_are_not_header_pages(path: Path) -> None:
    result = _parse(path.read_text(encoding="utf-8"))
    assert result.header is None
    assert _codes(result.errors) == ["MISSING_HEADER_SECTION"]


@pytest.mark.parametrize("path", sorted((REAL_DIR / "header_excerpts").iterdir()))
def test_excerpt_header_text_is_understood_once_escaped_into_a_page(path: Path) -> None:
    """Role and type evidence from the derived excerpts, in a synthetic page wrapper."""
    raw = path.read_text(encoding="utf-8")
    escaped = raw.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    header = _parse(f"<PRE>{escaped}</PRE>").header
    assert header is not None
    parties = [(party.role, party.cik) for party in header.parties]
    types = [document.document_type for document in header.documents]
    if path.stem == "0001104659-25-002604":
        # One party block says SC 13D/A; the filing itself is an SC TO-T/A.
        assert header.form_type == "SC TO-T/A"
        assert parties == [
            ("SUBJECT COMPANY", "0001376139"),
            ("SUBJECT COMPANY", "0001376139"),
            ("FILED BY", "0001034563"),
        ]
        assert header.roles_by_cik == {
            "0001376139": ("SUBJECT COMPANY",),
            "0001034563": ("FILED BY",),
        }
        assert [party.company_name for party in header.parties] == [
            "CVR ENERGY INC",
            "CVR ENERGY INC",
            "ICAHN ENTERPRISES HOLDINGS L.P.",
        ]
    elif path.stem == "0001193125-24-100942":
        assert parties == [("FILER", "0001100663")] * 2
        assert header.roles_by_cik == {"0001100663": ("FILER",)}
    else:
        assert parties == [("FILER", "0000320193")]
        assert "EX-10.19" in types
        assert "GRAPHIC" in types
        graphic = header.documents[types.index("GRAPHIC")]
        assert graphic.description is None
    assert types[0] == header.form_type
    assert header.documents[0].sequence == "1"


def test_former_name_is_not_a_party_and_unstated_roles_are_not_inferred() -> None:
    header = _parse(
        _page(parties=(
            _party("SUBJECT COMPANY", "0000000001", "Target Co", former="Old Target"),
            _party("FILED BY", "0000000002", "Buyer Co", form="SC 13D"),
            _party("SUBJECT COMPANY", "1", "Target Co"),
        ))
    ).header
    assert header is not None
    assert [party.company_name for party in header.parties] == [
        "Target Co", "Buyer Co", "Target Co",
    ]
    assert header.roles_by_cik == {
        "0000000001": ("SUBJECT COMPANY",),
        "0000000002": ("FILED BY",),
    }


def test_values_are_unescaped_once_and_cannot_pose_as_tags() -> None:
    header = _parse(
        _page(
            PRIMARY,
            _document(
                filename="a&amp;b.htm",
                description="R&amp;D &lt;TYPE&gt;EX-99 &amp;lt;DOCUMENT&amp;gt; &copy R&D",
            ),
        )
    ).header
    assert header is not None
    document = header.documents[1]
    assert document.document_type == "EX-10.1"
    assert document.filename == "a&b.htm"
    assert document.description == "R&D <TYPE>EX-99 &lt;DOCUMENT&gt; &copy R&D"


@pytest.mark.parametrize("separator", ["\u2028", "\u2029"])
def test_unicode_line_separators_do_not_start_a_new_tag_line(separator: str) -> None:
    result = _parse(
        _page(PRIMARY, _document(description=f"TERMS{separator}&lt;TYPE&gt;EX-99"))
    )
    assert result.errors == ()
    assert result.header is not None
    assert result.header.documents[1].document_type == "EX-10.1"


def test_link_targets_are_ignored() -> None:
    header = _parse(_page()).header
    assert header is not None
    assert [item.filename for item in header.documents] == ["main.htm", "ex10.htm"]


def test_missing_optional_fields_and_sequence_gaps_are_kept() -> None:
    result = _parse(_page(PRIMARY, _document("GRAPHIC", "7", "logo.jpg", None)))
    assert result.errors == ()
    assert result.warnings == ()
    assert result.header is not None
    assert result.header.documents[1].sequence == "7"
    assert result.header.documents[1].description is None


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "MISSING_HEADER_SECTION"),
        (_page().replace("<PRE>", "<DIV>"), "MISSING_HEADER_SECTION"),
        (_page() + "<PRE></PRE>", "MISSING_HEADER_SECTION"),
        (_page().replace("&lt;/SEC-HEADER&gt;\n", ""), "UNCLOSED_HEADER"),
        (_page().replace("&lt;SEC-HEADER&gt;", ""), "UNCLOSED_HEADER"),
        (_page(PRIMARY, _document(close=False)), "UNCLOSED_DOCUMENT"),
        (_page(_document("8-K", "1", "m.htm", close=False), _document()), "UNCLOSED_DOCUMENT"),
        (_page().replace("&lt;/SEC-DOCUMENT&gt;", "&lt;/DOCUMENT&gt;"), "UNCLOSED_DOCUMENT"),
        (_page(accession="0000000001-25-1"), "INVALID_HEADER_ACCESSION"),
        (_page(accession="0000000001-25-000002"), "ACCESSION_MISMATCH"),
        (_page(copy_accession="0000000001-25-000002"), "HEADER_COPY_MISMATCH"),
        (_page(copy_form="10-K"), "HEADER_COPY_MISMATCH"),
        (_page().replace("<ACCESSION-NUMBER>", "<X>"), "HEADER_COPY_MISMATCH"),
        (_page().replace("CONFORMED SUBMISSION TYPE:\t8-K", ""), "INVALID_HEADER_FORM"),
        (
            _page().replace(
                "CONFORMED SUBMISSION TYPE:\t8-K",
                "CONFORMED SUBMISSION TYPE:\t8-K\nCONFORMED SUBMISSION TYPE:\t10-K",
            ),
            "INVALID_HEADER_FORM",
        ),
        (_page().replace("AGREEMENT", "A\x00B"), "INVALID_INPUT_CONTROL_CHARACTER"),
        (_page().replace("AGREEMENT", "A\ud800B"), "INVALID_INPUT_ENCODING"),
        (None, "INVALID_INPUT_TYPE"),
    ],
)
def test_untrustworthy_pages_are_rejected_whole(text: object, code: str) -> None:
    result = _parse(text, accession_number=ACCESSION)
    assert result.header is None
    assert _codes(result.errors) == [code]


@pytest.mark.parametrize(
    ("document", "code"),
    [
        (_document(filename=None), "INVALID_DOCUMENT_PATH"),
        (_document(filename="../up.htm"), "INVALID_DOCUMENT_PATH"),
        (_document(filename="a/b.htm"), "INVALID_DOCUMENT_PATH"),
        (_document(sequence="zero"), "INVALID_SEQUENCE"),
        (_document(sequence="0"), "INVALID_SEQUENCE"),
        (_document(sequence=None), "INVALID_SEQUENCE"),
        (_document(sequence="1"), "DUPLICATE_SEQUENCE"),
        (_document(document_type=None), "INVALID_DOCUMENT_TYPE"),
        (_document(document_type=" "), "INVALID_DOCUMENT_TYPE"),
        (_document(description="A\n&lt;TYPE&gt;EX-99"), "INVALID_DOCUMENT_TYPE"),
        (_document(description="A&#10;B"), "INVALID_DESCRIPTION"),
    ],
)
def test_bad_document_fields_are_errors_but_the_entry_stays(document: str, code: str) -> None:
    result = _parse(_page(PRIMARY, document))
    assert _codes(result.errors) == [code]
    assert result.header is not None
    assert len(result.header.documents) == 2


def test_unusual_header_fields_are_warnings() -> None:
    result = _parse(
        _page(
            _document("8-K", "1", "main.htm").replace(
                "&lt;TEXT&gt;", "&lt;FLAWED&gt;yes\n&lt;TEXT&gt;"
            ),
            filed="20251399",
            count="many",
            parties=(_party(cik="0"),),
        ).replace("<!--", "").replace("-->", "")
    )
    assert result.errors == ()
    assert sorted(_codes(result.warnings)) == [
        "HEADER_COPY_MISSING",
        "INVALID_DOCUMENT_COUNT",
        "INVALID_HEADER_DATE",
        "INVALID_PARTY_CIK",
        "UNRECOGNIZED_HEADER_LINE",
    ]
    assert result.header is not None
    assert result.header.filing_date is None
    assert result.header.declared_document_count is None
    assert result.header.parties[0].cik is None


def test_source_labels_are_checked_and_parsing_is_deterministic() -> None:
    assert _codes(parse_filing_header_page(_page(), source_id=" x ").errors) == [
        "INVALID_SOURCE_ID"
    ]
    assert _codes(_parse(_page(), source_path="a\nb").errors) == ["INVALID_SOURCE_PATH"]
    assert _codes(_parse(_page(), accession_number="bad").errors) == [
        "INVALID_ACCESSION_NUMBER"
    ]
    first, second = _parse(_page()), _parse(_page())
    assert first == second
    assert _parse(_page().replace("\n", "\r\n")).header.documents[1].filename == "ex10.htm"
