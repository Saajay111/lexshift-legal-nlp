# CUAD Full-Text Retrieval and Evidence Alignment

**Status:** Alignment utility implemented; full-text archive retrieval and alignment must be run and audited before training.

## Official source

Use the official CUAD v1 archive on Zenodo: https://zenodo.org/records/4595826. The archive is approximately 105.9 MB and includes the full contract TXT and PDF collections alongside annotation materials. The official dataset documentation describes 510 TXT files corresponding to the contracts in the master CSV.

Do not commit the downloaded archive or extracted contract text to this public repository. Keep source data in a private Colab runtime or private storage. The CUAD release identifies CC BY 4.0; retain attribution and review the source datasheet and limitations.

## Alignment policy

The utility maps the PDF-style `source_reference` filename to a same-stem TXT file, then searches for each positive evidence passage. Whole-passage matching first collapses whitespace and prefers case-sensitive matches; case-folded matching is a fallback.

For a positive passage that remains `not_found` and contains the literal `<omitted>` marker, the utility can match each nonempty fragment independently using whitespace normalization only. It reports `ordered_fragments_matched` only when every fragment has exactly one possible ordered, non-overlapping sequence in the full text. Fragment offsets are stored separately in `fragment_alignment_json`, with the original passage in `passage_text`. Whole-passage `start_char` and `end_char` remain empty: the fragments do not define a continuous span across omitted text. Multiple possible sequences and missing fragments remain `not_found`. This fallback does not change `ambiguous_multiple_matches` records.

### Alignment statuses

For positive annotations whose contract text was selected, passage matching can return:

- `unique_whitespace_normalized_match`: one case-sensitive match after whitespace normalization; offsets refer to original TXT characters.
- `unique_casefolded_whitespace_match`: no case-sensitive match was found, and case-folded whitespace-normalized matching found exactly one occurrence; offsets refer to original TXT characters.
- `ambiguous_multiple_matches`: the active whole-passage search found multiple occurrences. The case-folded fallback is used only when the case-sensitive search finds none.
- `ordered_fragments_matched`: the whole passage was not found, it contains the literal `<omitted>` marker, and its nonempty fragments have exactly one ordered, non-overlapping sequence. Fragment offsets are separate and do not imply a continuous span.
- `empty_passage`: the positive annotation's passage text is missing, non-string, empty, or whitespace-only.
- `not_found`: no whole-passage match was found and, when the `<omitted>` fallback applies, fragment matching did not produce exactly one valid sequence; manual review is required.

Other `alignment_status` values are returned before passage matching:

- `not_applicable_contract_level_negative`: CUAD records absence for the contract/category; this is not a negative passage.
- `missing_or_conflicting_source_reference`: the contract has zero or multiple distinct source references.
- `full_text_not_found`: no TXT candidate was found for its source reference.
- `ambiguous_full_text_filename`: multiple distinct candidate texts remain unresolved after annotation-evidence scoring.
- `contract_missing_from_manifest`: an annotation's contract ID has no entry in the generated manifest; this is a defensive fallback.

`matched_full_text` is a manifest status, not a passage-alignment status. A positive row with an unavailable or unresolved contract text receives the applicable manifest status above instead of a passage-matching status.

The utility does not paraphrase, strip punctuation, or guess spans. It records file hashes and character counts, not full contract text. A TXT file may have conversion artifacts; alignment success is not proof that the underlying PDF formatting is faithfully represented.

## Run

After extracting the official archive, locate the `full_contract_txt` directory (folder capitalization may vary), then run:

```bash
pip install -e ".[dev]"
lexshift-align-cuad data/interim/cuad_annotations.csv /path/to/full_contract_txt data/processed/cuad_alignment
```

Inspect `cuad_alignment_report.json`, `cuad_fulltext_manifest.csv`, and `cuad_passage_alignment.csv`. Review all non-unique and unmatched positive passages before using offsets. Do not create negative passage examples merely by assigning the contract-level negative label to arbitrary text.
