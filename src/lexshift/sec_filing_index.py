"""Deterministic parsers for synthetic SEC filing-index inputs."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote

from lexshift.sec_schema import (
    MAX_JSON_NESTING,
    Filing,
    FilingRegistrant,
    RetrievalState,
    is_valid_http_url,
    json_nesting_exceeds_limit,
)

PARSER_NAME = "lexshift-sec-filing-index"
PARSER_VERSION = "0.4.0"

_MASTER_HEADER_PREFIX = ("cik", "company name", "form type", "date filed")
# Quarterly indexes use "Filename"; daily indexes use "File Name".
_MASTER_HEADERS = frozenset(
    (*_MASTER_HEADER_PREFIX, path_column) for path_column in ("filename", "file name")
)
_MASTER_PREAMBLE_LABELS = (
    "description:",
    "last data received:",
    "comments:",
    "anonymous ftp:",
    "cloud http:",
)
_DEFAULT_KNOWN_FORMS = frozenset(
    {
        "1-a",
        "1-a/a",
        "3",
        "4",
        "5",
        "6-k",
        "6-k/a",
        "8-k",
        "8-k/a",
        "10-k",
        "10-k/a",
        "10-q",
        "10-q/a",
        "13f-hr",
        "13f-hr/a",
        "20-f",
        "20-f/a",
        "424b2",
        "424b3",
        "424b4",
        "424b5",
        "d",
        "d/a",
        "def 14a",
        "f-1",
        "f-1/a",
        "f-3",
        "f-3/a",
        "f-4",
        "f-4/a",
        "s-1",
        "s-1/a",
        "s-3",
        "s-3/a",
        "s-4",
        "s-4/a",
        "s-8",
        "s-8/a",
        "sc 13d",
        "sc 13d/a",
        "sc 13g",
        "sc 13g/a",
    }
)
_KNOWN_DOCUMENT_TYPES = frozenset(
    {
        "10-k",
        "10-q",
        "20-f",
        "6-k",
        "8-k",
        "complete submission text file",
        "ex-10.1",
        "ex-10.2",
        "ex-99.1",
        "ex-101.def",
        "ex-101.ins",
        "ex-101.lab",
        "ex-101.pre",
        "ex-101.sch",
        "graphic",
        "xml",
        "zip",
    }
)
_CIK_RE = re.compile(r"^[0-9]{1,10}$")
_ACCESSION_DIRECTORY_RE = re.compile(r"^[0-9]{18}$")
_ACCESSION_NUMBER_RE = re.compile(r"^([0-9]{10})-([0-9]{2})-([0-9]{6})$")
_ARCHIVE_PATH_RE = re.compile(
    r"edgar/data/([0-9]{1,10})/([0-9]{10}-[0-9]{2}-[0-9]{6})\.txt"
)
_DATE_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_COMPACT_DATE_RE = re.compile(r"([0-9]{4})([0-9]{2})([0-9]{2})")
_SIZE_RE = re.compile(r"^(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)$")
_SEQUENCE_RE = re.compile(r"^[0-9]+$")
_JSON_INTEGER_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)$")
_INVALID_PERCENT_ESCAPE_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")


@dataclass(frozen=True)
class SourceProvenance:
    source_id: str
    source_path: str | None
    record_location: str
    parser_name: str
    parser_version: str
    source_artifact_sha256: str | None = None


@dataclass(frozen=True)
class ParseIssue:
    code: str
    message: str
    provenance: SourceProvenance
    raw_record: str | None = None


@dataclass(frozen=True)
class ParsedFilingCandidate:
    candidate_id: str
    filing: Filing
    registrant: FilingRegistrant
    filing_path: str
    path_cik: str
    raw_fields: tuple[str, ...]
    raw_row: str
    provenance: SourceProvenance


@dataclass(frozen=True)
class MasterIndexParseResult:
    records: tuple[ParsedFilingCandidate, ...]
    errors: tuple[ParseIssue, ...]
    warnings: tuple[ParseIssue, ...]


@dataclass(frozen=True)
class AccessionDirectoryMetadata:
    name: str | None
    parent: str | None
    last_modified: str | None
    raw_metadata_json: str


@dataclass(frozen=True)
class ParsedDocumentOccurrence:
    """An index-listed document; it is not an exhibit or retrieved-content record."""

    document_occurrence_id: str
    accession_number: str | None
    document_order: int
    index_row_sequence: str | None
    filename: str
    relative_path: str
    document_type: str | None
    description: str | None
    size_bytes: int | None
    source_index_url: str | None
    retrieval_state: RetrievalState
    provenance: SourceProvenance
    raw_metadata_json: str = "{}"


@dataclass(frozen=True)
class AccessionIndexParseResult:
    records: tuple[ParsedDocumentOccurrence, ...]
    directory: AccessionDirectoryMetadata | None
    errors: tuple[ParseIssue, ...]
    warnings: tuple[ParseIssue, ...]


@dataclass(frozen=True)
class _ArchivePath:
    accession_number: str
    path_cik: str


class _DuplicateJsonKey(ValueError):
    pass


@dataclass(frozen=True)
class _JsonNumber:
    token: str


def _provenance(
    source_id: object,
    source_path: object,
    record_location: str,
    source_artifact_sha256: str | None = None,
) -> SourceProvenance:
    return SourceProvenance(
        source_id=source_id if isinstance(source_id, str) else "",
        source_path=source_path if isinstance(source_path, str) else None,
        record_location=record_location,
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        source_artifact_sha256=source_artifact_sha256,
    )


def _issue(
    code: str,
    message: str,
    source_id: object,
    source_path: object,
    record_location: str,
    raw_record: str | None = None,
) -> ParseIssue:
    return ParseIssue(
        code=code,
        message=message,
        provenance=_provenance(source_id, source_path, record_location),
        raw_record=raw_record,
    )


def _stable_id(prefix: str, *parts: object) -> str:
    payload = json.dumps(parts, ensure_ascii=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"{prefix}-{digest[:24]}"


def _source_artifact_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalized_digits(value: str) -> str:
    return value.lstrip("0") or "0"


def _valid_cik(value: str) -> bool:
    return bool(_CIK_RE.fullmatch(value)) and _normalized_digits(value) != "0"


def _canonical_cik(value: str) -> str:
    return _normalized_digits(value).zfill(10)


def _valid_source_label(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and value == value.strip()
        and not any(unicodedata.category(character) == "Cc" for character in value)
    )


def _format_accession(digits: str) -> str:
    return f"{digits[:10]}-{digits[10:12]}-{digits[12:]}"


def _parse_accession_number(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    if _ACCESSION_DIRECTORY_RE.fullmatch(value):
        if not _valid_cik(value[:10]):
            return None
        return _format_accession(value)
    if _ACCESSION_NUMBER_RE.fullmatch(value):
        if not _valid_cik(value[:10]):
            return None
        return value
    return None


def _decode_and_validate_path(value: str) -> tuple[str | None, str | None]:
    decoded = value
    for depth in range(9):
        if _INVALID_PERCENT_ESCAPE_RE.search(decoded):
            return None, "path contains a malformed percent escape."
        try:
            next_value = unquote(decoded, errors="strict")
        except UnicodeDecodeError:
            return None, "path contains percent-encoded bytes that are not valid UTF-8."
        if next_value == decoded:
            break
        if depth == 8:
            return None, "path is excessively percent-encoded."
        decoded = next_value

    if "\\" in decoded or any(
        unicodedata.category(character) == "Cc" for character in decoded
    ):
        return None, "path contains an unsafe separator or control character."
    if "?" in decoded or "#" in decoded:
        return None, "path must not contain URL query or fragment markers."
    if decoded.count("/") != value.count("/"):
        return None, "encoded path separators are not allowed."
    components = decoded[1:] if decoded.startswith("/") else decoded
    path_components = components.split("/")
    if any(part in {"", ".", ".."} for part in path_components):
        return None, "path contains an empty or unsafe path component."
    if any(":" in part for part in path_components):
        return None, "path components must not contain colons or drive syntax."
    return decoded, None


def _parse_archive_path(value: str) -> tuple[_ArchivePath | None, str | None]:
    if not value:
        return None, "path must be a non-empty SEC-style POSIX archive path."
    if value.startswith("//"):
        return None, "network-relative archive paths are not supported."

    _, path_error = _decode_and_validate_path(value)
    if path_error is not None:
        return None, path_error
    match = _ARCHIVE_PATH_RE.fullmatch(value)
    if match is None:
        return None, "expected exactly edgar/data/<CIK>/<accession>.txt."
    path_cik, accession_number = match.groups()
    if not _valid_cik(path_cik):
        return None, "archive path CIK must be non-zero."
    if _parse_accession_number(accession_number) is None:
        return None, "archive path accession must begin with a non-zero CIK."
    return _ArchivePath(accession_number=accession_number, path_cik=path_cik), None


def _parse_master_date(value: str) -> str | None:
    """Return an ISO date from YYYY-MM-DD (quarterly) or YYYYMMDD (daily) text."""
    match = _DATE_RE.fullmatch(value) or _COMPACT_DATE_RE.fullmatch(value)
    if match is None:
        return None
    iso_date = "-".join(match.groups())
    try:
        date.fromisoformat(iso_date)
    except ValueError:
        return None
    return iso_date


def parse_global_master_index(
    text: object,
    *,
    source_id: str,
    source_path: str | None = None,
) -> MasterIndexParseResult:
    """Parse pipe-delimited SEC master-index text without dropping bad rows."""
    errors: list[ParseIssue] = []
    warnings: list[ParseIssue] = []
    records: list[ParsedFilingCandidate] = []

    if not _valid_source_label(source_id):
        errors.append(
            _issue(
                "INVALID_SOURCE_ID",
                "source_id must be a trimmed, non-empty identifier without control characters.",
                source_id,
                source_path,
                "file",
            )
        )
    if source_path is not None and not _valid_source_label(source_path):
        errors.append(
            _issue(
                "INVALID_SOURCE_PATH",
                "source_path must be a trimmed, non-empty string without control characters.",
                source_id,
                None,
                "file",
            )
        )
        source_path = None
    if not isinstance(text, str):
        errors.append(
            _issue(
                "INVALID_INPUT_TYPE",
                "master-index input must be text.",
                source_id,
                source_path,
                "file",
            )
        )
        return MasterIndexParseResult((), tuple(errors), tuple(warnings))
    if not _valid_source_label(source_id):
        return MasterIndexParseResult((), tuple(errors), tuple(warnings))
    if any(issue.code == "INVALID_SOURCE_PATH" for issue in errors):
        return MasterIndexParseResult((), tuple(errors), tuple(warnings))
    try:
        artifact_sha256 = _source_artifact_sha256(text)
    except UnicodeEncodeError:
        errors.append(
            _issue(
                "INVALID_INPUT_ENCODING",
                "master-index text must be representable as UTF-8.",
                source_id,
                source_path,
                "file",
            )
        )
        return MasterIndexParseResult((), tuple(errors), tuple(warnings))
    if any(
        unicodedata.category(character) == "Cc" and character not in "\r\n"
        for character in text
    ):
        errors.append(
            _issue(
                "INVALID_INPUT_CONTROL_CHARACTER",
                "master-index text contains a control character other than a line ending.",
                source_id,
                source_path,
                "file",
            )
        )
        return MasterIndexParseResult((), tuple(errors), tuple(warnings))

    seen_rows: dict[tuple[str, ...], int] = {}
    seen_accessions: dict[tuple[str, str], tuple[int, tuple[str, ...], str]] = {}
    header_seen = False

    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        if re.fullmatch(r"-{3,}", line):
            continue
        fields = tuple(part.strip() for part in raw_line.split("|"))
        if tuple(part.casefold() for part in fields) in _MASTER_HEADERS:
            header_seen = True
            continue

        if not header_seen:
            if line.casefold().startswith(_MASTER_PREAMBLE_LABELS):
                continue
            errors.append(
                _issue(
                    "DATA_BEFORE_HEADER",
                    "record encountered before the standard five-field master-index header.",
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    raw_line,
                )
            )
            continue

        if len(fields) != 5:
            errors.append(
                _issue(
                    "UNEXPECTED_FIELD_COUNT",
                    f"expected 5 pipe-delimited fields; found {len(fields)}.",
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    raw_line,
                )
            )
            continue

        if fields in seen_rows:
            errors.append(
                _issue(
                    "DUPLICATE_ROW",
                    (
                        f"identical row also appears on line {seen_rows[fields]}; "
                        "both rows are retained."
                    ),
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    raw_line,
                )
            )
        else:
            seen_rows[fields] = line_number

        cik, company_name, form_type, raw_filing_date, filing_path = fields
        row_errors: list[ParseIssue] = []
        if not _valid_cik(cik):
            row_errors.append(
                _issue(
                    "INVALID_CIK",
                    (
                        "CIK must contain 1 through 10 digits and be non-zero; "
                        "leading zeros are preserved."
                    ),
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    raw_line,
                )
            )
        if not company_name:
            row_errors.append(
                _issue(
                    "MISSING_COMPANY_NAME",
                    "company name is required.",
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    raw_line,
                )
            )
        if not form_type:
            row_errors.append(
                _issue(
                    "MISSING_FORM_TYPE",
                    "form type is required.",
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    raw_line,
                )
            )
        filing_date = _parse_master_date(raw_filing_date)
        if filing_date is None:
            row_errors.append(
                _issue(
                    "INVALID_FILING_DATE",
                    "filing date must be a valid YYYY-MM-DD or YYYYMMDD calendar date.",
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    raw_line,
                )
            )

        archive_path, path_error = _parse_archive_path(filing_path)
        if path_error is not None:
            row_errors.append(
                _issue(
                    "INVALID_ARCHIVE_PATH",
                    path_error,
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    raw_line,
                )
            )

        if row_errors:
            errors.extend(row_errors)
            continue
        assert archive_path is not None and filing_date is not None

        if _normalized_digits(cik) != _normalized_digits(archive_path.path_cik):
            warnings.append(
                _issue(
                    "REGISTRANT_PATH_CIK_MISMATCH",
                    (
                        "master-index row CIK differs from the archive path CIK; "
                        "both values are preserved."
                    ),
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    raw_line,
                )
            )
        if form_type.casefold() not in _DEFAULT_KNOWN_FORMS:
            warnings.append(
                _issue(
                    "UNEXPECTED_FORM_TYPE",
                    (
                        f"form type {form_type!r} is retained but is outside "
                        "the parser's common-form set."
                    ),
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    raw_line,
                )
            )
        # One filing is listed once under each of its CIKs, so only a repeat under
        # the same CIK is a duplicate.
        accession_key = (archive_path.accession_number, _canonical_cik(cik))
        row_without_name = (form_type, filing_date, filing_path)
        if accession_key in seen_accessions:
            first_line, first_row, first_name = seen_accessions[accession_key]
            # A company can be listed twice under different names; that is not an error.
            only_name_differs = first_row == row_without_name and first_name != company_name
            (warnings if only_name_differs else errors).append(
                _issue(
                    "DUPLICATE_ACCESSION",
                    (
                        "accession also appears for this CIK on line "
                        f"{first_line}; "
                        "both filing rows are retained."
                    ),
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    raw_line,
                )
            )
        else:
            seen_accessions[accession_key] = (line_number, row_without_name, company_name)

        registrant = FilingRegistrant(
            registrant_id=_stable_id("registrant-cik", _canonical_cik(cik)),
            cik=cik,
            name=company_name,
        )
        filing = Filing(
            accession_number=archive_path.accession_number,
            filing_date=filing_date,
            form_type=form_type,
            registrant_ids=(registrant.registrant_id,),
            accession_prefix_cik=archive_path.accession_number[:10],
        )
        records.append(
            ParsedFilingCandidate(
                candidate_id=_stable_id(
                    "filing-candidate",
                    source_id,
                    source_path,
                    artifact_sha256,
                    line_number,
                    fields,
                ),
                filing=filing,
                registrant=registrant,
                filing_path=filing_path,
                path_cik=archive_path.path_cik,
                raw_fields=fields,
                raw_row=raw_line,
                provenance=_provenance(
                    source_id,
                    source_path,
                    f"line:{line_number}",
                    artifact_sha256,
                ),
            )
        )

    if not header_seen and text.strip():
        errors.append(
            _issue(
                "MISSING_HEADER",
                "non-empty master-index input did not contain the standard header.",
                source_id,
                source_path,
                "file",
            )
        )
    return MasterIndexParseResult(
        records=tuple(records),
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJsonKey(f"duplicate JSON object key {key!r}.")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant {value!r} is not supported.")


def _parse_json_number(value: str) -> _JsonNumber:
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise ValueError(f"JSON number {value!r} is unsupported.") from error
    if not parsed.is_finite():
        raise ValueError(f"JSON number {value!r} is not finite.")
    return _JsonNumber(value)


def _canonical_json(value: object) -> str:
    if isinstance(value, _JsonNumber):
        return value.token
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=True, separators=(",", ":"))
    if type(value) is int:
        return str(value)
    if isinstance(value, list):
        return "[" + ",".join(_canonical_json(item) for item in value) + "]"
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return (
            "{"
            + ",".join(
                _canonical_json(key) + ":" + _canonical_json(value[key])
                for key in sorted(value)
            )
            + "}"
        )
    raise TypeError(f"unsupported JSON value type {type(value).__name__}.")


def _safe_relative_path(value: object) -> tuple[str | None, str | None]:
    if not isinstance(value, str) or not value:
        return None, "document name must be a non-empty relative path string."
    if value.startswith("/"):
        return None, "document path must be relative and use POSIX separators."
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", value):
        return None, "URI- and drive-qualified document paths are not allowed."

    decoded, path_error = _decode_and_validate_path(value)
    if path_error is not None:
        return None, path_error
    assert decoded is not None
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", decoded):
        return None, "URI- and drive-qualified document paths are not allowed."
    if PurePosixPath(value).is_absolute():
        return None, "document path must not be absolute."
    return value, None


def _parse_size(value: object) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, _JsonNumber) and _JSON_INTEGER_RE.fullmatch(value.token):
        try:
            parsed = int(value.token)
        except ValueError:
            return None
        return parsed if parsed >= 0 else None
    if isinstance(value, str) and _SIZE_RE.fullmatch(value):
        try:
            return int(value.replace(",", ""))
        except ValueError:
            return None
    return None


def _directory_field(
    directory: dict[str, Any],
    key: str,
    *,
    source_id: str,
    source_path: str | None,
    parser_location: str,
    errors: list[ParseIssue],
) -> str | None:
    value = directory.get(key)
    if value is None:
        return None
    if isinstance(value, str):
        return value
    errors.append(
        _issue(
            "INVALID_DIRECTORY_METADATA",
            f"directory.{key} must be a string when supplied.",
            source_id,
            source_path,
            parser_location,
            f"<{type(value).__name__}>",
        )
    )
    return None


def parse_accession_index_json(
    text: object,
    *,
    source_id: str,
    accession_number: str | None = None,
    source_path: str | None = None,
    source_index_url: str | None = None,
) -> AccessionIndexParseResult:
    """Parse a SEC-style accession-level ``index.json`` fixture."""
    errors: list[ParseIssue] = []
    warnings: list[ParseIssue] = []
    records: list[ParsedDocumentOccurrence] = []

    if not _valid_source_label(source_id):
        errors.append(
            _issue(
                "INVALID_SOURCE_ID",
                "source_id must be a trimmed, non-empty identifier without control characters.",
                source_id,
                source_path,
                "$",
            )
        )
    if source_path is not None and not _valid_source_label(source_path):
        errors.append(
            _issue(
                "INVALID_SOURCE_PATH",
                "source_path must be a trimmed, non-empty string without control characters.",
                source_id,
                None,
                "$",
            )
        )
        source_path = None
    if source_index_url is not None and not is_valid_http_url(source_index_url):
        errors.append(
            _issue(
                "INVALID_SOURCE_INDEX_URL",
                "source_index_url must be an absolute HTTP(S) URL when supplied.",
                source_id,
                source_path,
                "$",
            )
        )
        source_index_url = None
    if not isinstance(text, str):
        errors.append(
            _issue(
                "INVALID_INPUT_TYPE",
                "accession index input must be JSON text.",
                source_id,
                source_path,
                "$",
            )
        )
        return AccessionIndexParseResult((), None, tuple(errors), tuple(warnings))
    if not _valid_source_label(source_id):
        return AccessionIndexParseResult((), None, tuple(errors), tuple(warnings))
    if any(issue.code == "INVALID_SOURCE_PATH" for issue in errors):
        return AccessionIndexParseResult((), None, tuple(errors), tuple(warnings))
    try:
        artifact_sha256 = _source_artifact_sha256(text)
    except UnicodeEncodeError:
        errors.append(
            _issue(
                "INVALID_INPUT_ENCODING",
                "accession index text must be representable as UTF-8.",
                source_id,
                source_path,
                "$",
            )
        )
        return AccessionIndexParseResult((), None, tuple(errors), tuple(warnings))

    if json_nesting_exceeds_limit(text):
        errors.append(
            _issue(
                "MALFORMED_JSON",
                f"JSON nesting exceeds {MAX_JSON_NESTING} levels.",
                source_id,
                source_path,
                "$",
            )
        )
        return AccessionIndexParseResult((), None, tuple(errors), tuple(warnings))

    try:
        payload = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_json_constant,
            parse_int=_parse_json_number,
            parse_float=_parse_json_number,
        )
    except json.JSONDecodeError as error:
        errors.append(
            _issue(
                "MALFORMED_JSON",
                f"invalid JSON at line {error.lineno}, column {error.colno}: {error.msg}.",
                source_id,
                source_path,
                f"line:{error.lineno}:column:{error.colno}",
            )
        )
        return AccessionIndexParseResult((), None, tuple(errors), tuple(warnings))
    except (_DuplicateJsonKey, ValueError) as error:
        errors.append(
            _issue(
                "MALFORMED_JSON",
                str(error),
                source_id,
                source_path,
                "$",
            )
        )
        return AccessionIndexParseResult((), None, tuple(errors), tuple(warnings))
    except RecursionError:
        errors.append(
            _issue(
                "MALFORMED_JSON",
                "JSON nesting exceeds the parser's supported recursion depth.",
                source_id,
                source_path,
                "$",
            )
        )
        return AccessionIndexParseResult((), None, tuple(errors), tuple(warnings))

    if not isinstance(payload, dict):
        errors.append(
            _issue(
                "INVALID_JSON_ROOT",
                "index.json root must be an object.",
                source_id,
                source_path,
                "$",
            )
        )
        return AccessionIndexParseResult((), None, tuple(errors), tuple(warnings))

    raw_directory = payload.get("directory")
    if not isinstance(raw_directory, dict):
        errors.append(
            _issue(
                "MISSING_DIRECTORY",
                "index.json must contain a directory object.",
                source_id,
                source_path,
                "$/directory",
            )
        )
        return AccessionIndexParseResult((), None, tuple(errors), tuple(warnings))

    directory_name = _directory_field(
        raw_directory,
        "name",
        source_id=source_id,
        source_path=source_path,
        parser_location="$/directory/name",
        errors=errors,
    )
    directory_parent = _directory_field(
        raw_directory,
        "parent",
        source_id=source_id,
        source_path=source_path,
        parser_location="$/directory/parent",
        errors=errors,
    )
    directory_last_modified = _directory_field(
        raw_directory,
        "last-modified",
        source_id=source_id,
        source_path=source_path,
        parser_location="$/directory/last-modified",
        errors=errors,
    )
    try:
        directory_metadata_json = _canonical_json(
            {
                key: value
                for key, value in raw_directory.items()
                if key != "item"
            }
        )
    except (RecursionError, TypeError, ValueError) as error:
        errors.append(
            _issue(
                "INVALID_DIRECTORY_METADATA",
                f"directory metadata cannot be represented as canonical JSON: {error}",
                source_id,
                source_path,
                "$/directory",
            )
        )
        return AccessionIndexParseResult((), None, tuple(errors), tuple(warnings))
    directory = AccessionDirectoryMetadata(
        name=directory_name,
        parent=directory_parent,
        last_modified=directory_last_modified,
        raw_metadata_json=directory_metadata_json,
    )

    provided_accession = (
        _parse_accession_number(accession_number)
        if accession_number is not None
        else None
    )
    if accession_number is not None and provided_accession is None:
        errors.append(
            _issue(
                "INVALID_ACCESSION_NUMBER",
                "accession_number must be 18 digits or canonical 10-2-6 form.",
                source_id,
                source_path,
                "$",
                accession_number
                if isinstance(accession_number, str)
                else repr(accession_number),
            )
        )
    directory_accession = _parse_accession_number(directory_name)
    raw_directory_name = raw_directory.get("name")
    directory_identity_valid = (
        "name" not in raw_directory or isinstance(raw_directory_name, str)
    )
    if "name" in raw_directory and raw_directory_name is None:
        errors.append(
            _issue(
                "INVALID_DIRECTORY_ACCESSION",
                "directory.name must be an accession string when supplied.",
                source_id,
                source_path,
                "$/directory/name",
                "null",
            )
        )
    if directory_name is not None and directory_accession is None:
        errors.append(
            _issue(
                "INVALID_DIRECTORY_ACCESSION",
                "directory.name must be an 18-digit accession or canonical 10-2-6 value.",
                source_id,
                source_path,
                "$/directory/name",
                directory_name,
            )
        )
        directory_identity_valid = False
    resolved_accession = provided_accession or directory_accession
    if (
        provided_accession is not None
        and directory_accession is not None
        and provided_accession != directory_accession
    ):
        errors.append(
            _issue(
                "ACCESSION_MISMATCH",
                (
                    "supplied accession_number differs from directory.name; "
                    "document records are not emitted."
                ),
                source_id,
                source_path,
                "$/directory/name",
                directory_name,
            )
        )
        directory_identity_valid = False
    if accession_number is not None and provided_accession is None:
        directory_identity_valid = False
    if resolved_accession is None:
        errors.append(
            _issue(
                "MISSING_ACCESSION_NUMBER",
                "provide accession_number or a directory.name containing an accession.",
                source_id,
                source_path,
                "$/directory/name",
                directory_name,
            )
        )
    if not directory_identity_valid or resolved_accession is None:
        return AccessionIndexParseResult((), directory, tuple(errors), tuple(warnings))

    items = raw_directory.get("item")
    if not isinstance(items, list):
        errors.append(
            _issue(
                "INVALID_DOCUMENT_INVENTORY",
                "directory.item must be an array; use an empty array for an empty inventory.",
                source_id,
                source_path,
                "$/directory/item",
            )
        )
        return AccessionIndexParseResult((), directory, tuple(errors), tuple(warnings))

    seen_sequences: dict[str, int] = {}
    for item_index, raw_item in enumerate(items):
        location = f"$/directory/item/{item_index}"
        if not isinstance(raw_item, dict):
            errors.append(
                _issue(
                    "INVALID_DOCUMENT_ENTRY",
                    "each directory.item entry must be an object.",
                    source_id,
                    source_path,
                    location,
                    f"<{type(raw_item).__name__}>",
                )
            )
            continue

        raw_name = raw_item.get("name")
        relative_path, path_error = _safe_relative_path(raw_name)
        if path_error is not None:
            errors.append(
                _issue(
                    "INVALID_DOCUMENT_PATH",
                    path_error,
                    source_id,
                    source_path,
                    f"{location}/name",
                    raw_name if isinstance(raw_name, str) else repr(raw_name),
                )
            )
            continue
        assert relative_path is not None

        sequence_value = raw_item.get("sequence")
        sequence: str | None = None
        sequence_key: str | None = None
        if sequence_value is not None:
            if (
                isinstance(sequence_value, str)
                and _SEQUENCE_RE.fullmatch(sequence_value)
                and sequence_value.lstrip("0")
            ):
                sequence = sequence_value
                sequence_key = sequence_value.lstrip("0")
            elif (
                isinstance(sequence_value, _JsonNumber)
                and _JSON_INTEGER_RE.fullmatch(sequence_value.token)
                and sequence_value.token.isdigit()
                and sequence_value.token.lstrip("0")
            ):
                sequence = sequence_value.token
                sequence_key = sequence_value.token.lstrip("0")
            else:
                errors.append(
                    _issue(
                        "INVALID_SEQUENCE",
                        (
                            "sequence must be a positive integer or a digit string "
                            "representing a positive integer."
                        ),
                        source_id,
                        source_path,
                        f"{location}/sequence",
                        repr(sequence_value),
                    )
                )
        if sequence_key is not None:
            if sequence_key in seen_sequences:
                errors.append(
                    _issue(
                        "DUPLICATE_SEQUENCE",
                        (
                            f"sequence duplicates the value first used by item "
                            f"{seen_sequences[sequence_key]}."
                        ),
                        source_id,
                        source_path,
                        f"{location}/sequence",
                        repr(sequence_value),
                    )
                )
            else:
                seen_sequences[sequence_key] = item_index

        raw_type = raw_item.get("type")
        document_type: str | None = None
        if raw_type is not None:
            if isinstance(raw_type, str) and raw_type.strip():
                document_type = raw_type
                if raw_type.casefold() not in _KNOWN_DOCUMENT_TYPES:
                    warnings.append(
                        _issue(
                            "UNEXPECTED_DOCUMENT_TYPE",
                            f"document type {raw_type!r} is retained without classification.",
                            source_id,
                            source_path,
                            f"{location}/type",
                            json.dumps(raw_type, ensure_ascii=True),
                        )
                    )
            else:
                errors.append(
                    _issue(
                        "INVALID_DOCUMENT_TYPE",
                        "type must be a non-empty string when supplied.",
                        source_id,
                        source_path,
                        f"{location}/type",
                        repr(raw_type),
                    )
                )

        raw_description = raw_item.get("description")
        description: str | None = None
        if raw_description is not None:
            if isinstance(raw_description, str):
                description = raw_description or None
            else:
                errors.append(
                    _issue(
                        "INVALID_DESCRIPTION",
                        "description must be a string when supplied.",
                        source_id,
                        source_path,
                        f"{location}/description",
                        repr(raw_description),
                    )
                )

        raw_size = raw_item.get("size")
        size_bytes = None
        if raw_size is not None:
            size_bytes = _parse_size(raw_size)
            if size_bytes is None:
                errors.append(
                    _issue(
                        "INVALID_DOCUMENT_SIZE",
                        "size must be a non-negative integer or comma-grouped digit string.",
                        source_id,
                        source_path,
                        f"{location}/size",
                        repr(raw_size),
                    )
                )

        try:
            raw_metadata_json = _canonical_json(raw_item)
        except (RecursionError, TypeError, ValueError) as error:
            errors.append(
                _issue(
                    "INVALID_DOCUMENT_METADATA",
                    f"document metadata cannot be represented as canonical JSON: {error}",
                    source_id,
                    source_path,
                    location,
                )
            )
            continue
        records.append(
            ParsedDocumentOccurrence(
                document_occurrence_id=_stable_id(
                    "document-occurrence",
                    source_id,
                    source_path,
                    artifact_sha256,
                    resolved_accession,
                    location,
                    raw_metadata_json,
                ),
                accession_number=resolved_accession,
                document_order=item_index + 1,
                index_row_sequence=sequence,
                filename=PurePosixPath(relative_path).name,
                relative_path=relative_path,
                document_type=document_type,
                description=description,
                size_bytes=size_bytes,
                source_index_url=source_index_url,
                retrieval_state=RetrievalState.NOT_REQUESTED,
                raw_metadata_json=raw_metadata_json,
                provenance=_provenance(
                    source_id,
                    source_path,
                    location,
                    artifact_sha256,
                ),
            )
        )
    return AccessionIndexParseResult(
        records=tuple(records),
        directory=directory,
        errors=tuple(errors),
        warnings=tuple(warnings),
    )
