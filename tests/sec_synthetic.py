"""Build synthetic SEC header pages. Nothing here describes a real filing."""

ACCESSION = "0000000001-25-000001"


def header_document(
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


PRIMARY_DOCUMENT = header_document("8-K", "1", "main.htm", "8-K")


def header_party(
    role: str = "FILER",
    cik: str = "0000000001",
    name: str = "Synthetic Issuer",
    *,
    former: str | None = None,
    form: str = "8-K",
) -> str:
    text = (
        f"{role}:\n\n\tCOMPANY DATA:\n"
        f"\t\tCOMPANY CONFORMED NAME:\t\t\t{name}\n"
        f"\t\tCENTRAL INDEX KEY:\t\t\t{cik}\n\n"
        f"\tFILING VALUES:\n\t\tFORM TYPE:\t\t{form}\n"
    )
    if former is not None:
        text += (
            "\n\tFORMER COMPANY:\n"
            f"\t\tFORMER CONFORMED NAME:\t{former}\n"
            "\t\tDATE OF NAME CHANGE:\t20200101\n"
        )
    return text


def header_page(
    *documents: str,
    parties: tuple[str, ...] = (header_party(),),
    accession: str = ACCESSION,
    form: str = "8-K",
    filed: str = "20250103",
    count: str | None = None,
    copy_accession: str | None = None,
    copy_form: str | None = None,
) -> str:
    documents = documents or (PRIMARY_DOCUMENT, header_document())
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
