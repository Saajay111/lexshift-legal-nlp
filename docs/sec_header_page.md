# SEC Header Page Parser

`parse_filing_header_page` reads the text of one filing's
`<accession>-index-headers.html` page. This page states what each document is, so
discovery uses it as the source for document type, sequence, and description. The parser makes no
network requests and classifies nothing.

## What is read

Only the page's single `<PRE>` section is parsed. Its tags are HTML-escaped, for
example `&lt;TYPE&gt;EX-10.1`. A tag counts only at the start of a line and is
matched before any unescaping. Each value is then unescaped once, so text inside a
description cannot act as a tag. Link targets are ignored.

| Result field | Source |
|---|---|
| `accession_number`, `form_type`, `filing_date` | `ACCESSION NUMBER`, `CONFORMED SUBMISSION TYPE`, `FILED AS OF DATE` |
| `declared_document_count` | `PUBLIC DOCUMENT COUNT` |
| `parties` | Every party block, in order, including repeats |
| `documents` | `TYPE`, `SEQUENCE`, `FILENAME`, and `DESCRIPTION` of each document block |

A party's role is the block's label, word for word, such as `FILER`,
`SUBJECT COMPANY`, or `FILED BY`. No other role is inferred. The same CIK can appear
in several blocks; `roles_by_cik` lists it once. `FORMER CONFORMED NAME` is never a
party or a company name. A party's own `FORM TYPE` is not the filing's form type.

## When a page is rejected

The whole page is rejected, with one error and no header, when:

- there is not exactly one `<PRE>` section, or the input is not clean text;
- the header section or a document block is not closed;
- the accession or submission type is missing, repeated with different values, or
  differs from the supplied accession;
- the header copy in the page's HTML comment has a different accession or type.

A document with a missing or invalid type, sequence, filename, or description stays
in the result with that field set to `None` and an error. Repeated sequence numbers
are also errors.

These are warnings: a document count that differs from the blocks listed, a missing
header copy, an invalid date or party CIK, and unrecognized lines. Gaps in sequence
numbers are normal and are not reported.

## Evidence and limits

One real header page supports the format; see `sec_real_samples.md`. The derived
excerpts use plain tags and are rejected as pages. A test escapes their text and
wraps it in a synthetic page, to check roles, `EX-10`, and `GRAPHIC` entries. No real
page with those features has been tested. How SEC escapes `&` is also assumed, so
only complete entities such as `&amp;` are unescaped.
