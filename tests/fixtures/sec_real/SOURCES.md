# Sources

Copied byte for byte from public GitHub repositories on 2026-12-27. Nothing was requested from sec.gov, so these are third-party copies and have not been compared with the SEC originals. The two .idx files are excerpts. Two files were renamed. The files come from different filings and do not form a matching set.

## master.idx
- Quarterly master index excerpt, 1993 Q4
- Repository: https://github.com/sec-edgar/sec-edgar (Apache-2.0)
- Commit: 97db601615ebedd49637fb4ed847b3f714114720
- Path: secedgar/tests/data/filings/master/master.idx
- SHA-256: 8b7e59c2315b19b11beef6d782c3d6cd32863414a347ac5b699c1b34b0c5f2b0

## master.20181231.idx
- Daily master index excerpt. Dates are YYYYMMDD and the last column is 'File Name'
- Repository: https://github.com/sec-edgar/sec-edgar (Apache-2.0)
- Commit: 97db601615ebedd49637fb4ed847b3f714114720
- Path: secedgar/tests/data/filings/daily/master.20181231.idx
- SHA-256: 987b3f056fc5e3b4e9a525565af2303dff152dc8b0a85e6f5115772d6de1d485

## 0001213900-24-004875-index.json
- Directory listing for a DatChat 8-K
- Repository: https://github.com/dgunning/edgartools (MIT)
- Commit: 5358cd4954229c9c53265455898c3b9008ef3f21
- Path: data/attachments/0001213900-24-004875-index.json
- SHA-256: ace8f1ca9971f0ee80ce6f9e86c41d51073779bfcf5d4568f0c40fc172f34b21

## 0001193125-24-152391-index-headers.html
- Header page for a 23andMe 8-K; lists TYPE, SEQUENCE, FILENAME, DESCRIPTION
- Repository: https://github.com/dgunning/edgartools (MIT)
- Commit: 5358cd4954229c9c53265455898c3b9008ef3f21
- Path: data/headers/23AndMe.index-headers.html
- SHA-256: 40d89457aeae7b3859f27b22fa7c068e489a4ac9fcc0318bc6c70c654f8e3bb2

Licence texts: LICENSE-sec-edgar.txt (Apache-2.0) and LICENSE-edgartools.txt (MIT). No NOTICE file was found in either repository. These licences may not cover text written by the filers.

# Derived header excerpts

The files in header_excerpts/ are NOT byte-for-byte copies. Each is a full submission from dgunning/edgartools (MIT, commit 5358cd4954229c9c53265455898c3b9008ef3f21) with the contents of every <TEXT> block removed. They use plain tags, not the HTML-escaped tags of an -index-headers.html page. They have not been compared with the SEC originals.

## header_excerpts/0000320193-24-000123.txt
- Apple 10-K filed November 2024 with an EX-10 exhibit
- Source path: data/sgml/0000320193-24-000123.txt
- Source SHA-256: 347c28e05fd61467c0ce9f4c0b8a264670011b9afb07930e2233a46dbb73914b
- Excerpt SHA-256: d1cbdf084d34948dbc6d568e84a3a08d5d539c063b7cf4b2242cb69077884b95

## header_excerpts/0001193125-24-100942.txt
- Filing whose header lists one CIK (1100663) in two FILER blocks
- Source path: data/sgml/0001193125-24-100942.txt
- Source SHA-256: c3d606bdacbe82b78c8493b9079436d6c08c4671659cdf86c331472ee0a32bf1
- Excerpt SHA-256: bb393a7a044ad646b4c6006c9527c305ed23b5555de66b5408c72ed17dc56456

## header_excerpts/0001104659-25-002604.txt
- SC TO-T/A whose header states subject-company and filed-by roles
- Source path: data/sgml/0001104659-25-002604.txt
- Source SHA-256: eed75aa14c6479a81d87aeef583972b2c239385a05bf9bd98c320643faeafdb8
- Excerpt SHA-256: 38afb3bf5366c8310e3f85eeb81ba55855012368e489a772d6d790a608dc23fa
