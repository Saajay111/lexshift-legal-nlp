# CUAD Ordered-Fragment Alignment Validation

## Scope and method

An independent read-only validation examined all 138 rows with status
`ordered_fragments_matched` in the v2 passage-alignment output. Each row was
matched to the original annotation by the exact
`(contract_id, clause_category, passage_id)` key. Fragment occurrences and
ordered, non-overlapping sequences were recomputed against the manifest-selected
TXT files using whitespace normalization only; the stored fragment JSON was
not treated as the independent search result.

## Results

- Records examined: **138**
- Records passing all checks: **138**
- Records failing any check: **0**
- Exact matches to one original positive annotation: **138**
- Exact original passage-text matches: **138**
- Nonempty fragments examined: **282**
- Fragments with independently verified offsets and content: **282**
- Independently unique ordered, non-overlapping sequences: **138**
- Selected TXT files matched their manifest SHA-256 hashes and character counts.
- UTF-8-SIG decoding succeeded for all **98** distinct selected TXT files; no
  cp1252 fallback was needed.
- No Unicode replacement characters (`U+FFFD`) were found in the selected TXT
  files.

One validated Xencor fragment contained a soft hyphen (`U+00AD`). It was
preserved in both the source annotation and selected TXT; no normalization
removed it.

The NeoMedia record with multiple valid ordered sequences remains
`not_found` and unresolved; it is not included in the 138 unique matches. All
eight whole-passage `ambiguous_multiple_matches` records also remain unresolved.

## Interpretation

Each fragment match is a separate location in the selected TXT. Fragment
offsets must not be joined into a continuous passage span or used to infer text
across `<omitted>` sections.

These results validate alignment against the extracted TXT files. They do not
validate the underlying PDFs' layout, the fidelity of text extraction to that
layout, or the legal interpretation of the passages.
