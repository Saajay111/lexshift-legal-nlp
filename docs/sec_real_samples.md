# Real SEC format samples

`tests/fixtures/sec_real/` holds third-party copies of real SEC files. They are
evidence for file formats and nothing else. `SOURCES.md` in that folder records
the origin, licence, and SHA-256 of each sample, and
`tests/test_sec_real_fixtures.py` checks that their bytes have not changed.
Nothing was requested from SEC, and no sample has been compared with the SEC
original. The two licences may not cover text written by the filers.

The samples come from different filings. They must be tested separately and never
combined as if they described one filing.

## What each sample shows

| Sample | Evidence |
|---|---|
| `master.idx` | Quarterly master index: `Filename`, `YYYY-MM-DD`, one accession listed under two CIKs |
| `master.20181231.idx` | Daily master index: `File Name`, `YYYYMMDD` |
| `0001213900-24-004875-index.json` | Folder listing: full-path directory name, blank sizes, icon names in `type` |
| `0001193125-24-152391-index-headers.html` | Header page with HTML-escaped tags; sequence gaps; 14 documents declared, 13 listed |
| `header_excerpts/` | Derived excerpts, described below |

## Derived header excerpts

The files in `header_excerpts/` are derived. They are full submissions with the
contents of every `<TEXT>` block removed, and they use plain tags. They are not
`-index-headers.html` pages, and the header-page parser must not be loosened to
read them. They show:

- `EX-10` exhibits, `GRAPHIC` and `COVER` documents, and documents with no
  `DESCRIPTION` line;
- the stated roles `FILER`, `SUBJECT COMPANY`, and `FILED BY`;
- the same CIK in two `FILER` blocks (`0001193125-24-100942`) and in two
  `SUBJECT COMPANY` blocks (`0001104659-25-002604`);
- a `FORM TYPE` inside one party block (`SC 13D/A`) that differs from the filing's
  `CONFORMED SUBMISSION TYPE` (`SC TO-T/A`), so a party's form type is not the
  filing's form type;
- `FORMER CONFORMED NAME` lines, which are past names and not further parties.

The user-supplied `SOURCES.md` first described `0001193125-24-100942` as having two
filers. That line was corrected here: both blocks give the same CIK.

In the header page and all three excerpts, the document with sequence 1 has the
filing's submission type.

## What the samples do not show

- A real `-index-headers.html` page with an `EX-10` exhibit, a `GRAPHIC`
  document, or more than one party. The excerpts show these in plain tags only.
- Two different companies that share the `FILER` role in one header.
- An `index.json`, a header page, and a master row for the same filing.
- A description containing `&`, so how SEC escapes it in a header page is assumed.
- Any non-ASCII text.

`tests/fixtures/sec_synthetic_filing/` fills these gaps, except non-ASCII text, with
an invented matching set. It tests the code's rules and is not evidence of SEC's
format.
