# Labeling the SEC practice contracts

`lexshift-label-sec` opens a local page that shows one full contract beside its questions.
It makes no network requests and answers only on `127.0.0.1`.

```bash
lexshift-label-sec --root PRIVATE_SEC_FOLDER --labeler L1
```

## Private inputs

None of these belong in Git:

| File in the private folder | Used for |
|---|---|
| `frame/practice_20.csv` | Which contracts to show, in order, and their hashes |
| `text/text_part_NNN.zip` | The full texts |
| `frame/labeling_guide.md` | Sections 2, 3, 4, and 7: reasons, questions, and short rules |

The guide is read when the program starts, so its rules are not copied into the code. The
program stops if it cannot find everything it needs in the guide, or if any text does not
match its `text_sha256`. It never prints contract text.

The page shows the contract ID, but not the filename, `title_group`, any model output, or
another labeler's answers. It does not mark any wording in the contract.

## How the text is shown

Some files put a whole contract on one line, and others break lines in the middle of a
sentence. The page joins wrapped lines and breaks up very long ones, so **some paragraph
breaks are the page's, not the contract's**. Only spacing changes. Control characters that
cannot be displayed appear as `�`.

## Answers

- The clause questions appear once the file is marked usable.
- "Present" needs at least one selected passage and "Cannot tell" needs a reason before the
  contract can be finished.
- Each change is saved before the page shows it. If saving fails, a red message says so and
  the page goes back to the last saved answer.
- A finished contract is locked. It can be reopened, and the file records that.

**Reading time** counts while the page is visible, in front, and used within the last two
minutes. It stops when the contract is finished and continues if it is reopened. A crash can
lose up to 15 seconds.

## Label files

Each labeler has one file, `labels/practice/labels_L1.jsonl` and so on, and one port: 8771
for `L1`, 8772 for `L2`. IDs run from `L1` to `L99`, and names are refused. Labelers must not
open each other's files.

The file is only added to, one JSON line per change. The `finished` line repeats the whole
result under `result`: usable or not and why, the five answers with their passages, reasons,
and unsure ticks, the start and finish times, `active_seconds`, and the hashes of the text
and the guide. If a contract was reopened, use its last `finished` line, and only when no
`reopened` line follows it.

`start` and `end` count Unicode characters, from 0, in the decoded text of the file: UTF-8
without its byte-order mark, or Windows-1252 if it is not UTF-8. `text` is exactly
`contract[start:end]`, including any line breaks inside it.

The program stops if a contract's file changed after labeling started, or if another
program added to the same label file.
