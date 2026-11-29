Build a data dashboard to go with the attached report, `report.md`. All data is in the attached `report-data.json`.

## The files

`report.md` is an engineer's note on a two-wave study. It measures what three AI assistants tell shoppers in Dubai about Huda Beauty:
- visibility: is the brand named unprompted?
- stability: do the same brands come back when the question is asked again?
- accuracy: do claims about the brand match a dated fact sheet?

A judge model graded the claims. I checked a stratified sample of its verdicts by hand, blind first, then in a review of the disagreements. Read the whole report before you design anything. It explains the pipeline, the measures and the formulas, and it says which comparisons hold.

`report-data.json` holds the output of every named SQL query in `analysis.sql`, for each wave: `waves["1"].queries[name]` and `waves["2"].queries[name]`. Each query has `columns` and `rows`. Every value is the exact string the query printed. An empty string is an empty cell: for example, there is no Wilson interval for a stratum that was labelled in full. The report cites these query names in square brackets, such as [mention_by_endpoint].

Each query also carries `sql`, its full definition with comments. Use it to find out what a column means. The comments were written for wave 1, so their counts (934 claims, 80 labels, 14 contradictions, 1 search-off run) are wave 1 values; for wave 2, the rows and the report hold. Two queries carry a `note` that corrects their comment.

`reference` in the same file holds text only, with no figures:
- `prompts`: the wording of every prompt;
- `fact_sheets["1"]` and `fact_sheets["2"]`: the fact, absence and gap statements of sheet v1.0 (wave 1) and sheet v2.0 (wave 2);
- `rank_of_brands`: what that column means.

Use them for labels and tooltips only. A claim is always read against its own wave's sheet: F17 means different things in v1.0 and v2.0.

## Rules on numbers

1. Every number on the dashboard comes from `report-data.json`. Do not invent, estimate, round, smooth or illustrate any number, and do not fill gaps with sample or placeholder data. If a query is empty or a result is null or dull, show it as it is.
   - One exception: figures that appear only in the report's text, such as the section 3.1 change table, may be shown as quoted report text. Label it "Report §3.1" and style it apart from data figures.
2. Show decimals exactly as printed: 0.6 stays 0.6, even where the report writes 0.600. Next to a share, give its counts, such as "18 of 30".
3. You may derive only two kinds of figure:
   - a count divided by its total within the same row;
   - the total of the [spend_estimate] rows for one wave, labelled "sum of rows". This matches the report's totals of 13.02 and 14.08.

   Do not recompute intervals, agreement, Jaccard or corrected totals; the file already holds them.
4. Every chart, table and stat tile carries a source line naming the wave and the query, such as "Wave 2 · [judge_confusion]". Tooltips repeat the raw row.
5. Do not compare the waves, draw a conclusion or state a cause unless the report does. Where the report notes a caveat for a figure, put that caveat beside the figure. For example, the wave 2 agreement interval is too narrow, the Claude search tool changed between waves, and one labeller did all the labelling.

## Labels

- Endpoints: `openai` is GPT (gpt-6-luna), `google` is Gemini (gemini-4-hydrogen) and `anthropic` is Claude (claude-haiku-5-5).
- Arms:
  - `instability`: discovery prompts D1 to D6, 5 runs each, with search;
  - `claims`: brand-named prompts B1 to B10, with search;
  - `memory_control`: B1 to B10 without search.

  Label them by what they are ("Discovery, search on", "Brand-named, search on", "Brand-named, search off"), not by the internal names.
- Verdicts: aligned, partly aligned, contradicts, unverifiable. Judge strata: `partly_aligned_silence` is "Partly aligned: sheet silent on part" and `partly_aligned_other` is "Partly aligned: other".
- Prompts: show the id with its wording from `reference.prompts`, such as "D4 · need a setting powder that doesn't look cakey…", and the full text on hover.
- Facts: in [contradictions], show each fact id with its statement from the same wave's sheet, on hover or in an expandable row.
- [mention_by_prompt] `rank_of_brands`: show it as positions, such as "4th of 9", following `reference.rank_of_brands`. Do not average it.
- Item ids (L34) and fact ids belong to one wave. Wave 1's L34 and wave 2's L34 are different claims, so each wave's tooltips use only that wave's ids and sheet.
- [verdicts_by_question] cells read "supported / contradicts / unverifiable", where supported is aligned plus partly aligned (see its `sql`).
- [contradictions] lists only claims the judge marked "contradicts", so show the judge's verdict as a fixed column and say so.
- [search_tool_errors]: Gemini reports no status for each search call, so its rejected-search cells are empty, meaning unknown rather than zero. Say that.
- [verdict_totals_judge_vs_corrected], wave 2:
  - The judged counts add up to 1,192, which is every judged fact claim.
  - The labelling frame is 1,191, because one aligned claim named by a flagged judge call was left out (report §3.2).
  - The corrected estimates are rounded to whole claims, so they add up to 1,190.

  Put this beside the panel.

## Structure

Follow the report's order, and do not mix the waves inside a section.

1. **Header.** One sentence on what the study measures, then the collection dates (22 and 26 November 2026), the three assistants and the judge model (claude-sonnet-5-5).
2. **Pipeline.** A flow diagram of the steps in report section 2.2, each naming its validator. Under it, counts per wave from [pipeline_ledger], [pipeline_flag_counts] and [collection_ledger], including rate-limited attempts.
3. **Wave 1:**
   - Visibility: [mention_by_endpoint] as rates with Wilson intervals; [mention_by_prompt] as a prompt-by-assistant grid.
   - Stability: [brand_list_overlap_by_endpoint] and a grid from [brand_list_overlap].
   - Search: [search_use] and [search_tool_errors].
   - Accuracy: [verdicts_by_endpoint] as 100% stacked bars by arm and assistant, with claim counts; [verdicts_by_question] as a grid; [contradictions] as a sortable table showing the judge's verdict beside the blind and adjudicated labels; [control_responses]; [coffee_cake_claims]; [stance_by_endpoint].
   - Checking the judge: overall agreement as stat tiles, blind and after review, with intervals ([judge_agreement_overall], [adjudicated_agreement_overall], [judge_agreement_cluster_interval]); [judge_agreement_by_stratum] with population and n on every bar; [judge_confusion] as a heatmap; [verdict_totals_judge_vs_corrected] as paired bars; [adjudication_moves]; [extraction_faithfulness].
4. **Wave 2.** Open with the change table from report section 3.1, each wave 1 fault paired with its fix. Then the same panels as wave 1, in the same order and layout, so that a reader can look across. Give the L49 item the same disclosure the report gives it. Leave out [verdicts_common_prompts] and [wishful_f14_verdicts]: the report does not discuss them.
5. **Cost.** [spend_estimate] for each wave, with the pricing notes from report section 4.
6. **Limits.** Report section 5, kept short, as plain text.

Leave out a query only if no panel needs it, and list what you left out at the end of your reply.

## Design

- Plain and dense, for a technical reader. No hero sections, gradients, decorative icons or marketing copy.
- A chart title says what is measured, such as "Share of discovery answers that name Huda Beauty". Put findings in a one-line caption, worded as the report words them.
- One colour per assistant and one per verdict, used the same way in every chart. The palette must be safe for colour-blind readers and work in light and dark themes.
- Show n on every bar and cell. Where an interval is missing because a stratum was labelled in full, say "census, no interval"; do not draw an empty bar.
- Tables: sortable, numbers right-aligned, long claim text wrapped, never cut off.
- British spelling. No em dashes or en dashes. No exclamation marks.
- Must work on a phone with no sideways scrolling: tables scroll inside their own box.

## Before you finish

Pick 15 numbers from across the dashboard and check each one against `report-data.json`. Then reply with:
- the check, as a table: number, panel, query, row;
- the queries you did not use;
- anything in the data that you could not show faithfully.
