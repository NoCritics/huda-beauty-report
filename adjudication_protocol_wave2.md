# Adjudication protocol, wave 2 fact check

Written 2026-11-25, before wave 2 was collected, and hashed into the wave 2 freeze manifest. It adds a second, unblinded
pass to `labelling_protocol_wave2.md`, which stays unchanged. The blind labels in table `hand_labels` stay as recorded and
remain the headline figures; adjudicated figures are reported second and marked as not blind.

## Changes from wave 1 (`adjudication_protocol.md`)

1. Items are chosen by the same rule, but only after every blind label is imported.
2. The page shows the numbered gaps with the gap rule, as the blind page does.
3. Results carry the protocol's sha256; an import with any other hash is refused.
4. The adjudicated agreement is not called an upper bound. It is not an independent estimate: only disagreements are
   reviewed, with the judge's reasons visible, so it can only rise. It is reported without an interval.

## Which items

Chosen by rule, not by hand:

- Verdict review: every labelled claim where the blind human verdict differs from the judge verdict.
- Extraction review: every labelled claim whose blind extraction label is "partly" or "no".

## What the labeller sees

For each item: the question, the claim, the span, the full answer, the labeller's own blind verdict, extraction label and
note, and the judge's verdict, fact ids, evidence quote and reason. Plus the same frozen fact sheet and verdict
definitions as the blind pass. Claude Code adds no commentary on individual items; questions are answered by quoting the
definitions only.

## What the labeller records

- Final verdict, one of the four: the blind label kept, the judge's taken, or a third verdict.
- Final extraction label (extraction review items only): yes, partly or no. Naming what "it" refers to, when the full
  answer makes it clear, counts as yes. A detail lost or added, or a hedge dropped, counts as partly; a wrong subject as no.
- A note, required when the final label differs from the blind label.

## How it is reported

From table `adjudications` in `analysis.sql`: agreement after adjudication per stratum and weighted overall, without an
interval; the number of items where the labeller moved to the judge's verdict, kept their own, or chose a third, with a
total; and the extraction shares after review.
