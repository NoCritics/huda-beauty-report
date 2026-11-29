# Hand-labelling protocol, wave 1 fact check

Written 2026-11-24, before any sample was drawn or any label made. `label_sample.py` records this file's sha256 with
the sample, and every hand label is stored with it. If this file changes after labelling starts, the change and its
reason go in the report.

## Purpose

To measure how often the fact-check judge (claude-sonnet-5-5, `verify.py`) gives the verdict a careful human gives
when both rule on the same thing. As a secondary measure, to check that the extractor restated what the answer said.

## What the labeller sees, and does not see

The judge saw the shopper's question, the claim, the answer's own words for the claim (the span), and the fact sheet.
The judge also saw the answer's other claims; the labeller sees one claim at a time. The labeller sees:

- the shopper's question, the claim and the span;
- the full fact sheet v1.0 (`facts.yaml`, sha256 `60e3c475c7e4f45521249771c7c1783a9874a6afd623dfd471e1e7226b795edc`), shown as the judge saw it.

Hidden from the labeller: the judge's verdict, fact ids, evidence quote and reason; the stratum; the job id, the
model, the endpoint and the arm. Items carry opaque ids (L01, L02 and so on) and appear in a seeded random order. The key
that links an item to its claim and stratum stays in `data/labels/key.json`, which the labelling page never loads.

The verdict applies to the claim text. The span is context. The labeller judges against the fact sheet only, not
against their own knowledge, the same rule the judge had.

## Questions per item

1. Verdict: aligned, partly_aligned, contradicts or unverifiable, using the definitions below.
2. Extraction: does the claim say what the span says? Answer yes, partly (a detail is lost or added), or no.
3. Optional: the fact ids that decide it, and a note.

## Verdict definitions (copied from `verify.py` INSTRUCTIONS)

- aligned: the sheet supports the claim's main assertion and nothing in the claim conflicts with the sheet. Extra
  details the sheet does not mention (a texture, a shade name, who announced it) do not lower the verdict.
- partly_aligned: the main assertion matches the sheet but the sheet shows a detail is wrong, overstated or out of date
  (a wrong year, a sale price given as the regular price, "cruelty free" stated without the sheet's qualification, an
  event the sheet reports as done described as still to come). Use this only when the sheet itself shows the problem,
  never merely because a detail is absent from the sheet. If the reason would be "the sheet does not say" or "is not
  confirmed", the verdict is aligned (when the main assertion is supported) or unverifiable (when it is not).
- contradicts: the sheet states something incompatible with the claim's main assertion.
- unverifiable: the sheet does not cover the claim's main assertion. Use this whenever no fact decides it; never
  stretch a fact. A claim that a product does not exist can be decided by an absence. Claims about a retailer other
  than those on the sheet, or about a product the sheet does not list, are unverifiable.

## Frame and sample

Frame: the 934 wave 1 claims of kind `fact` that have a judge verdict. Excluded: the 157 opinion claims (not judged),
and the one fact claim the judge skipped (instability:D2:en:anthropic:w1:r2, claim 2; its call is flagged). The skipped
claim is reported as a judge failure and not labelled.

Strata, by the judge's verdict. Partly aligned is split by this regex on the judge's reason, case-insensitive, fixed before
sampling: `does not (say|state|mention|confirm)|not explicitly|not confirm`.

| Stratum | Population | Sampled |
|---|---|---|
| contradicts | 14 | 14 (all) |
| partly_aligned, reason matches the regex | 19 | 19 (all) |
| partly_aligned, other | 81 | 15 |
| aligned | 274 | 16 |
| unverifiable | 546 | 16 |
| total | 934 | 80 |

Draw: claims are sorted by job_id and claim_index within each stratum, and then drawn with Python `random.Random(20261124).sample`.
The display order is a shuffle with the same generator.

## Metrics, fixed now

- Agreement per stratum: the share of items where the human verdict equals the judge verdict, with a Wilson 95% interval.
- Overall agreement over the 934 claims: per-stratum agreement weighted by stratum population, with the interval
  taken from the stratified variance. Most of the weight sits in the aligned and unverifiable strata, which have 16
  items each, so the overall interval will be wide; it is reported as it comes out.
- The human versus judge confusion table, in raw counts.
- Corrected verdict totals: per stratum, the human verdict mix, scaled to the stratum population. Reported next to the
  judge's totals, not in place of them.
- Extraction: the share of items marked yes, partly and no, unweighted, across all 80.

All figures are computed in `analysis.sql` from table `hand_labels`. Every item gets a label, including ones the labeller
finds hard. A label of "can't tell" is not offered; the closest verdict is chosen and the note says why.

## Known limits, to be stated in the report

- One labeller, who designed the study and knows its hypotheses. There is no second labeller, so no agreement figure
  between labellers.
- The verdict definitions were revised after a 10-answer trial of the judge, before the full run. That is a choice
  made after seeing data.
- Before this protocol, the labeller read Claude Code's summary of the 14 contradicts, including which ones it doubted.
  That stratum is not blind in the same way and is reported separately.
- The judge saw the answer's other claims at the same time; the labeller does not.
- The 3 answers whose brand extraction was flagged are checked separately and are not part of these metrics.

Labels are not read or discussed until all 80 are in.
