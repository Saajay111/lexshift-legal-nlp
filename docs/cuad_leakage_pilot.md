# Running the CUAD leakage pilot

The frozen rules are in `cuad_leakage_rules.md`. This page only says how to run the
steps. The tool makes no network requests and trains no model.

Every step takes the same four paths. The output folder must be outside any Git
repository, because it holds contract names, pairs, and labels.

```bash
lexshift-cuad-leakage STEP --release PATH/CUAD_v1 --manifest PATH/cuad_fulltext_manifest.csv \
  --split PATH/data.zip --out PRIVATE_FOLDER
```

| Step | What it does |
|---|---|
| `issuers` | Checks the 510 texts and writes `issuer_questions.csv` |
| `pairs` | Compares the contracts once and chooses the pairs to label |
| `label` | Opens the local labeling pages; add `--labeler second` for the second person |
| `status` | Counts unfinished labels, without showing labels or results |
| `report` | Locks the labels, checks the official split, and writes `report.json`, with totals only |

**Issuer questions.** Fill in the `decision` column. For a `pair`, write `same` or
`different`. For a `name`, write `ok` if `name_a` is the issuer, or the correct name.
`pairs` stops while any decision is blank.

**Labeling.** Press 1 to 7 or click a button. Each label is saved before the next pair
appears, so you can stop at any time. A later label for the same pair replaces the
earlier one. Do not open `pairs.json` or `analysis.json` before both people finish: they
show how each pair was found. The second labeler must not open `labels_owner.csv`.

**Reporting.** `report` stops while either person has pages left. If there is no second
labeler, add `--without-second` for a provisional result. The first run writes
`label_lock.json`, with the time and the SHA-256 of both label files, before it works out
any result. `report.json` is never replaced. If a label file changes later, including by
the second labeler, each new report goes to `report_labels_changed_1.json` and so on,
marked "labels changed after results were seen".

The two labelers use different ports by default, and one port cannot serve both.

Pairs are chosen only once. Changing the rules or an issuer decision afterwards stops the
later steps.
