# Literature review (31 December 2026)

**Status:** targeted web search, not a systematic review. Some papers were read only as search excerpts (marked †). Before submission, read each cited paper in full and search ACL Anthology, Google Scholar and SSRN by hand.

## Answer
No study found here tests CUAD-trained clause detection on a random, weighted sample of later SEC contracts labeled under CUAD's rules. Each separate piece has been done before, so the claim must be about the combination.

## Closest work

| Work | What it did | What LexShift would add |
|---|---|---|
| Hendrycks et al. 2021, CUAD | 510 SEC contracts, 41 clause types, expert labels | The source data |
| Tuggener et al. 2020, LEDGAR | Labeled provisions from SEC Exhibit 10 contracts, and tested transfer to other contracts | Matched clause definitions and a defined population |
| Xu et al. 2022, ConReader | Trained on CUAD, tested on Contract Discovery, using only **clause types CUAD does not have**. Scores fell from 47.2 to 15.9 (AUPR), which the authors link to the different labels | The same clause types on both sides, so the test is about new contracts, not new questions |
| A Few Good Clauses 2026 | Compared models on 24 new SEC contracts labeled by at least two lawyers each | More contracts, known selection chances, intervals and a CUAD comparison |
| ContractEval 2025 † | Tested 19 language models on CUAD's 102 test contracts | New contracts outside CUAD |
| Adelson and Nyarko 2025, Material Contracts Corpus | More than one million SEC contracts with machine-assigned types | Clause labels |
| Abstention Errors in CUAD 2026 † | Examined no-answer errors and how many examples support each CUAD score | A new target population |

**A Few Good Clauses is the most similar.** It kept only contracts where an early pass found at least 22 of its 26 fields, reports no confidence intervals or labeler agreement, and its authors work for the company selling one of the models. LexShift's random sample and stated uncertainty are real differences.

## Methods to cite, not claim as new
- **Weighted scores from unequal samples.** Active testing in NLP (2026) † and stratified estimates of classifier accuracy (Kumar and Raj 2018) † already use this approach. One 2025 hate-crime study estimated F1 from strata that included a huge, almost empty group, much like our "unlikely" group †.
- **Leakage and duplicates.** Widely studied in other fields. Our CUAD overlap check is supporting evidence.
- **Time shift in legal text.** Studied for court decisions (2026) †.

## What can be claimed, if the results support it
> We estimate how well CUAD-based clause detection carries over to a defined population of later SEC commercial contracts, using a random sample with known selection chances, matched labeling rules, and no shared companies between development and test.

## What cannot be claimed
- First SEC contract dataset, first CUAD transfer test, or first test on new SEC contracts.
- That any drop is caused by time. Contract mix, labelers and drafting also differ.

## Risks this search raised
1. **Labels.** If our labelers apply the rules differently from CUAD's, that would look like a drop in performance. Relabeling some CUAD contracts ourselves is essential, not optional.
2. **CUAD may miss clauses.** Independent checks on GitHub report clauses CUAD did not label. These are informal, but our relabeled CUAD set can measure it.
3. **Model memory.** Large language models may have seen both CUAD and these filings in training. Report this limit.

## Sources
- CUAD: https://arxiv.org/abs/2103.06268
- LEDGAR: https://aclanthology.org/2020.lrec-1.155/ (from the project's earlier review)
- ConReader: https://aclanthology.org/2022.emnlp-main.166.pdf
- A Few Good Clauses: https://arxiv.org/abs/2605.05532
- ContractEval: https://arxiv.org/abs/2508.03080
- Material Contracts Corpus: https://arxiv.org/abs/2504.02864
- Abstention Errors in CUAD: https://arxiv.org/abs/2609.13274
- Active Testing in NLP: https://arxiv.org/abs/2603.21840
- Classifier risk estimation: https://arxiv.org/abs/1607.02665
- Hate-crime estimation: https://arxiv.org/abs/2505.04643
- Time shift in court decisions: https://arxiv.org/abs/2605.24452
- Informal CUAD label check: https://github.com/sandeepvijayarao09/contract-clause-review-audit
