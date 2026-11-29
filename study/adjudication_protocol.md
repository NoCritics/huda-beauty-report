# Adjudication protocol, wave 1 fact check

Written 2026-11-24, after the 80 blind labels were in and their agreement with the judge was computed, and before any
item was reviewed. It adds a second, unblinded pass to `labelling_protocol.md` (sha256 2869f169…), which stays unchanged.
The blind labels in table `hand_labels` stay as recorded and remain the headline figures; adjudicated figures are
reported second and marked as not blind.

## Which items

Chosen by rule, not by hand:

- Verdict review: every labelled claim where the blind human verdict differs from the judge verdict (47 of 80).
- Extraction review: every labelled claim whose blind extraction label is "partly" or "no" (11 of 80). In the blind pass
  the labeller saw only the span, so a claim that names what the span calls "it" could not be checked.

## What the labeller sees

For each item: the question, the claim, the span, the full answer text, the labeller's own blind verdict, extraction
label and note, and the judge's verdict, fact ids, evidence quote and reason. Plus the same fact sheet v1.0
(sha256 60e3c475…) and the same verdict definitions as in the blind pass. Claude Code adds no commentary on individual
items; questions are answered by quoting the definitions only.

## What the labeller records

- Final verdict, one of the four. This may keep the blind label, take the judge's, or be a third verdict.
- Final extraction label (extraction review items only): yes, partly or no. Supplying the subject that the span refers to,
  when the full answer makes it clear, counts as yes. A detail lost or added counts as partly, and a wrong subject as no.
- A note, required when the final label differs from the blind label.

## How it is reported

From table `adjudications` in `analysis.sql`: agreement after adjudication per stratum and weighted overall, using the
same formulas as the blind figures. Also the number of items where the labeller moved to the judge's verdict, kept their own,
or chose a third, and the extraction shares after review. Seeing the judge's reasons tends to pull a labeller towards the
judge, so the adjudicated agreement is an upper bound and the blind agreement a lower one; the report gives both.
