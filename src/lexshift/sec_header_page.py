"""Offline parser for a filing's ``-index-headers.html`` page."""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass

from lexshift.sec_filing_index import (
    ParseIssue,
    SourceProvenance,
    _canonical_cik,
    _issue,
    _parse_accession_number,
    _parse_master_date,
    _provenance,
    _safe_relative_path,
    _source_artifact_sha256,
    _stable_id,
    _valid_cik,
    _valid_source_label,
)

_PRE_TAG_RE = re.compile(r"</?PRE>", re.IGNORECASE)
_COPY_FIELD_RE = re.compile(r"^<(ACCESSION-NUMBER|TYPE)>(.*)$", re.MULTILINE)
# Only an escaped tag at the start of a line counts, so a value cannot pose as one.
_TAG_RE = re.compile(r"&lt;(/?[A-Z][A-Z0-9-]*)&gt;(.*)")
_LABEL_RE = re.compile(r"(\s*)([A-Z][^:]*):(.*)")
_ENTITY_RE = re.compile(r"&(?:#[0-9]+|#[xX][0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]*);")
# str.splitlines would also split on characters that can occur inside a value.
_LINE_RE = re.compile(r"\r\n|\r|\n")
_DOCUMENT_FIELDS = ("TYPE", "SEQUENCE", "FILENAME", "DESCRIPTION")


@dataclass(frozen=True)
class HeaderParty:
    """One source block, with the role exactly as the page states it."""

    role: str
    cik: str | None
    company_name: str | None
    record_location: str


@dataclass(frozen=True)
class HeaderDocument:
    """One document block. A field is ``None`` when it is absent or invalid."""

    document_occurrence_id: str
    document_order: int
    document_type: str | None
    sequence: str | None
    filename: str | None
    description: str | None
    record_location: str


@dataclass(frozen=True)
class FilingHeader:
    accession_number: str
    form_type: str
    filing_date: str | None
    declared_document_count: int | None
    parties: tuple[HeaderParty, ...]
    documents: tuple[HeaderDocument, ...]
    provenance: SourceProvenance

    @property
    def roles_by_cik(self) -> dict[str, tuple[str, ...]]:
        """Stated roles for each ten-digit CIK, without repeats."""
        roles: dict[str, dict[str, None]] = {}
        for party in self.parties:
            if party.cik is not None:
                roles.setdefault(_canonical_cik(party.cik), {})[party.role] = None
        return {cik: tuple(values) for cik, values in roles.items()}


@dataclass(frozen=True)
class HeaderPageParseResult:
    """``header`` is ``None`` when the page as a whole cannot be trusted."""

    header: FilingHeader | None
    errors: tuple[ParseIssue, ...]
    warnings: tuple[ParseIssue, ...]


class _RejectedPage(Exception):
    def __init__(self, code: str, message: str, location: str = "file") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.location = location


def _unescape_once(value: str) -> str:
    return _ENTITY_RE.sub(lambda match: html.unescape(match.group()), value)


def _has_control(value: str, allowed: str = "") -> bool:
    return any(
        unicodedata.category(character) == "Cc" and character not in allowed
        for character in value
    )


@dataclass
class _Block:
    line_number: int
    values: dict[str, list[str]]


@dataclass
class _Sections:
    fields: dict[str, list[str]]
    parties: list[tuple[str, _Block]]
    documents: list[_Block]
    unrecognized: list[tuple[int, str]]


def _read_sections(lines: list[tuple[int, str]]) -> _Sections:
    """Split the page text into header fields, party blocks, and document blocks."""
    sections = _Sections({}, [], [], [])
    state = "before header"
    party: _Block | None = None
    for number, line in lines:
        tag_match = _TAG_RE.fullmatch(line)
        tag = tag_match.group(1) if tag_match else None
        if state in {"document", "text"}:
            if tag in {"DOCUMENT", "/SEC-DOCUMENT", "SEC-HEADER"}:
                raise _RejectedPage(
                    "UNCLOSED_DOCUMENT",
                    "a document block is not closed.",
                    f"line:{sections.documents[-1].line_number}",
                )
            if tag == "/DOCUMENT":
                state = "between"
            elif state == "text":
                continue
            elif tag == "TEXT":
                state = "text"
            elif tag in _DOCUMENT_FIELDS:
                sections.documents[-1].values.setdefault(tag, []).append(
                    tag_match.group(2)
                )
            elif line.strip():
                sections.unrecognized.append((number, line))
        elif state == "header":
            if tag == "/SEC-HEADER":
                state = "between"
            elif tag in {"DOCUMENT", "/DOCUMENT", "/SEC-DOCUMENT", "SEC-HEADER"}:
                break
            elif tag is not None:
                party = None
            elif label_match := _LABEL_RE.fullmatch(line):
                indent, label, value = label_match.groups()
                if indent:
                    if party is not None:
                        party.values.setdefault(label, []).append(value)
                elif value.strip():
                    party = None
                    sections.fields.setdefault(label, []).append(value)
                else:
                    party = _Block(number, {})
                    sections.parties.append((_unescape_once(label), party))
        elif tag == "SEC-HEADER" and state == "before header":
            state = "header"
        elif tag == "DOCUMENT" and state == "between":
            sections.documents.append(_Block(number, {}))
            state = "document"
        elif tag == "/DOCUMENT" and state == "between":
            raise _RejectedPage(
                "UNCLOSED_DOCUMENT",
                "a document block is closed but was never opened.",
                f"line:{number}",
            )
        elif line.strip() and tag not in {"SEC-DOCUMENT", "/SEC-DOCUMENT"}:
            sections.unrecognized.append((number, line))
    if state in {"before header", "header"}:
        raise _RejectedPage("UNCLOSED_HEADER", "the page has no complete SEC-HEADER section.")
    if state != "between":
        raise _RejectedPage(
            "UNCLOSED_DOCUMENT",
            "a document block is not closed.",
            f"line:{sections.documents[-1].line_number}",
        )
    # An empty top-level label with nothing below it is a blank field, not a party.
    sections.parties = [item for item in sections.parties if item[1].values]
    return sections


def _single_value(values: dict[str, list[str]], name: str) -> str | None:
    """Return one clean value, or ``None`` if it is absent, repeated, or unsafe."""
    found = {_unescape_once(value) for value in values.get(name, ())}
    if len(found) != 1 or (name in _DOCUMENT_FIELDS and len(values[name]) != 1):
        return None
    value = found.pop()
    return None if _has_control(value, "\t") else value.strip() or None


def _header_copy(page_head: str) -> str | None:
    """Return the first HTML comment that holds a header copy."""
    start = page_head.find("<!--")
    while start != -1:
        end = page_head.find("-->", start)
        if end == -1:
            return None
        if "<SEC-HEADER>" in page_head[start:end]:
            return page_head[start:end]
        start = page_head.find("<!--", end)
    return None


def _check_header_copy(page_head: str, accession: str, form_type: str) -> bool:
    """Compare the header copy in the HTML comment; return whether there is one."""
    comment = _header_copy(page_head)
    if comment is None:
        return False
    first_values: dict[str, str] = {}
    for name, value in _COPY_FIELD_RE.findall(comment):
        first_values.setdefault(name, _unescape_once(value).strip())
    if first_values != {"ACCESSION-NUMBER": accession, "TYPE": form_type}:
        raise _RejectedPage(
            "HEADER_COPY_MISMATCH",
            "the header copy in the HTML comment has a different accession or form type.",
        )
    return True


def parse_filing_header_page(
    text: object,
    *,
    source_id: str,
    accession_number: str | None = None,
    source_path: str | None = None,
) -> HeaderPageParseResult:
    """Read stated parties and documents from a page's HTML-escaped tags.

    A page with an unclosed block or a doubtful identity is rejected whole. A
    document with a bad field stays in the result and is reported as an error.
    """
    errors: list[ParseIssue] = []
    warnings: list[ParseIssue] = []
    try:
        header = _parse_page(
            text, source_id, accession_number, source_path, errors, warnings
        )
    except _RejectedPage as rejection:
        issue = _issue(
            rejection.code, rejection.message, source_id, source_path, rejection.location
        )
        return HeaderPageParseResult(None, (issue,), ())
    return HeaderPageParseResult(header, tuple(errors), tuple(warnings))


def _parse_page(
    text: object,
    source_id: str,
    accession_number: str | None,
    source_path: str | None,
    errors: list[ParseIssue],
    warnings: list[ParseIssue],
) -> FilingHeader:
    if not _valid_source_label(source_id):
        raise _RejectedPage(
            "INVALID_SOURCE_ID", "source_id must be trimmed, non-empty text."
        )
    if source_path is not None and not _valid_source_label(source_path):
        raise _RejectedPage(
            "INVALID_SOURCE_PATH", "source_path must be trimmed, non-empty text."
        )
    expected_accession = _parse_accession_number(accession_number)
    if accession_number is not None and expected_accession is None:
        raise _RejectedPage(
            "INVALID_ACCESSION_NUMBER",
            "accession_number must be 18 digits or canonical 10-2-6 form.",
        )
    if not isinstance(text, str):
        raise _RejectedPage("INVALID_INPUT_TYPE", "header-page input must be text.")
    try:
        artifact_sha256 = _source_artifact_sha256(text)
    except UnicodeEncodeError:
        raise _RejectedPage(
            "INVALID_INPUT_ENCODING", "header-page text must be representable as UTF-8."
        ) from None
    if _has_control(text, "\t\r\n"):
        raise _RejectedPage(
            "INVALID_INPUT_CONTROL_CHARACTER",
            "header-page text contains an unsupported control character.",
        )

    pre_tags = list(_PRE_TAG_RE.finditer(text))
    if [tag.group().upper() for tag in pre_tags] != ["<PRE>", "</PRE>"]:
        raise _RejectedPage(
            "MISSING_HEADER_SECTION", "the page must contain exactly one PRE section."
        )
    page_head = text[: pre_tags[0].start()]
    page_body = text[pre_tags[0].end() : pre_tags[1].start()]
    first_line = len(_LINE_RE.findall(page_head)) + 1
    sections = _read_sections(
        list(enumerate(_LINE_RE.split(page_body), start=first_line))
    )

    stated_accession = _single_value(sections.fields, "ACCESSION NUMBER")
    accession = _parse_accession_number(stated_accession)
    if accession is None:
        raise _RejectedPage(
            "INVALID_HEADER_ACCESSION", "the header must state one valid accession number."
        )
    if expected_accession is not None and accession != expected_accession:
        raise _RejectedPage(
            "ACCESSION_MISMATCH", "the header accession differs from the supplied one."
        )
    form_type = _single_value(sections.fields, "CONFORMED SUBMISSION TYPE")
    if form_type is None:
        raise _RejectedPage(
            "INVALID_HEADER_FORM", "the header must state one conformed submission type."
        )
    has_copy = _check_header_copy(page_head, accession, form_type)

    def report(
        issues: list[ParseIssue], code: str, message: str, location: str, raw: str | None
    ) -> None:
        issues.append(_issue(code, message, source_id, source_path, location, raw))

    if not has_copy:
        report(
            warnings, "HEADER_COPY_MISSING",
            "the page has no header copy in an HTML comment to compare.", "file", None,
        )
    for number, line in sections.unrecognized:
        report(
            warnings, "UNRECOGNIZED_HEADER_LINE",
            "line is outside the known header structure and was ignored.",
            f"line:{number}", line,
        )

    stated_date = _single_value(sections.fields, "FILED AS OF DATE")
    filing_date = _parse_master_date(stated_date) if stated_date is not None else None
    if filing_date is None:
        report(
            warnings, "INVALID_HEADER_DATE",
            "the header does not state one valid filing date.", "file", stated_date,
        )
    stated_count = _single_value(sections.fields, "PUBLIC DOCUMENT COUNT")
    declared_count = (
        int(stated_count)
        if stated_count is not None and re.fullmatch(r"[0-9]{1,9}", stated_count)
        else None
    )
    if declared_count is None:
        report(
            warnings, "INVALID_DOCUMENT_COUNT",
            "the header does not state one valid document count.", "file", stated_count,
        )
    elif declared_count != len(sections.documents):
        report(
            warnings, "DOCUMENT_COUNT_MISMATCH",
            f"the header declares {declared_count} documents but lists "
            f"{len(sections.documents)}.",
            "file", stated_count,
        )

    parties: list[HeaderParty] = []
    for role, block in sections.parties:
        location = f"line:{block.line_number}"
        cik = _single_value(block.values, "CENTRAL INDEX KEY")
        if cik is None or not _valid_cik(cik):
            report(
                warnings, "INVALID_PARTY_CIK",
                f"the {role} block does not state one valid CIK.", location, cik,
            )
            cik = None
        parties.append(HeaderParty(
            role=role,
            cik=cik,
            company_name=_single_value(block.values, "COMPANY CONFORMED NAME"),
            record_location=location,
        ))

    documents: list[HeaderDocument] = []
    first_use: dict[str, str] = {}
    for order, block in enumerate(sections.documents, start=1):
        location = f"line:{block.line_number}"
        raw = " | ".join(
            f"{name}={value}" for name, values in block.values.items() for value in values
        )
        document_type = _single_value(block.values, "TYPE")
        if document_type is None:
            report(
                errors, "INVALID_DOCUMENT_TYPE",
                "the document must state one type.", location, raw,
            )
        sequence = _single_value(block.values, "SEQUENCE")
        if sequence is None or not re.fullmatch(r"0*[1-9][0-9]*", sequence):
            report(
                errors, "INVALID_SEQUENCE",
                "the document must state one positive sequence number.", location, raw,
            )
            sequence = None
        elif first_use.setdefault(sequence.lstrip("0"), location) != location:
            report(
                errors, "DUPLICATE_SEQUENCE",
                f"sequence was first used at {first_use[sequence.lstrip('0')]}.",
                location, raw,
            )
        filename = _single_value(block.values, "FILENAME")
        _, path_error = _safe_relative_path(filename)
        if path_error is not None or "/" in filename:
            report(
                errors, "INVALID_DOCUMENT_PATH",
                path_error or "a header filename must not contain a folder.", location, raw,
            )
            filename = None
        description = _single_value(block.values, "DESCRIPTION")
        if description is None and any(
            value.strip() for value in block.values.get("DESCRIPTION", ())
        ):
            report(
                errors, "INVALID_DESCRIPTION",
                "the description is repeated or contains a control character.",
                location, raw,
            )
        documents.append(HeaderDocument(
            document_occurrence_id=_stable_id(
                "document-occurrence", source_id, source_path, artifact_sha256,
                accession, location, raw,
            ),
            document_order=order,
            document_type=document_type,
            sequence=sequence,
            filename=filename,
            description=description,
            record_location=location,
        ))

    return FilingHeader(
        accession_number=accession,
        form_type=form_type,
        filing_date=filing_date,
        declared_document_count=declared_count,
        parties=tuple(parties),
        documents=tuple(documents),
        provenance=_provenance(source_id, source_path, "file", artifact_sha256),
    )
