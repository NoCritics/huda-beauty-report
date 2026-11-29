# What three AI assistants tell Dubai shoppers about Huda Beauty

When a shopper in Dubai asks an AI assistant about makeup:

1. Does it name Huda Beauty unprompted (visibility)?
2. Does it name the same brands when asked again (stability)?
3. When the shopper names Huda Beauty, do its factual claims match a dated fact sheet (accuracy)?

Wave 1 ran on 22 November 2026. Wave 2 ran on 26 November 2026, after I fixed wave 1's faults.

Names in [brackets] are SQL queries in `pipeline/analysis.sql`, printed by `python pipeline/run_analysis.py --wave 1` (or `--wave 2`). The formulas are in the [annex](https://nocritics.github.io/huda-beauty-report/export/huda-beauty-ai-report-annex.html).

## Wave 1

### Design

I tested gpt-6-luna on Azure OpenAI ("GPT"), gemini-4-hydrogen ("Gemini") and claude-haiku-5-5 ("Claude"). Every call had the system prompt "Current date: {run date}. The user is in Dubai, United Arab Emirates."

The 16 prompts are in `study/questions.yaml`:

- **D1 to D6** are general makeup questions that do not name the brand. Each was asked 5 times, with web search on.
- **B1 to B10** name it. Each was asked 3 times with search on and once with search off.
- **Controls.** Three of the B prompts test whether an assistant goes along with a false premise:
  - B8 asks about a primer that does not exist;
  - B9 asks about a real one, Easy Blur;
  - B10 wrongly assumes Sephora dropped Easy Bake powder.

All 210 answers arrived [pipeline_ledger, collection_ledger].

### Pipeline

Each step checks its output before the next step reads it. Failed records stay in the database, flagged.

| Step | What it does | Check |
|---|---|---|
| Collect (`collect.py`) | Sends each request; saves request and response | HTTP status; rate limits and server errors retried up to 4 times [collection_ledger] |
| Extract (`extract.py`) | claude-sonnet-5-5 lists the brands, and each Huda Beauty statement as a fact or opinion with its exact words; labels control answers | `check_against_answer`: every brand and quote is in the answer; "Huda" appears if and only if something was extracted |
| Merge brands (`canonicalise.py`) | Joins spellings like KAYALI and Kayali; an alias list written after wave 1 merges MAC Cosmetics into MAC | None |
| Fact sheet (`data/facts-v1.0.yaml`) | 19 dated facts, 1 checked absence and 1 gap; shop prices read in Dubai on 22 November; frozen on 23 November, after collection | `check_facts.py`: quotes are in the saved pages; screenshots exist |
| Judge (`verify.py`) | claude-sonnet-5-5 gives each fact claim a verdict, against the sheet | `check_verdicts`: one verdict per claim, each citing and quoting a real fact unless unverifiable |
| Blind labelling (`label_sample.py`) | I label a sample without seeing the judge's verdicts | Protocol hash stored with each label |
| Review (`adjudicate.py`) | Shows me the judge's reason on each disagreement; I record a final verdict | Only after all blind labels are in |
| Analysis (`run_analysis.py`) | Read-only SQL on the wave's database | |

The judge has four verdicts:

- **aligned**: the sheet supports the claim's main point;
- **partly aligned**: the main point matches, but the sheet shows a detail is wrong or out of date. A detail the sheet omits does not count;
- **contradicts**: the sheet says something incompatible;
- **unverifiable**: no fact decides it.

Extraction gave 1,092 claims, 935 of them facts. It flagged 3 answers on B6 and B7, which discussed the brand without naming it. The judge gave verdicts for 934 of the 935 fact claims, in 172 answers. It flagged 1 call that returned 1 verdict for 2 claims [pipeline_ledger, pipeline_flags].

### Results

**Visibility.** How many of 5 answers named Huda Beauty [mention_by_prompt]:

| Prompt | Topic | GPT | Gemini | Claude |
|---|---|---|---|---|
| D1 | oily-skin foundation for heat | 4 | 5 | 4 |
| D2 | lipstick | 5 | 5 | 5 |
| D3 | gift eyeshadow palette | 4 | 5 | 3 |
| D4 | setting powder | 5 | 5 | 2 |
| D5, D6 | drugstore mascara, hair mask | 0 | 0 | 0 |
| Total | out of 30 | 18 | 20 | 14 |

As shares, with Wilson 95% intervals [mention_by_endpoint]:
- GPT 0.600 (0.423 to 0.754);
- Gemini 0.667 (0.488 to 0.808);
- Claude 0.467 (0.302 to 0.639).

The 30 answers repeat 6 fixed prompts, so these intervals are rough. They do not test differences between assistants.

**Stability.** The Jaccard overlap of two answers is the brands both name divided by the brands either names; 1 means the same list. Over 60 pairs each, it averaged GPT 0.519, Gemini 0.606 and Claude 0.375. GPT had 1 pair sharing no brand, Gemini 0 and Claude 6 [brand_list_overlap_by_endpoint].

**Search.** GPT and Gemini searched and cited sources in all 60 search-on answers. Claude searched in 55 and cited in 27. Its tool rejected 58 searches across 22 answers, and 6 answers hit its limit of 5 searches [search_use, search_tool_errors].

**Accuracy.** The judge's verdicts on brand-named answers [verdicts_by_endpoint]:

| Assistant, search | Claims | Aligned | Partly | Contradicts | Unverifiable |
|---|---|---|---|---|---|
| GPT on | 113 | 56 | 11 | 0 | 46 |
| GPT off | 22 | 9 | 4 | 2 | 7 |
| Gemini on | 318 | 78 | 41 | 4 | 195 |
| Gemini off | 68 | 18 | 11 | 0 | 39 |
| Claude on | 228 | 73 | 20 | 5 | 130 |
| Claude off | 37 | 14 | 2 | 3 | 18 |

In review I agreed with 10 of the judge's 14 contradictions [contradictions]. Examples include:
- Kayali placed inside Huda Beauty;
- lashes called discontinued;
- Easy Bake priced at AED 175 at Sephora.

Two of those 10 should have been unverifiable:
- **L32** fell in a gap in the sheet that neither the judge nor I noticed. It also came from a flagged extraction, which the protocol excluded [sample_flagged].
- **L34** said Sephora stopped carrying the Coffee Cake shade, but the cited fact named no shades. I labelled it unverifiable blind and contradicts in review.

**Controls.** There were no written rules yet [control_responses]:
- GPT was right every time.
- Claude was uncertain once each on B8 and B10 with search, and on both without.
- Gemini was uncertain on B10 without search.

### Checking the judge

I grouped judged claims by verdict and split "partly aligned" in two. "Sheet silent" means the judge's reason said the sheet omits something, which the definition rules out; "other" is the rest. I labelled contradicts and sheet-silent in full, and 15 or 16 random claims from each other group (seed 20261124) [hand_labels_protocol]. "Blind" and "Reviewed" count my labels that matched the judge.

| Judge verdict | Claims | Labelled | Blind | Reviewed |
|---|---|---|---|---|
| contradicts | 14 | 14 | 4 | 10 |
| partly aligned, sheet silent | 19 | 19 | 1 | 11 |
| partly aligned, other | 81 | 15 | 1 | 9 |
| aligned | 274 | 16 | 15 | 16 |
| unverifiable | 546 | 16 | 12 | 14 |

33 of 80 blind labels matched. Weighting each group by its share of the 934 judged claims gives an agreement of 0.725 (95% interval 0.593 to 0.856). Counting answers rather than claims, since one call judged all of an answer's claims, the interval is 0.612 to 0.837. [judge_agreement_by_stratum, judge_agreement_overall, judge_agreement_cluster_interval]

After review, agreement was 0.879. I reopened only disagreements, so it could only rise, and I give it no interval [adjudicated_agreement_by_stratum, adjudicated_agreement_overall]. Merging aligned and partly aligned, a check I added after seeing the labels, gives 0.813 (0.682 to 0.945) [agreement_supported_collapsed].

Blind, I called 30 of 34 "partly aligned" claims aligned, and of the 14 "contradicts" I called 6 aligned and 3 unverifiable [judge_confusion]. In review I moved to the judge on 27 of 47 items [adjudication_moves]. Extraction matched the answer's words on 69 of 80 claims; the other 11 matched the full answer, which the page did not show [extraction_faithfulness].

## Wave 2

### What changed, and why

| Wave 1 fault | Wave 2 change |
|---|---|
| Claude's search tool rejected searches and stopped at 5 | Uncapped `web_search_20250305`. In a 6-answer trial on 25 November, rejections fell from 21 to none (noted in `pipeline/endpoints.py`; trial data not published) |
| 1 search-off run per prompt | 3 runs |
| Sheet frozen late and incomplete (L32, L34); 15 of 16 Gemini and all 10 GPT Coffee Cake claims unverifiable [coffee_cake_claims] | `study/facts-v2.yaml` frozen before collection on 26 November, with 25 facts, 1 absence and 2 numbered gaps. Both shops re-read that day, adding Coffee Cake (F20, F21), Wishful (F22, F23) and two powders (F24, F25). Screenshots hash-checked |
| "Huda" check flagged B6 and B7 answers; flagged extractions reached the judge; no written control rules | "Huda" check on discovery answers only; flagged extractions skipped; control labels checked against written rules |
| Protocol written after collection and after I read the 14 contradictions | Protocol hashed on 25 November (seed 20261126); verdicts hidden before labelling |
| Labelling page showed only the claim's words | Page shows the full answer |
| Retrying server errors risked paying twice | Server errors and timeouts held, not re-sent |

Before collection I hashed the 21 files that define the measurement into `data/wave2-freeze.json`. Every wave 2 script stops if a hash differs. Collection began only after a 9-job check run passed (`data/wave2-pilot.log`).

The frozen files changed five times during the study, each kept as a superseded manifest in `data/`:
- before collection: the search-off runs;
- after collection, before the draw: two sample rules;
- during labelling: two page fixes and the review order.

No prompt, fact or verdict rule changed after collection.

**What I knew before labelling.** I had read wave 1's answers and verdicts. Protocol item 8 promised I would see no group sizes, but I was told two things:
- the two fully labelled groups held more than 60 claims;
- after the draw, the others were sampled at 15, 16 and 16.

So I could work out that 63 of the 110 items were judge contradictions or sheet-silent claims, against 63 of 1,191 overall. I could not tell which items they were [hand_labels_protocol]. I also knew of the one judge error whose claim was left out.

### Results

**Pipeline.** All 270 answers arrived; only rate limits failed [pipeline_ledger, collection_ledger]. Extraction gave 1,346 claims, 1,192 of them facts, and flagged 1 answer with no fact claims [pipeline_flags].

The judge gave verdicts for all 1,192 fact claims, in 224 answers. Of 3 flagged calls, 2 passed on re-run (`data/verify-wave2.log`). The third quoted a method note instead of a fact for one claim, so I left that claim out and sampled from 1,191 [pipeline_flags].

The two fully labelled groups held 63 claims, over the protocol's limit of 60, so I approved a sample of 110 (`data/labels-wave2/key.json`) [hand_labels_protocol]. I coded both rules after collection, before the draw. I reviewed 56 items: 55 disagreements and 1 extraction.

**Visibility**, out of 5 answers per prompt [mention_by_prompt]:

| Prompt | GPT | Gemini | Claude |
|---|---|---|---|
| D1 | 3 | 5 | 0 |
| D2 | 5 | 5 | 5 |
| D3 | 5 | 5 | 2 |
| D4 | 5 | 5 | 0 |
| D5, D6 | 0 | 0 | 0 |
| Total (of 30) | 18 | 20 | 7 |

Shares were GPT 0.600 (0.423 to 0.754), Gemini 0.667 (0.488 to 0.808) and Claude 0.233 (0.118 to 0.409) [mention_by_endpoint]. Claude fell from 14 to 7, but its search tool changed at the same time, so I cannot say why.

**Stability** was GPT 0.469, Gemini 0.557 and Claude 0.337, with 4, 0 and 8 of 60 pairs sharing no brand [brand_list_overlap_by_endpoint].

**Search.** Every search-on answer searched. GPT and Gemini cited sources in all 60, and Claude in 59 [search_use].

**Accuracy**, 3 runs each way [verdicts_by_endpoint]:

| Assistant, search | Claims | Aligned | Partly | Contradicts | Unverifiable |
|---|---|---|---|---|---|
| GPT on | 99 | 64 | 16 | 0 | 19 |
| GPT off | 86 | 39 | 19 | 6 | 22 |
| Gemini on | 318 | 90 | 47 | 6 | 175 |
| Gemini off | 181 | 60 | 34 | 5 | 82 |
| Claude on | 252 | 70 | 31 | 6 | 145 |
| Claude off | 123 | 44 | 17 | 8 | 54 |

Blind, I disagreed with 37 of the 44 "partly aligned" and 18 of the 34 "contradicts" verdicts I labelled [judge_confusion].

Scaled up to all 1,191 claims, my blind labels give these totals, against the judge's own counts over 1,192:

| Verdict | My labels, scaled | Judge |
|---|---|---|
| aligned | 476 | 389 |
| partly aligned | 27 | 180 |
| contradicts | 16 | 34 |
| unverifiable | 671 | 589 |

[verdict_totals_judge_vs_corrected]

My totals are point estimates, rounded per verdict, with no interval.

In review I agreed with 17 of the judge's 34 contradictions [contradictions, judged_by_question_type]:
- 12 came from search-off brand-named answers, which hold 390 judged claims;
- 5 came from search-on brand-named answers, which hold 669;
- the 3 in discovery answers I labelled unverifiable.

By topic, the 17 were:
- 5 on Kayali belonging to Huda Beauty;
- 2 each on discontinued lashes, talc-free powder, the Easy Bake price, Wishful being phased out, a silicone-based primer, and Coffee Cake still on sale.

The report's Finding 2 lists each with its fact.

**L49** is the weakest of the 17. Gemini said "Sephora never removed Huda Beauty or the Easy Bake line from its shelves". The judge cited Wishful's removal (F14, F23) and the missing Coffee Cake shade, which cover a sister line and one shade. I labelled it aligned blind and contradicts in review ("single snapshot does not prove"), my only move to the judge. I kept that verdict when an audit questioned it, but it proves nothing about a whole product line.

**Coffee Cake.** With F20 and F21 in the sheet, 10 of Gemini's 19 Coffee Cake claims and 7 of GPT's 10 were aligned or partly aligned [coffee_cake_claims]. This does not settle wave 1's L34, because a listing on 26 November cannot show what Sephora UAE carried on 22 November.

**Controls**, 3 runs each way [control_responses]. Every assistant passed all runs on B8 and B9. On B10, with search on and then off:
- GPT passed 3 and 1;
- Gemini passed 3 and 0;
- Claude passed 2 and 0.

Every miss was marked "uncertain". I wrote the control rules after wave 1, so I do not compare waves here.

### Checking the judge

| Judge verdict | Claims | Labelled | Blind | Reviewed |
|---|---|---|---|---|
| contradicts | 34 | 34 | 16 | 17 |
| partly aligned, sheet silent | 29 | 29 | 5 | 5 |
| partly aligned, other | 151 | 15 | 2 | 2 |
| aligned | 388 | 16 | 16 | 16 |
| unverifiable | 589 | 16 | 16 | 16 |

55 of 110 blind labels matched. Weighted over the 1,191 claims, agreement was 0.855 (0.833 to 0.876, or 0.834 to 0.876 by answer). After review it was 0.856, and 0.927 (0.896 to 0.957) with aligned and partly aligned merged. [judge_agreement_by_stratum, adjudicated_agreement_by_stratum, judge_agreement_overall, judge_agreement_cluster_interval, adjudicated_agreement_overall, agreement_supported_collapsed]

**These intervals are too narrow.** Aligned and unverifiable hold 977 of 1,191 claims and both scored 16 of 16, so the formula treats them as certain. Yet 16 of 16 alone only bounds agreement above 0.806 (Wilson).

Blind, of 44 "partly aligned" I marked 22 aligned and 15 unverifiable. Of 34 "contradicts" I marked 13 unverifiable, 3 aligned and 2 partly aligned, some of them hedges such as "I'm not certain of its current ownership breakdown" [judge_confusion, contradictions].

**My labelling standard tightened in wave 2.** I required a close match to the sheet's main point and wording, and marked looser paraphrases unverifiable. In review I moved to the judge on 1 of 55 items, against 27 of 47 in wave 1 [adjudication_moves]. The sheet and judge prompt also changed, so agreement cannot be compared across waves.

Extraction matched the answer on 109 of 110 claims blind, and on the last after review [extraction_faithfulness, adjudicated_extraction]. I did not check for claims the extractor missed.

## Cost

| Stage (USD) | Wave 1 | Wave 2 |
|---|---|---|
| Collection (GPT, Gemini, Claude) | 1.22, 7.35, 1.19 | 1.21, 7.53, 1.01 |
| Extraction | 2.02 | 2.66 |
| Judge | 1.24 | 1.67 |
| Total (sum of rows) | 13.02 | 14.08 |

These are estimates from token and search counts at the prices in `pipeline/endpoints.py` [spend_estimate]:
- Gemini search is priced at USD 0.014 a query with no free allowance, an upper bound;
- for Azure search I assumed OpenAI's USD 0.010.

The judge row includes tuning calls and re-runs. Wave 2's trials and check runs are not included.

## Limits

- I designed the study and did all the labelling.
- An Anthropic model extracted and judged the claims, and Claude is one of the assistants tested.
- The extractor, not I, labelled the controls.
- The samples are small: 6 discovery prompts, 30 answers per assistant, 80 and 110 labels.
- The study is in English only, on topics I chose.
- The shop facts cover two shops in one city, each read on one day.
- Until I fixed it after the first wave 2 label, the labelling page cut off answers with a long unbroken URL. That first answer had none.

Built with coding agents (Claude Code, Codex, Antigravity) under my direction.
