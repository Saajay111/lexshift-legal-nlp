# CUAD leakage pilot: frozen rules

**Version 1. Approved by the project owner on 2026-12-27 and committed before any
contract texts were compared.** The tool pins this file's SHA-256, so it cannot change
unnoticed. A later change needs the owner's approval, a new version, and a note of what
had already been seen.

## Question

How many CUAD contracts have a related contract that a random split could put on the
other side? No model is trained.

## Already known when these rules were written

- From filenames, about 15% of test contracts share an issuer with training in random
  80/20 splits (about 15 of 102; 95% range 9 to 22). 35 issuers have more than one
  contract, covering 87 contracts; the largest has 5.
- One pair of contracts has identical text.
- Some filenames show parts of one exhibit, such as names ending in `Agreement1` to
  `Agreement4`.
- The filenames, their formats, and the official split's sizes had been seen. No text
  similarity had been measured.

This is why sharing an issuer does not count as leakage below.

## Sources

- Texts: the 510 CUAD v1 texts whose decoded-text SHA-256 values are in
  `cuad_fulltext_manifest.csv`. Any mismatch or missing text stops the pilot.
- Titles, parties, and dates: `master_clauses.csv` from the same release.
- Official split: `train_separate_questions.json` and `test.json` in `data.zip` from
  `The-Atticus-Project/cuad` at commit `67faa0e6023b04fcaae6cc09497ab00e5d63a2a2`,
  SHA-256 `f8161d18bea4e9c05e78fa6dda61c19c846fb8087ea969c172753bc2f45b999a`. Titles
  are matched after removing case, punctuation, and repeated `.pdf` endings. All 510
  must match exactly once, or the pilot stops.

Contract text, contract names, pair lists, and labels stay outside Git.

## Relation labels

| Label | Meaning | Leakage |
|---|---|---|
| `duplicate` | The same text, apart from case, spacing, or conversion noise | Yes |
| `same_exhibit` | Parts of one filed exhibit | Yes |
| `same_agreement` | Amendment, restatement, renewal, or another version | Yes |
| `template` | A different deal with largely the same drafting | No; secondary result |
| `same_issuer` | Nothing in common except the issuer | No |
| `unrelated` | Unrelated, or only standard clauses in common | No |
| `unsure` | Cannot be decided from the texts | Reported as a range |

If several apply, the first in this table is used. Only a person's label makes a pair
related. Similarity, a shared issuer, or any other rule never does.

## Issuer groups

Issuers are grouped automatically only when the filename's issuer names are equal after
removing case, punctuation, and common company endings. Possible matches and irregular
filenames are listed for the owner, and stay ungrouped until decided. All decisions are
recorded before contracts are compared.

## Candidate pairs

A pair is a candidate if any of these holds. Being a candidate proves nothing.

1. **Identical:** equal text after normalizing case and spacing.
2. **Issuer:** the same issuer group.
3. **Exhibit:** the same filename issuer, date, and exhibit number, or the same filename
   issuer with titles that differ only in a final part number.
4. **Reference:** the first 5,000 characters of one text contain a word starting with
   `amend`, `restat`, `supplement`, `renew`, `extension`, or `addendum`, and also
   contain the other contract's document title and its agreement date.
5. **Similarity:** at least 20% of the shorter contract's distinctive sequences are
   shared, and at least 50 distinctive sequences are shared.
6. **Safety net:** at least 50% of the shorter contract's sequences are shared before
   removing boilerplate.

Definitions:

- A *sequence* is 8 consecutive words, compared by letters and digits only, without
  case. Each distinct sequence counts once per contract.
- *Boilerplate* is any sequence found in contracts from four or more issuer groups. An
  ungrouped contract is its own group. Every other sequence is *distinctive*.
- The *shorter* contract is the one with fewer sequences of the kind being counted.

Thresholds of 10% and 40% in rule 5 are reported as a sensitivity check. They never
replace the main result.

## Pairs to label

- **Candidates:** all of them if there are 200 or fewer. Otherwise all pairs from rules
  1 to 4, plus a random sample of the others that brings the total to 200, with at least
  50 from the others.
- **Missed pairs (50):** 20 random near misses, which are non-candidates with 10% to
  under 20% of distinctive sequences shared, and 30 random contracts, each paired with
  its most similar non-candidate. If there are fewer than 20 near misses, more random
  contracts make up the 50. No pair is used twice.
- **Repeats:** 20 random pairs appear a second time, with the sides swapped. The first
  label is used.
- **Second labeler:** another person labels 30 pairs, drawn at random in turn from each
  rule and from the missed pairs, without seeing the owner's labels. Raw agreement and
  Cohen's kappa are reported, for all labels and for leakage yes, no, or unsure. The
  owner's labels decide.

The order is random. The pages do not show scores or the rule that found a pair. The
random seed for all sampling is 20261227.

## Splits

- 10,000 random splits, each with 408 training and 102 test contracts, seeds 0 to 9,999.
- The official split.

For each: the share of test contracts with a directly related contract in training, and
the number of the 510 contracts with a related contract on the other side. Random splits
give the median and the 2.5% to 97.5% range. The simulated means are checked against the
exact formula.

Every result is given for leakage as a whole and for `duplicate`, `same_exhibit`,
`same_agreement`, and `template` separately, with the number of pairs, contracts, and
groups, and the largest group size. A *group* is a set of contracts connected by
confirmed pairs.

## Decision

*Share* is the median share of test contracts with a related contract in training over
the random splits. *Groups* counts separate leakage groups. Templates are not included.

| Result | Decision |
|---|---|
| Share 10% or more, and 20 or more groups | **Go** |
| Share 10% or more, and fewer than 20 groups | **Hold** |
| Share 5% to under 10% | **Hold** |
| Share under 5% | **No-go** |

With 102 test contracts, a median of 10 is 9.8%, so 10% needs 11.

The result is **inconclusive** instead if any of these holds:

- more than 2 of the 50 missed pairs are leakage;
- fewer than 18 of the 20 repeats agree on leakage yes, no, or unsure;
- counting every `unsure` or unlabeled candidate as related, instead of as not related,
  changes the decision.

The result is **provisional** if the second labeler's 30 pairs are not complete.

**What the decision means.** Go means running the model experiment next. It does not
prove the paper or show that overlap raises model scores. Templates cannot turn No-go
into Go, but they may support a new question that the owner approves separately. The
percentages and counts above are judgments, not published standards.
