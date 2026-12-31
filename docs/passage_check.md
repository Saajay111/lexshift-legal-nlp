# Checking the practice passages

`lexshift-check-passages` opens a local page that shows one passage and asks one question:
does this text contain the clause? It makes no network requests and answers only on
`127.0.0.1`.

```bash
lexshift-check-passages --root PRIVATE_SEC_FOLDER --labeler L1
```

## Private inputs

Neither file belongs in Git:

| File in the private folder | Used for |
|---|---|
| `passages/practice_passages.jsonl` | `passage_id`, `clause`, `text`, `text_sha256`, in the order shown |
| `frame/labeling_guide.md` | The question and Present/Absent rules for each clause, from section 4 |

The program stops if a passage does not match its `text_sha256`, which is the SHA-256 of the
exact text in UTF-8. It never prints passage text. It opens the passage file by name, never
lists that folder, and never opens `practice_key_do_not_open.csv`. Any other field in the
passage file is ignored, so a source or score could not reach the page.

## Answering

| Key | Action |
|---|---|
| 1, 2, 3 | Yes, No, Cannot tell |
| U | Tick or clear "unsure", once there is an answer |
| Enter or right arrow | Next passage |
| Left arrow | Go back |

Every change is saved before the page shows it. The page moves on only when asked, so an
answer can be corrected first. A passage can be skipped, and the start address
`http://127.0.0.1:8871/` always opens the first one without an answer.

The clock counts while the page is visible, in front, and used within the last two minutes.
Going back to a passage continues its time.

## Label files

Each person has one file, `labels/passages_practice/labels_L1.jsonl` and so on, and one port:
8871 for `L1`, 8872 for `L2`. People must not open each other's files.

The file is only added to, one JSON line per change. Each line has the labeler, passage,
clause, time saved, total `active_seconds` so far, and the hashes of the text and the guide.

| `event` | Meaning |
|---|---|
| `opened` | The passage was shown, for the first time or again |
| `answer` | An answer or the unsure tick was set. The last one counts |
| `reading` | More active time |

An `answer` line has `previous`, the answer it replaced or null, and `after_return`, which is
true if the person had answered, left the passage, and come back. For the time taken to
reach the first answer, use `active_seconds` on the first `answer` line.
