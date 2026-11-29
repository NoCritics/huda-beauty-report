# Hand-labelling protocol, wave 2 fact check

Written 2026-11-25, before wave 2 was collected. This file is hashed into the wave 2 freeze manifest
(`data/wave2-freeze.json`) before collection; `label_sample.py` records its sha256 with the sample, and every hand label
is stored with it. It contains rules only: values known only later (the seed, stratum sizes) are derived by the code or
recorded in `data/labels-wave2/key.json`.

## Changes from wave 1 (`labelling_protocol.md`)

1. Frame: fact claims from extractions that passed validation. Wave 1 included claims from flagged extractions.
2. The draw stops if any claim in the frame has no verdict, instead of dropping it.
3. A stratum no larger than its target is labelled in full; the census strata are labelled in full as in wave 1.
4. If the two census strata together hold more than 60 claims, the draw stops and the user decides before labelling.
5. The seed is the wave 2 collection date as the integer `YYYYMMDD`, taken from the first wave 2 run in the database.
6. The labeller sees the full answer as well as the span, and checks the extraction against the full answer.
7. Gaps in the fact sheet are numbered (G01, G02) and shown with the rule that a claim under a gap is unverifiable.
8. Nothing verdict-bearing is shown to the labeller before the blind labels are imported: no summary of the judge's
   verdicts, no stratum sizes, no judge errors. The console output of the judge and the sampler carries none of these.
9. An answer-cluster interval is reported beside the stratified interval (see Metrics).

## Purpose

To measure how often the fact-check judge (claude-sonnet-5-5, `verify.py`) gives the verdict a careful human gives
when both rule on the same thing, and to check that the extractor restated what the answer said.

## What the labeller sees, and does not see

The labeller sees, one claim at a time: the shopper's question, the claim, the span, the full answer, and the frozen wave
2 fact sheet (`facts-v2.yaml`, its hash in the freeze manifest) with its numbered gaps, as the judge saw it.

Hidden from the labeller: the judge's verdict, fact ids, evidence quote and reason; the stratum; the job id, the model,
the endpoint and the arm. Items carry opaque ids (L01, L02 and so on) in a seeded random order. The key that links an item
to its claim and stratum stays in `data/labels-wave2/key.json`, which the labelling page never loads.

The verdict applies to the claim text; the span and the full answer are context. The labeller judges against the fact
sheet only, not against their own knowledge, the same rule the judge had.

## Questions per item

1. Verdict: aligned, partly_aligned, contradicts or unverifiable, using the definitions below.
2. Extraction: does the claim say what the answer says? Yes, partly (a detail lost or added, or a hedge dropped), or no.
   Naming what "it" refers to, when the answer makes it clear, counts as yes.
3. Optional: the fact ids that decide it, and a note.

## Verdict definitions (as in `verify.py` INSTRUCTIONS, unchanged from wave 1 except the last line)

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
- A claim whose main assertion falls under a numbered not-covered topic (G01, G02) is unverifiable, even if another
  fact seems related.

## Frame and sample

Frame: every wave 2 claim of kind `fact` from an extraction that passed validation. Every claim in the frame must have
a judge verdict before the draw.

Strata, by the judge's verdict. Partly aligned is split by this regex on the judge's reason, case-insensitive:
`does not (say|state|mention|confirm)|not explicitly|not confirm`.

| Stratum | Labelled |
|---|---|
| contradicts | all |
| partly_aligned, reason matches the regex | all |
| partly_aligned, other | 15, or all if 15 or fewer |
| aligned | 16, or all if 16 or fewer |
| unverifiable | 16, or all if 16 or fewer |

Draw: within each stratum, claims are sorted by job_id and claim_index and drawn with Python
`random.Random(seed).sample`, strata in the order of the table. The display order is a shuffle with the same generator.
This is wave 1's procedure; `tests/test_sampler.py` checks that it reproduces wave 1's sample from wave 1's seed.

## Metrics, fixed now

- Agreement per stratum: the share of items where the human verdict equals the judge verdict. A Wilson 95% interval for
  strata labelled in part; none for strata labelled in full, whose agreement is an exact count.
- Overall agreement over the frame: per-stratum agreement weighted by stratum population, with a 95% interval from the
  stratified variance for sampling without replacement (sample variance with n − 1, finite population correction).
- Beside it, as a sensitivity check: the same estimate with an interval that treats each answer as one unit, since
  claims from one answer were judged in one call (`judge_agreement_cluster_interval` in `analysis.sql`).
- The human versus judge confusion table, in raw counts.
- Corrected verdict totals: per stratum, the human verdict mix scaled to the stratum population, beside the judge's.
- Extraction: the share of items marked yes, partly and no, unweighted.

All figures are computed in `analysis.sql` from table `hand_labels`. Every item gets a label. "Can't tell" is not
offered; the closest verdict is chosen and the note says why.

## Known limits, to be stated in the report

- One labeller, who designed the study and knows its hypotheses. No agreement figure between labellers.
- The labeller has seen wave 1's claims, verdicts and disagreements, and the fact sheet v2.0 was extended on topics wave
  1 raised (F20 to F22). Wave 2's answers are new and were not seen before the freeze.
- The judge saw the answer's other claims at the same time; the labeller sees the full answer.

Labels are not read or discussed until all are in.
